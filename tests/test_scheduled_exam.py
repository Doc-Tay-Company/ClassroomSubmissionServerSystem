import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import exams, general_exams, storage


class ScheduledExamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp.name) / "data"
        self.logs_dir = Path(self.temp.name) / "logs"
        self.data_patch = patch.object(storage, "DATA_DIR", self.data_dir)
        self.logs_patch = patch.object(storage, "LOG_DIR", self.logs_dir)
        self.data_patch.start()
        self.logs_patch.start()
        storage.initialize()
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.exam_files_patch = patch("app.general_exams.list_exam_files", return_value=[{"name": "paper.pdf"}])
        self.exam_files_patch.start()
        patch("app.exams.list_exam_files", return_value=[{"name": "paper.pdf"}]).start()
        storage.write_json("students.json", {"s1": {"active": True}, "s2": {"active": True}})

    def tearDown(self):
        patch.stopall()
        self.temp.cleanup()

    def local(self, value):
        return value.astimezone(general_exams.EXAM_TIMEZONE).isoformat(timespec="minutes")

    def exam_payload(self, start=None, end=None, participants=None):
        start = start or (self.now - timedelta(minutes=5))
        end = end or (self.now + timedelta(hours=2))
        return {
            "title": "Scheduled test",
            "scheduled_start_at": self.local(start),
            "scheduled_end_at": self.local(end),
            "config": {"duration_minutes": 60, "participants": participants or ["s1", "s2"]},
            "items": [{"type": "zip", "distribution_mode": "selected", "distribution_config": {"exam_files": ["paper.pdf"]}}],
        }

    def create_distributed(self, payload=None):
        created = general_exams.create_exam(payload or self.exam_payload(), "admin", "127.0.0.1")
        return general_exams.publish_exam(created["id"], "admin", "127.0.0.1")

    def test_schedule_validation_timezone_and_unbounded_upper_window(self):
        exact = general_exams._normalize_schedule({
            "scheduled_start_at": "2026-06-01T08:00",
            "scheduled_end_at": "2026-06-01T09:00",
        }, None)
        self.assertEqual(exact["scheduled_start_at"], "2026-06-01T01:00:00+00:00")
        self.assertEqual(exact["scheduled_end_at"], "2026-06-01T02:00:00+00:00")
        general_exams._normalize_schedule({
            "scheduled_start_at": "2026-06-01T08:00",
            "scheduled_end_at": "2026-06-01T20:01",
        }, None)
        with self.assertRaises(general_exams.ExamError):
            general_exams._normalize_schedule({
                "scheduled_start_at": "2026-06-01T08:00",
                "scheduled_end_at": "2026-06-01T08:59",
            }, None)
        with self.assertRaises(general_exams.ExamError):
            general_exams._normalize_schedule({
                "scheduled_start_at": "not-a-time",
                "scheduled_end_at": "2026-06-01T09:00",
            }, None)
        with self.assertRaises(general_exams.ExamError):
            general_exams._normalize_schedule({
                "scheduled_start_at": "2026-06-01",
                "scheduled_end_at": "2026-06-01T09:00",
            }, None)

    def test_schedule_validation_uses_specific_precedence_and_duration_fit(self):
        base = self.exam_payload()
        bad_order = {**base, "title": "", "scheduled_start_at": "2026-06-01T09:00",
                     "scheduled_end_at": "2026-06-01T08:00"}
        with self.assertRaises(general_exams.ExamError) as caught:
            general_exams._normalize(bad_order, None)
        self.assertEqual(str(caught.exception), "Thời gian kết thúc phải sau thời gian bắt đầu.")

        short_window = {**base, "scheduled_start_at": "2026-06-01T08:00",
                        "scheduled_end_at": "2026-06-01T08:59"}
        with self.assertRaises(general_exams.ExamError) as caught:
            general_exams._normalize(short_window, None)
        self.assertEqual(str(caught.exception), "Khoảng thời gian tổ chức kỳ thi phải tối thiểu 1 giờ.")

        too_long = {**base, "scheduled_start_at": "2026-06-01T08:00",
                    "scheduled_end_at": "2026-06-01T10:00",
                    "config": {"duration_minutes": 150, "participants": ["s1"]}}
        with self.assertRaises(general_exams.ExamError) as caught:
            general_exams._normalize(too_long, None)
        self.assertEqual(str(caught.exception), "Thời lượng làm bài không được vượt quá khung thời gian tổ chức kỳ thi.")

        equal_window = {**too_long, "config": {"duration_minutes": 120, "participants": ["s1"]}}
        normalized = general_exams._normalize(equal_window, None)
        self.assertEqual(normalized["config"]["duration_minutes"], 120)

        long_window = {**too_long, "scheduled_end_at": "2026-06-01T20:01",
                       "config": {"duration_minutes": 720, "participants": ["s1"]}}
        self.assertEqual(general_exams._normalize(long_window, None)["config"]["duration_minutes"], 720)

    def test_teacher_start_enforces_schedule_and_release_duration_is_frozen(self):
        future_start = self.now + timedelta(minutes=5)
        published = self.create_distributed(self.exam_payload(future_start, future_start + timedelta(hours=1)))
        with self.assertRaises(general_exams.ExamError):
            general_exams.start_exam(published["id"], "admin", "127.0.0.1", now=self.now)
        started = general_exams.start_exam(published["id"], "admin", "127.0.0.1", now=future_start)
        self.assertEqual(started["status"], "started")
        release = storage.read_json("exams.json")[published["id"]]["release"]
        self.assertEqual(release["official_started_at"], future_start.isoformat(timespec="seconds"))
        self.assertEqual(release["duration_minutes"], 60)
        self.assertNotIn("official_deadline", release)

    def test_teacher_start_at_scheduled_start_is_allowed_and_start_is_immutable(self):
        start = self.now
        payload = self.exam_payload(start, start + timedelta(hours=1))
        payload["scheduled_start_at"] = start.isoformat(timespec="seconds")
        payload["scheduled_end_at"] = (start + timedelta(hours=1)).isoformat(timespec="seconds")
        published = self.create_distributed(payload)
        started = general_exams.start_exam(published["id"], "admin", "127.0.0.1", now=start)
        self.assertEqual(started["status"], "started")
        with self.assertRaises(general_exams.ExamError):
            general_exams.update_schedule(published["id"], {
                "scheduled_start_at": self.local(start + timedelta(minutes=1)),
                "scheduled_end_at": self.local(start + timedelta(hours=2)),
                "expected_revision": started["revision"],
            }, "admin", "127.0.0.1", now=start + timedelta(minutes=2))

    def test_draft_and_distributed_schedules_can_move_end_earlier_without_replacing_release(self):
        draft_payload = self.exam_payload(self.now - timedelta(minutes=5), self.now + timedelta(hours=2))
        draft = general_exams.create_exam(draft_payload, "admin", "127.0.0.1")
        revised_end = self.now + timedelta(minutes=90)
        revised_end = revised_end.replace(second=0, microsecond=0)
        changed_draft = general_exams.update_schedule(draft["id"], {
            "scheduled_start_at": draft_payload["scheduled_start_at"],
            "scheduled_end_at": self.local(revised_end), "expected_revision": draft["revision"],
        }, "admin", "127.0.0.1", now=self.now)
        self.assertEqual(changed_draft["scheduled_end_at"], revised_end.isoformat(timespec="seconds"))

        published = self.create_distributed()
        original = storage.read_json("exams.json")[published["id"]]
        release_id = original["release"]["release_id"]
        original_roster = original["release"]["assignments"].copy()
        reduced_end = self.now + timedelta(minutes=90)
        reduced_end = reduced_end.replace(second=0, microsecond=0)
        reduced_payload = {
            "title": original["title"], "tag": original["tag"], "config": original["config"],
            "items": original["items"], "scheduled_start_at": original["scheduled_start_at"],
            "scheduled_end_at": self.local(reduced_end), "expected_revision": original["revision"],
        }
        changed = general_exams.update_exam(published["id"], reduced_payload, "admin", "127.0.0.1")
        current = storage.read_json("exams.json")[published["id"]]
        self.assertEqual(changed["release"]["release_id"], release_id)
        self.assertEqual(current["release"]["assignments"], original_roster)
        self.assertEqual(current["release"]["scheduled_end_at"], reduced_end.isoformat(timespec="seconds"))

    def test_active_release_cannot_reduce_end_or_change_start_and_ended_release_cannot_reopen(self):
        published = self.create_distributed()
        started = general_exams.start_exam(published["id"], "admin", "127.0.0.1", now=self.now)
        original = storage.read_json("exams.json")[published["id"]]
        with self.assertRaises(general_exams.ExamError):
            general_exams.update_schedule(published["id"], {
                "scheduled_start_at": original["release"]["scheduled_start_at"],
                "scheduled_end_at": self.local(self.now + timedelta(hours=1)),
                "expected_revision": started["revision"],
            }, "admin", "127.0.0.1", now=self.now)
        with self.assertRaises(general_exams.ExamError):
            general_exams.update_schedule(published["id"], {
                "scheduled_start_at": self.local(self.now + timedelta(minutes=1)),
                "scheduled_end_at": self.local(self.now + timedelta(hours=3)),
                "expected_revision": started["revision"],
            }, "admin", "127.0.0.1", now=self.now)
        ended_at = datetime.fromisoformat(original["release"]["scheduled_end_at"])
        general_exams.reconcile_scheduled_ends(ended_at)
        ended = storage.read_json("exams.json")[published["id"]]
        with self.assertRaises(general_exams.ExamError):
            general_exams.update_schedule(published["id"], {
                "scheduled_start_at": original["scheduled_start_at"],
                "scheduled_end_at": self.local(ended_at + timedelta(hours=1)),
                "expected_revision": ended["revision"],
            }, "admin", "127.0.0.1", now=ended_at + timedelta(minutes=1))

    def test_general_exam_update_cannot_rescue_a_release_past_scheduled_end(self):
        published = self.create_distributed()
        exam_id = published["id"]
        records = storage.read_json("exams.json")
        exam = records[exam_id]
        expired_end = (self.now - timedelta(seconds=1)).isoformat(timespec="seconds")
        exam["scheduled_end_at"] = expired_end
        exam["release"]["scheduled_end_at"] = expired_end
        storage.write_json("exams.json", records)
        with self.assertRaises(general_exams.ExamError):
            general_exams.update_exam(exam_id, {
                "title": exam["title"], "tag": exam["tag"], "config": exam["config"], "items": exam["items"],
                "scheduled_start_at": exam["scheduled_start_at"],
                "scheduled_end_at": self.local(self.now + timedelta(hours=3)),
                "expected_revision": exam["revision"],
            }, "admin", "127.0.0.1")
        self.assertEqual(storage.read_json("exams.json")[exam_id]["status"], "ended")

    def test_schedule_only_update_keeps_release_and_assignments(self):
        published = self.create_distributed()
        original = storage.read_json("exams.json")[published["id"]]
        old_id = original["release"]["release_id"]
        old_allocations = original["release"]["assignments"].copy()
        new_end = self.now + timedelta(hours=3)
        payload = {
            "title": original["title"], "tag": original["tag"], "config": original["config"], "items": original["items"],
            "scheduled_start_at": original["scheduled_start_at"], "scheduled_end_at": self.local(new_end),
            "expected_revision": original["revision"],
        }
        changed = general_exams.update_exam(published["id"], payload, "admin", "127.0.0.1")
        current = storage.read_json("exams.json")[published["id"]]
        self.assertEqual(current["release"]["release_id"], old_id)
        self.assertEqual(current["release"]["assignments"], old_allocations)
        self.assertEqual(changed["release"]["scheduled_end_at"], current["scheduled_end_at"])

    def test_student_deadlines_are_relative_and_capped_and_retry_is_idempotent(self):
        published = self.create_distributed()
        started = general_exams.start_exam(published["id"], "admin", "127.0.0.1", now=self.now)
        release = started["release"]
        cutoff = datetime.fromisoformat(release["scheduled_end_at"])
        base_start = self.now + timedelta(minutes=1)
        first = exams.start_exam("s1", ip="127.0.0.1", duration_minutes=60,
                                 scheduled_end_at=release["scheduled_end_at"], now=base_start)
        second_start = cutoff - timedelta(minutes=20)
        second = exams.start_exam("s2", ip="127.0.0.1", duration_minutes=60,
                                  scheduled_end_at=release["scheduled_end_at"], now=second_start)
        self.assertEqual(datetime.fromisoformat(first["ends_at"]), base_start + timedelta(minutes=60))
        self.assertEqual(datetime.fromisoformat(second["ends_at"]), cutoff)
        self.assertNotEqual(first["ends_at"], second["ends_at"])
        repeated = exams.start_exam("s1", ip="127.0.0.1", duration_minutes=60,
                                    scheduled_end_at=release["scheduled_end_at"], now=base_start + timedelta(minutes=20))
        self.assertEqual(repeated["started_at"], first["started_at"])
        self.assertEqual(repeated["ends_at"], first["ends_at"])
        general_exams.reconcile_scheduled_ends(cutoff)
        with self.assertRaises(ValueError):
            exams.start_exam("s1", duration_minutes=60, scheduled_end_at=release["scheduled_end_at"], now=cutoff)

    def test_first_student_start_at_cutoff_is_rejected(self):
        published = self.create_distributed()
        started = general_exams.start_exam(published["id"], "admin", "127.0.0.1", now=self.now)
        release = started["release"]
        cutoff = datetime.fromisoformat(release["scheduled_end_at"])
        with self.assertRaises(ValueError):
            exams.start_exam("s1", duration_minutes=60, scheduled_end_at=release["scheduled_end_at"], now=cutoff)

    def test_adjustment_is_capped_and_schedule_extension_does_not_mutate_student_deadline(self):
        cutoff = (self.now + timedelta(hours=1)).isoformat(timespec="seconds")
        current = (self.now + timedelta(minutes=30)).isoformat(timespec="seconds")
        result = general_exams.adjusted_effective_deadline(current, 60, cutoff)
        self.assertEqual(result["ends_at"], cutoff)
        self.assertEqual(result["applied_minutes"], 30)
        no_change = general_exams.adjusted_effective_deadline(cutoff, 30, cutoff)
        self.assertFalse(no_change["changed"])
        self.assertEqual(no_change["applied_minutes"], 0)

        published = self.create_distributed()
        exam_id = published["id"]
        exam = storage.read_json("exams.json")[exam_id]
        exam["status"] = "started"
        exam["started_at"] = self.now.isoformat(timespec="seconds")
        exam["release"]["official_started_at"] = self.now.isoformat(timespec="seconds")
        storage.write_json("exams.json", {exam_id: exam})
        settings = storage.read_json("settings.json")
        settings.update({"exam_state": "started", "exam_released": True, "exam_release_id": exam["release"]["release_id"]})
        storage.write_json("settings.json", settings)
        original_end = (self.now + timedelta(minutes=45)).isoformat(timespec="seconds")
        storage.write_json("assignments.json", {"s1": {"release_id": exam["release"]["release_id"], "started_at": self.now.isoformat(timespec="seconds"), "ends_at": original_end, "status": "in_progress"}})
        extension = self.now + timedelta(hours=3)
        payload = {"scheduled_end_at": self.local(extension), "expected_revision": exam["revision"]}
        general_exams.update_schedule(exam_id, payload, "admin", "127.0.0.1", now=self.now + timedelta(minutes=10))
        self.assertEqual(storage.read_json("assignments.json")["s1"]["ends_at"], original_end)

    def test_scheduled_end_reconciles_started_and_never_started_idempotently(self):
        cutoff = self.now - timedelta(minutes=1)
        start = cutoff - timedelta(hours=2)
        release_id = "release-scheduled"
        release = {
            "release_id": release_id, "scheduled_start_at": start.isoformat(timespec="seconds"),
            "scheduled_end_at": cutoff.isoformat(timespec="seconds"), "duration_minutes": 90,
            "assignments": {"s1": "paper.pdf", "s2": "paper.pdf"}, "student_started_at": {}, "applied": True,
        }
        exam = {"id": "exam-scheduled", "revision": 1, "title": "Test", "tag": "", "status": "started",
                "started_at": start.isoformat(timespec="seconds"), "scheduled_start_at": release["scheduled_start_at"],
                "scheduled_end_at": release["scheduled_end_at"], "config": {"duration_minutes": 90}, "items": [], "release": release}
        storage.write_json("exams.json", {exam["id"]: exam})
        storage.write_json("settings.json", {**storage.read_json("settings.json"), "exam_state": "started", "exam_released": True,
                                               "exam_release_id": release_id})
        storage.write_json("assignments.json", {
            "s1": {"exam_file": "paper.pdf", "release_id": release_id, "status": "in_progress",
                   "started_at": (cutoff - timedelta(minutes=30)).isoformat(timespec="seconds"),
                   "ends_at": cutoff.isoformat(timespec="seconds")},
            "s2": {"exam_file": "paper.pdf", "release_id": release_id, "status": "assigned", "started_at": None, "ends_at": None},
        })
        events = general_exams.reconcile_scheduled_ends(self.now)
        self.assertEqual(len(events), 1)
        ended = storage.read_json("exams.json")[exam["id"]]
        self.assertEqual(ended["status"], "ended")
        self.assertEqual(ended["ended_at"], release["scheduled_end_at"])
        self.assertEqual(ended["ended_processed_at"], self.now.isoformat(timespec="seconds"))
        assignments = storage.read_json("assignments.json")
        self.assertTrue(assignments["s1"].get("finalized_at"))
        self.assertNotIn("finalized_at", assignments["s2"])
        self.assertIsNone(assignments["s2"]["started_at"])
        self.assertEqual(general_exams.reconcile_scheduled_ends(self.now), [])


if __name__ == "__main__":
    unittest.main()
