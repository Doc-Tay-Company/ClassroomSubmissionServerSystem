"""Per-exam access and evidence-reviewed legacy submission mapping."""
from __future__ import annotations

from copy import deepcopy
from . import code_exams, general_exams
from .storage import audit, read_json, transaction, utc_now, write_json


class ExamAccessError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def require_exam_access(actor: str, role: str, exam_id: str) -> None:
    if role == "admin":
        return
    if role != "teacher":
        raise ExamAccessError(403, "Teacher access is required")
    assignments = read_json("exam_teacher_assignments.json")
    if actor not in assignments.get(exam_id, []):
        raise ExamAccessError(403, "Teacher is not assigned to this exam")


def set_exam_teachers(exam_id: str, teacher_ids: list[str], actor: str, ip: str) -> list[str]:
    if not code_exams.get_code_exam(exam_id):
        raise ExamAccessError(404, "Code exam was not found")
    if not isinstance(teacher_ids, list) or any(not isinstance(x, str) or not x for x in teacher_ids):
        raise ExamAccessError(422, "teacher_ids must be a list of account ids")
    unique = list(dict.fromkeys(teacher_ids))
    users = read_json("admins.json")
    invalid = [user for user in unique if users.get(user, {}).get("role", "admin") != "teacher"]
    if invalid:
        raise ExamAccessError(422, "All assigned accounts must have the teacher role")
    with transaction():
        assignments = read_json("exam_teacher_assignments.json")
        assignments[exam_id] = unique
        write_json("exam_teacher_assignments.json", assignments)
    audit("exam.teachers_assigned", actor, ip, {"exam_id": exam_id, "teacher_ids": unique})
    return unique


def list_accessible_result_exams(actor: str, role: str) -> list[dict]:
    if role not in {"admin", "teacher"}:
        raise ExamAccessError(403, "Teacher access is required")
    exams = general_exams.list_result_exams()
    if role == "admin":
        return exams
    assignments = read_json("exam_teacher_assignments.json")
    return [exam for exam in exams if actor in assignments.get(exam.get("id"), [])]


def mapping_review(exam_id: str) -> list[dict]:
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise ExamAccessError(404, "Code exam was not found")
    attempts = read_json("code_attempts.json", {"attempts": {}}).get("attempts", {})
    submissions = read_json("code_submissions.json")
    bound = {value for by_exam in attempts.values() for attempt in by_exam.values()
             for value in attempt.get("official_submission_ids", {}).values() if value}
    rows = []
    for student_id, student_attempts in attempts.items():
        attempt = student_attempts.get(exam_id)
        if not attempt or not attempt.get("finalized_at") or attempt.get("release_id") != exam.get("release_id"):
            continue
        selected = attempt.get("official_submission_ids", {})
        unanswered = set(attempt.get("unanswered_question_ids", []))
        student_rows = submissions.get(student_id, [])
        for question in exam.get("questions", []):
            qid = question["question_id"]
            if selected.get(qid) or qid in unanswered:
                continue
            candidates = [deepcopy(item) for item in student_rows
                          if item.get("exam_id") == exam_id
                          and item.get("release_id") == exam.get("release_id")
                          and item.get("question_id") == qid
                          and item.get("id") not in bound]
            rows.append({"student_id": student_id, "question_id": qid,
                         "attempt_finalized_at": attempt["finalized_at"],
                         "candidates": candidates})
    return rows


def preview_official_mapping(exam_id: str, student_id: str, question_id: str,
                             submission_id: str, justification: str) -> dict:
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise ExamAccessError(404, "Code exam was not found")
    if not isinstance(justification, str) or not justification.strip() or len(justification) > 2000:
        raise ExamAccessError(422, "A justification of at most 2000 characters is required")
    attempt = read_json("code_attempts.json", {"attempts": {}}).get("attempts", {}).get(student_id, {}).get(exam_id)
    if not attempt or not attempt.get("finalized_at"):
        raise ExamAccessError(409, "Only a finalized attempt can be mapped")
    if question_id not in {q.get("question_id") for q in exam.get("questions", [])}:
        raise ExamAccessError(404, "Question is not part of this exam snapshot")
    selected = attempt.get("official_submission_ids", {})
    if selected.get(question_id):
        raise ExamAccessError(409, "This question already has an official submission")
    records = read_json("code_submissions.json").get(student_id, [])
    candidate = next((item for item in records if item.get("id") == submission_id), None)
    if not candidate or candidate.get("exam_id") != exam_id or candidate.get("release_id") != exam.get("release_id") or candidate.get("question_id") != question_id:
        raise ExamAccessError(404, "Submission does not match this student, exam, release, and question")
    for sid, by_student in read_json("code_attempts.json", {"attempts": {}}).get("attempts", {}).items():
        for other_exam_id, other in by_student.items():
            if any(value == submission_id for value in other.get("official_submission_ids", {}).values()):
                raise ExamAccessError(409, "Submission is already bound to an official attempt")
    return {"student_id": student_id, "exam_id": exam_id, "release_id": exam["release_id"],
            "question_id": question_id, "submission_id": submission_id,
            "source_sha256": candidate.get("source_sha256"), "status": candidate.get("status"),
            "submitted_at": candidate.get("submitted_at"), "justification": justification.strip()}


def apply_official_mapping(exam_id: str, student_id: str, question_id: str,
                           submission_id: str, justification: str, actor: str, ip: str) -> dict:
    preview = preview_official_mapping(exam_id, student_id, question_id, submission_id, justification)
    with transaction():
        preview = preview_official_mapping(exam_id, student_id, question_id, submission_id, justification)
        store = read_json("code_attempts.json", {"attempts": {}})
        attempt = store.get("attempts", {}).get(student_id, {}).get(exam_id)
        if not attempt or attempt.get("official_submission_ids", {}).get(question_id):
            raise ExamAccessError(409, "Attempt mapping changed; refresh the review and try again")
        attempt.setdefault("official_submission_ids", {})[question_id] = submission_id
        attempt["unanswered_question_ids"] = [qid for qid in attempt.get("unanswered_question_ids", []) if qid != question_id]
        revisions = attempt.setdefault("official_mapping_audit", [])
        revisions.append({**preview, "actor": actor, "mapped_at": utc_now()})
        write_json("code_attempts.json", store)
    audit("exam.official_submission_mapped", actor, ip, preview)
    return preview
