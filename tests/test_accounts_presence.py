import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import main


class AccountPresenceRouteTests(unittest.TestCase):
    def _login_handler(self, password="correct"):
        form = {"username": "S1", "password": password}
        request = SimpleNamespace(path="/login", form=form, cookies={}, client=SimpleNamespace(host="192.168.1.20"))
        handler = object.__new__(main.Handler)
        handler._parse_body = lambda: (b"", request)
        handler.headers = {"user-agent": "test-browser"}
        handler._redirect = lambda location, status=303, cookie=None, clear_cookie=False: (location, status, cookie)
        handler._render = lambda *_args, **_kwargs: "login page"
        handler._html = lambda page, status=200: (page, status)
        return handler

    def test_successful_student_login_notifies_after_session_and_student_record_persist(self):
        events = []
        students = {"S1": {"full_name": "Student", "active": True}}
        handler = self._login_handler()

        with patch("app.main.login_allowed", return_value=(True, 0)), \
             patch("app.main.read_json", side_effect=lambda name: {
                 "admins.json": {}, "students.json": students, "sessions.json": {}, "login_attempts.json": {},
             }[name]), \
             patch("app.main.verify_password", return_value=True), \
             patch("app.main.clear_login_failures"), \
             patch("app.main.new_session", side_effect=lambda *_args: events.append("session_persisted") or "token"), \
             patch("app.main.write_json", side_effect=lambda name, _value: events.append(f"{name}_persisted")), \
             patch("app.main.utc_now", return_value="2026-12-01T00:00:00+00:00"), \
             patch("app.main.audit"), \
             patch("app.main._notify_presence", side_effect=lambda: events.append("presence_published")):
            response = handler.do_POST()

        self.assertEqual(response, ("/", 303, "token"))
        self.assertEqual(events, ["session_persisted", "students.json_persisted", "presence_published"])

    def test_failed_student_login_does_not_publish_successful_presence_event(self):
        handler = self._login_handler(password="wrong")
        with patch("app.main.login_allowed", return_value=(True, 0)), \
             patch("app.main.read_json", side_effect=lambda name: {
                 "admins.json": {}, "students.json": {"S1": {"active": True}}, "login_attempts.json": {},
             }[name]), \
             patch("app.main.verify_password", return_value=False), \
             patch("app.main.record_login_failure", return_value=0), \
             patch("app.main.audit"), \
             patch("app.main._notify_presence") as notify:
            response = handler.do_POST()

        self.assertEqual(response, ("login page", 401))
        notify.assert_not_called()

    def test_admin_accounts_api_reports_session_based_online_status(self):
        request = SimpleNamespace(path="/api/admin/accounts", query={})
        handler = object.__new__(main.Handler)
        handler._request = lambda: request
        handler._auth = lambda *_args: {"user_id": "teacher", "role": "admin"}
        handler._json = lambda payload, status=200, headers=None: payload
        state = {
            "settings.json": {"exam_participants": []},
            "sessions.json": {"tab-session": {
                "role": "student", "user_id": "S1", "last_seen": main.utc_now(),
            }},
            "students.json": {"S1": {"full_name": "Student", "active": True}},
            "login_attempts.json": {},
        }
        with patch("app.main.read_json", side_effect=lambda name: state[name]):
            response = handler.do_GET()

        self.assertTrue(response["students"][0]["logged_in"])


if __name__ == "__main__":
    unittest.main()
