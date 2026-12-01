from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import exam_access, manual_grading, storage
from app.manual_grading import ManualGradingError


class ManualGradingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="manual-grading-")
        self.addCleanup(self.temp.cleanup)
        self.data_patch = patch.object(storage, "DATA_DIR", Path(self.temp.name))
        self.data_patch.start()
        self.addCleanup(self.data_patch.stop)
        question = {"question_id": "q1", "title": "Question", "total_points": 7.5,
                    "snapshot_version": 3, "language": "python", "grading_mode": "stdio", "tests": []}
        exam = {"id": "exam1", "release_id": "release1", "title": "Exam", "questions": [question]}
        attempt = {"exam_id": "exam1", "release_id": "release1", "finalized_at": "2026-12-01T10:00:00+00:00",
                   "reason": "manual", "official_submission_ids": {"q1": "sub-official"}, "unanswered_question_ids": []}
        assignments = {"student1": {"code_exam_id": "exam1", "release_id": "release1", "started_at": "2026-12-01T09:00:00+00:00", "finalized_at": attempt["finalized_at"]}}
        rows = [
            {"id": "sub-official", "exam_id": "exam1", "release_id": "release1", "question_id": "q1", "snapshot_version": 3,
             "source_sha256": "hash-official", "source_code": "official code", "status": "graded", "score": 2.25, "total_points": 7.5,
             "results": [{"id": "visible", "passed": False}], "submitted_at": "2026-12-01T09:30:00+00:00"},
            {"id": "sub-other", "exam_id": "exam1", "release_id": "release1", "question_id": "q1", "snapshot_version": 3,
             "source_sha256": "hash-other", "source_code": "other code", "status": "graded", "score": 6.75, "total_points": 7.5,
             "submitted_at": "2026-12-01T09:45:00+00:00"},
        ]
        for name, value in {
            "code_exams.json": {"exam1": exam},
            "code_attempts.json": {"attempts": {"student1": {"exam1": attempt}}},
            "assignments.json": assignments,
            "code_submissions.json": {"student1": rows},
            "manual_grades.json": {"revisions": []},
            "exam_result_releases.json": {},
            "exam_teacher_assignments.json": {"exam1": ["teacher1"]},
            "admins.json": {"teacher1": {"role": "teacher"}},
        }.items():
            storage.write_json(name, value)

    def test_resolver_uses_exact_official_submission_and_manual_zero_override(self):
        before = manual_grading.resolve_attempt_result("student1", "exam1")
        self.assertEqual(before["questions"][0]["automatic_score"], 2.25)
        self.assertEqual(before["questions"][0]["final_score"], 2.25)
        grade = manual_grading.record_manual_grade("exam1", "student1", "q1", 0, "reviewed", "teacher1", "127.0.0.1")
        after = manual_grading.resolve_attempt_result("student1", "exam1")
        self.assertEqual(grade["score"], "0")
        self.assertEqual(after["questions"][0]["automatic_score"], 2.25)
        self.assertEqual(after["questions"][0]["manual_score"], 0)
        self.assertEqual(after["questions"][0]["final_score"], 0)
        self.assertEqual(after["final_score"], 0)
        self.assertEqual(after["questions"][0]["submission_id"], "sub-official")

    def test_manual_grade_validates_snapshot_maximum_and_finalization(self):
        with self.assertRaises(ManualGradingError):
            manual_grading.record_manual_grade("exam1", "student1", "q1", 7.51, "", "teacher1", "ip")
        attempt = storage.read_json("code_attempts.json")
        attempt["attempts"]["student1"]["exam1"].pop("finalized_at")
        storage.write_json("code_attempts.json", attempt)
        with self.assertRaises(ManualGradingError):
            manual_grading.record_manual_grade("exam1", "student1", "q1", 0, "", "teacher1", "ip")

    def test_stale_manual_grade_is_not_applied_to_another_submission(self):
        manual_grading.record_manual_grade("exam1", "student1", "q1", 0, "old", "teacher1", "ip")
        attempts = storage.read_json("code_attempts.json")
        attempts["attempts"]["student1"]["exam1"]["official_submission_ids"]["q1"] = "sub-other"
        storage.write_json("code_attempts.json", attempts)
        result = manual_grading.resolve_attempt_result("student1", "exam1")
        self.assertEqual(result["questions"][0]["manual_status"], "stale")
        self.assertIsNone(result["questions"][0]["manual_score"])
        self.assertEqual(result["final_score"], 6.75)

    def test_half_up_rounding_and_revision_history(self):
        first = manual_grading.record_manual_grade("exam1", "student1", "q1", 0.005, "first", "teacher1", "ip")
        second = manual_grading.record_manual_grade("exam1", "student1", "q1", 0.015, "corrected", "teacher1", "ip")
        result = manual_grading.resolve_attempt_result("student1", "exam1")
        self.assertEqual((first["revision"], second["revision"]), (1, 2))
        self.assertEqual(result["final_score"], 0.02)
        self.assertEqual(result["final_score_display"], "0.02")
        self.assertEqual(len(storage.read_json("manual_grades.json")["revisions"]), 2)

    def test_release_waits_for_all_started_official_submissions_and_student_gate(self):
        with self.assertRaises(ManualGradingError):
            manual_grading.student_attempt_result("student1", "exam1")
        submission = storage.read_json("code_submissions.json")
        submission["student1"][0]["status"] = "recovery_required"
        storage.write_json("code_submissions.json", submission)
        with self.assertRaises(ManualGradingError):
            manual_grading.release_exam_results("exam1", "admin", "ip")
        submission["student1"][0]["status"] = "graded"
        storage.write_json("code_submissions.json", submission)
        release = manual_grading.release_exam_results("exam1", "admin", "ip")
        self.assertEqual(release["release_id"], "release1")
        self.assertEqual(manual_grading.student_attempt_result("student1", "exam1")["final_score"], 2.25)

    def test_teacher_scope_and_legacy_mapping_preview_apply(self):
        with self.assertRaises(exam_access.ExamAccessError):
            exam_access.require_exam_access("teacher2", "teacher", "exam1")
        attempts = storage.read_json("code_attempts.json")
        attempts["attempts"]["student1"]["exam1"]["official_submission_ids"] = {}
        storage.write_json("code_attempts.json", attempts)
        preview = exam_access.preview_official_mapping("exam1", "student1", "q1", "sub-other", "Teacher reviewed source and attempt evidence")
        self.assertEqual(preview["submission_id"], "sub-other")
        applied = exam_access.apply_official_mapping("exam1", "student1", "q1", "sub-other", "Teacher reviewed source and attempt evidence", "teacher1", "ip")
        self.assertEqual(applied["submission_id"], "sub-other")
        self.assertEqual(storage.read_json("code_attempts.json")["attempts"]["student1"]["exam1"]["official_submission_ids"]["q1"], "sub-other")


if __name__ == "__main__":
    unittest.main()
