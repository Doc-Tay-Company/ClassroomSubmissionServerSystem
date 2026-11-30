import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import security, storage


class LoginStateTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        root = Path(self._temp.name)
        self.data_dir = root / "data"
        self.log_dir = root / "logs"
        self.data_dir.mkdir()
        self.log_dir.mkdir()
        self._patches = [
            patch.object(storage, "DATA_DIR", self.data_dir),
            patch.object(storage, "LOG_DIR", self.log_dir),
        ]
        for item in self._patches:
            item.start()
        (self.data_dir / "login_attempts.json").write_text("{}", encoding="utf-8")

    def tearDown(self):
        for item in self._patches:
            item.stop()
        self._temp.cleanup()

    def test_fresh_account_has_all_attempts(self):
        state = security.login_state("21010001")
        self.assertEqual(state["max_attempts"], 3)
        self.assertEqual(state["remaining_attempts"], 3)
        self.assertFalse(state["locked"])

    def test_attempts_decrease_then_lock(self):
        security.record_login_failure("21010001")
        self.assertEqual(security.login_state("21010001")["remaining_attempts"], 2)
        security.record_login_failure("21010001")
        self.assertEqual(security.login_state("21010001")["remaining_attempts"], 1)
        security.record_login_failure("21010001")
        state = security.login_state("21010001")
        self.assertTrue(state["locked"])
        self.assertEqual(state["remaining_attempts"], 0)
        self.assertIsNotNone(state["locked_at"])
        self.assertIsNotNone(state["locked_until"])

    def test_clear_login_failures_restores_attempts(self):
        for _ in range(3):
            security.record_login_failure("21010001")
        security.clear_login_failures("21010001")
        self.assertEqual(security.login_state("21010001")["remaining_attempts"], 3)

    def test_expired_window_restores_attempts(self):
        attempts = {"21010001": {"failures": 2, "window_start": time.time() - 3600}}
        (self.data_dir / "login_attempts.json").write_text(json.dumps(attempts), encoding="utf-8")
        state = security.login_state("21010001")
        self.assertEqual(state["remaining_attempts"], 3)
        self.assertFalse(state["locked"])


if __name__ == "__main__":
    unittest.main()
