import unittest
from datetime import datetime, timedelta, timezone

from app.presence import latest_student_sessions, session_is_online


class PresenceTests(unittest.TestCase):
    def test_latest_session_preserves_aggregate_student_presence(self):
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        sessions = {
            "old-tab": {"role": "student", "user_id": "S1", "last_seen": (now - timedelta(seconds=50)).isoformat()},
            "live-tab": {"role": "student", "user_id": "S1", "last_seen": (now - timedelta(seconds=10)).isoformat()},
            "teacher": {"role": "admin", "user_id": "T1", "last_seen": now.isoformat()},
            "other-student": {"role": "student", "user_id": "S2", "last_seen": (now - timedelta(seconds=46)).isoformat()},
        }

        latest = latest_student_sessions(sessions)

        self.assertEqual(set(latest), {"S1", "S2"})
        self.assertEqual(latest["S1"]["session_token"], "live-tab")
        self.assertTrue(session_is_online(latest["S1"], now))
        self.assertFalse(session_is_online(latest["S2"], now))

    def test_presence_is_online_at_45_seconds_and_offline_after_timeout(self):
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(session_is_online({"last_seen": (now - timedelta(seconds=45)).isoformat()}, now))
        self.assertFalse(session_is_online({"last_seen": (now - timedelta(seconds=46)).isoformat()}, now))
        self.assertFalse(session_is_online(None, now))
        self.assertFalse(session_is_online({"last_seen": "invalid"}, now))


if __name__ == "__main__":
    unittest.main()
