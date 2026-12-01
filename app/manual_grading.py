"""Manual override records, exam-release gating, and the shared result resolver."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP, localcontext
import uuid

from . import code_exams
from .grading import parse_nonnegative_decimal, plain_number
from .storage import audit, read_json, transaction, utc_now, write_json


class ManualGradingError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _attempt(sid: str, exam_id: str) -> dict | None:
    return read_json("code_attempts.json", {"attempts": {}}).get("attempts", {}).get(sid, {}).get(exam_id)


def _official_submission(sid: str, exam: dict, qid: str, submission_id: str | None) -> dict | None:
    if not submission_id:
        return None
    return next((item for item in read_json("code_submissions.json").get(sid, [])
                 if item.get("id") == submission_id
                 and item.get("exam_id") == exam["id"]
                 and item.get("release_id") == exam.get("release_id")
                 and item.get("question_id") == qid), None)


def _snapshot_ref(question: dict, submission: dict) -> dict:
    return {
        "question_id": question["question_id"],
        "snapshot_version": submission.get("snapshot_version", question.get("snapshot_version", question.get("version", 1))),
        "paper_version_id": submission.get("paper_version_id"),
        "source_sha256": submission.get("source_sha256"),
    }


def _latest_manual(sid: str, exam_id: str, qid: str) -> dict | None:
    revisions = read_json("manual_grades.json", {"revisions": []}).get("revisions", [])
    matches = [row for row in revisions if row.get("student_id") == sid
               and row.get("exam_id") == exam_id and row.get("question_id") == qid]
    return matches[-1] if matches else None


def resolve_attempt_result(sid: str, exam_id: str) -> dict:
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise ManualGradingError(404, "Code exam was not found")
    attempt = _attempt(sid, exam_id)
    if not attempt or not attempt.get("finalized_at"):
        raise ManualGradingError(404, "No finalized attempt belongs to this student")
    assignment = read_json("assignments.json").get(sid, {})
    if assignment.get("code_exam_id") != exam_id or assignment.get("release_id") != exam.get("release_id"):
        raise ManualGradingError(404, "Attempt is not assigned to this student and release")

    questions = []
    aggregate = []
    complete = True
    for question in exam.get("questions", []):
        qid = question["question_id"]
        submission_id = attempt.get("official_submission_ids", {}).get(qid)
        submission = _official_submission(sid, exam, qid, submission_id)
        max_score = parse_nonnegative_decimal(question.get("total_points"), "question total_points")
        unanswered = qid in set(attempt.get("unanswered_question_ids", []))
        auto_score = None
        status = "unanswered" if unanswered else "unresolved_official_submission"
        if submission:
            status = submission.get("status", "unknown")
            if status == "graded":
                auto_score = parse_nonnegative_decimal(submission.get("score"), "automatic score")
            elif status == "error":
                status = "grading_error"
        current_manual = _latest_manual(sid, exam_id, qid)
        manual_score = None
        stale = False
        if current_manual:
            matches_binding = bool(submission and current_manual.get("submission_id") == submission_id
                                   and current_manual.get("snapshot_ref") == _snapshot_ref(question, submission))
            if matches_binding:
                try:
                    manual_score = parse_nonnegative_decimal(Decimal(current_manual.get("score")), "manual score")
                except (ValueError, TypeError, ArithmeticError) as exc:
                    raise ManualGradingError(503, "Stored manual score is invalid; preserve the record and review it") from exc
            else:
                stale = True
        effective = manual_score if manual_score is not None else auto_score
        if unanswered and effective is None:
            effective = Decimal(0)
        if effective is None:
            complete = False
        else:
            aggregate.append({"question_id": qid, "score": effective, "total_points": max_score})
        questions.append({
            "question_id": qid, "title": question.get("title", ""), "total_points": plain_number(max_score),
            "submission_id": submission_id, "source_sha256": submission.get("source_sha256") if submission else None,
            "source_code": submission.get("source_code") if submission else None,
            "submission": code_exams._public_submission(submission, reveal_score=True) if submission and submission.get("status") == "graded" else None,
            "grading_status": status, "automatic_score": plain_number(auto_score) if auto_score is not None else None,
            "manual_score": plain_number(manual_score) if manual_score is not None else None,
            "manual_status": "stale" if stale else ("graded" if manual_score is not None else "ungraded"),
            "feedback": current_manual.get("feedback", "") if current_manual and not stale else "",
            "graded_by": current_manual.get("actor") if current_manual and not stale else None,
            "graded_at": current_manual.get("graded_at") if current_manual and not stale else None,
            "final_score": plain_number(effective) if effective is not None else None,
            "snapshot_ref": _snapshot_ref(question, submission) if submission else None,
        })

    final_score = None
    with localcontext() as context:
        context.prec = 1000
        total_points = sum((parse_nonnegative_decimal(item["total_points"], "total_points") for item in questions), Decimal(0))
        if complete and len(aggregate) == len(questions):
            score_sum = sum((item["score"] for item in aggregate), Decimal(0))
            final_score = score_sum.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "student_id": sid, "exam_id": exam_id, "release_id": exam.get("release_id"),
        "attempt_finalized_at": attempt.get("finalized_at"), "reason": attempt.get("reason"),
        "complete": complete, "final_score": plain_number(final_score) if final_score is not None else None,
        "final_score_display": format(final_score, ".2f") if final_score is not None else None,
        "total_points": plain_number(total_points), "questions": questions,
        "grading_pending": any(q["grading_status"] in {"grading", "recovery_required", "unresolved_official_submission"} for q in questions),
    }


def record_manual_grade(exam_id: str, student_id: str, question_id: str, score,
                        feedback: str, actor: str, ip: str,
                        expected_submission_id: str | None = None) -> dict:
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise ManualGradingError(404, "Code exam was not found")
    attempt = _attempt(student_id, exam_id)
    if not attempt or not attempt.get("finalized_at"):
        raise ManualGradingError(409, "Manual grading is available only after attempt finalization")
    question = next((q for q in exam.get("questions", []) if q.get("question_id") == question_id), None)
    if not question:
        raise ManualGradingError(404, "Question is not part of this exam snapshot")
    submission_id = attempt.get("official_submission_ids", {}).get(question_id)
    if expected_submission_id is not None and expected_submission_id != submission_id:
        raise ManualGradingError(409, "Official submission changed; reload this question before grading")
    submission = _official_submission(student_id, exam, question_id, submission_id)
    if not submission:
        raise ManualGradingError(409, "Official final submission is unresolved; map it before grading")
    if not isinstance(feedback, str) or len(feedback) > 10000:
        raise ManualGradingError(422, "Feedback must be text of at most 10000 characters")
    try:
        value = parse_nonnegative_decimal(score, "manual score")
        maximum = parse_nonnegative_decimal(question.get("total_points"), "question total_points")
    except ValueError as exc:
        raise ManualGradingError(422, str(exc)) from exc
    if value > maximum:
        raise ManualGradingError(422, "Manual score exceeds the maximum from the question snapshot")
    binding = _snapshot_ref(question, submission)
    now = utc_now()
    grade_id = uuid.uuid4().hex
    with transaction():
        current_attempt = _attempt(student_id, exam_id)
        current_submission_id = current_attempt.get("official_submission_ids", {}).get(question_id) if current_attempt else None
        if current_submission_id != submission_id or (expected_submission_id is not None and current_submission_id != expected_submission_id):
            raise ManualGradingError(409, "Official submission changed; reload this question before grading")
        store = read_json("manual_grades.json", {"revisions": []})
        prior = _latest_manual(student_id, exam_id, question_id)
        record = {
            "id": grade_id, "exam_id": exam_id, "release_id": exam["release_id"],
            "student_id": student_id, "attempt_finalized_at": attempt["finalized_at"],
            "question_id": question_id, "submission_id": submission_id,
            "snapshot_ref": binding, "score": str(value), "feedback": feedback,
            "actor": actor, "graded_at": now,
            "revision": int(prior.get("revision", 0)) + 1 if prior else 1,
            "previous_score": prior.get("score") if prior else None,
            "previous_feedback": prior.get("feedback") if prior else None,
        }
        store.setdefault("revisions", []).append(record)
        write_json("manual_grades.json", store)
    audit("grading.manual_grade_saved", actor, ip, {
        "grade_id": grade_id, "exam_id": exam_id, "student_id": student_id,
        "question_id": question_id, "submission_id": submission_id,
        "revision": record["revision"], "previous_score": record["previous_score"],
        "score": record["score"], "feedback_changed": record["previous_feedback"] != feedback,
    })
    return record


def results_for_exam(exam_id: str) -> dict:
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise ManualGradingError(404, "Code exam was not found")
    assignments = read_json("assignments.json")
    rows = []
    for sid, assignment in assignments.items():
        if assignment.get("code_exam_id") != exam_id or assignment.get("release_id") != exam.get("release_id") or not assignment.get("started_at"):
            continue
        attempt = _attempt(sid, exam_id)
        if not attempt:
            rows.append({"student_id": sid, "exam_id": exam_id, "complete": False, "questions": [], "final_score": None})
            continue
        try:
            rows.append(resolve_attempt_result(sid, exam_id))
        except ManualGradingError:
            continue
    return {"exam_id": exam_id, "release_id": exam.get("release_id"), "title": exam.get("title"),
            "questions": [{"question_id": q["question_id"], "title": q.get("title", ""), "total_points": q.get("total_points")}
                          for q in exam.get("questions", [])], "results": rows}


def release_exam_results(exam_id: str, actor: str, ip: str) -> dict:
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise ManualGradingError(404, "Code exam was not found")
    assignments = read_json("assignments.json")
    for sid, assignment in assignments.items():
        if assignment.get("code_exam_id") != exam_id or assignment.get("release_id") != exam.get("release_id") or not assignment.get("started_at"):
            continue
        attempt = _attempt(sid, exam_id)
        if not attempt or not attempt.get("finalized_at"):
            raise ManualGradingError(409, "Cannot release results while a started attempt is not finalized")
        selected = attempt.get("official_submission_ids", {})
        unanswered = set(attempt.get("unanswered_question_ids", []))
        for question in exam.get("questions", []):
            qid = question["question_id"]
            if qid in unanswered and not selected.get(qid):
                continue
            submission = _official_submission(sid, exam, qid, selected.get(qid))
            if not submission:
                raise ManualGradingError(409, "Cannot release results while an official submission mapping is unresolved")
            if submission.get("status") != "graded":
                raise ManualGradingError(409, "Cannot release results until all official submissions have completed grading")
    release_id = exam.get("release_id")
    with transaction():
        releases = read_json("exam_result_releases.json")
        current = releases.get(release_id)
        if current and current.get("released_at"):
            return deepcopy(current)
        record = {"exam_id": exam_id, "release_id": release_id, "released_at": utc_now(), "released_by": actor}
        releases[release_id] = record
        write_json("exam_result_releases.json", releases)
    audit("exam.results_released", actor, ip, record)
    return record


def student_attempt_result(student_id: str, exam_id: str) -> dict:
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise ManualGradingError(404, "Code exam was not found")
    release = read_json("exam_result_releases.json").get(exam.get("release_id"), {})
    if not release.get("released_at"):
        raise ManualGradingError(403, "Exam results have not been released")
    result = resolve_attempt_result(student_id, exam_id)
    result["title"] = exam.get("title", "")
    result["exam_score"] = result.get("final_score")
    result["exam_total_points"] = result.get("total_points")
    for question in result.get("questions", []):
        if question.get("submission") and question.get("final_score") is not None:
            question["submission"]["score"] = question["final_score"]
            question["submission"]["total_points"] = question["total_points"]
        if question.get("manual_status") == "graded":
            question["grading_status"] = "graded"
        elif question.get("grading_status") == "grading" or question.get("grading_status") == "recovery_required":
            result["grading_pending"] = True
    return result
