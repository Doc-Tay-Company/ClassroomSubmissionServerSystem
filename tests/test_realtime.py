import hashlib
import json
import os
import queue
import socket
import threading
import time
import unittest
from unittest.mock import patch

from app import realtime


class FakeConnection:
    def __init__(self, cookie):
        self.request = type("Request", (), {"headers": {"Cookie": cookie}})()


class FakeClient:
    def __init__(self, user_id, role):
        self.user_id = user_id
        self.role = role
        self.outbox = queue.Queue(maxsize=4)
        self.closed = threading.Event()
        self.ws = type("WS", (), {"close": lambda *_args, **_kwargs: None})()


class RealtimeTests(unittest.TestCase):
    def test_identity_authenticates_cookie_without_touching_presence(self):
        token = "secret-token"
        key = hashlib.sha256(token.encode()).hexdigest()
        session = {"user_id": "S1", "role": "student", "expires_at": time.time() + 60}
        with patch.object(realtime, "read_json", side_effect=lambda name: {
            "sessions.json": {key: session}, "students.json": {"S1": {"active": True}}
        }[name]):
            self.assertEqual(realtime.RealtimeService._identity(FakeConnection(f"css_session={token}")), ("S1", "student"))
        self.assertNotIn("last_seen", session)

    def test_identity_rejects_expired_or_disabled_accounts(self):
        token = "secret-token"
        key = hashlib.sha256(token.encode()).hexdigest()
        session = {"user_id": "S1", "role": "student", "expires_at": time.time() - 1}
        with patch.object(realtime, "read_json", side_effect=lambda name: {"sessions.json": {key: session}}):
            self.assertIsNone(realtime.RealtimeService._identity(FakeConnection(f"css_session={token}")))

    def test_exact_origin_allowlist_maps_to_exact_websocket_csp_source(self):
        with patch.dict(os.environ, {"CSS_WS_ALLOWED_ORIGINS": "https://classroom.example:8443"}, clear=False):
            realtime.trusted_origins.cache_clear()
            realtime.csp_websocket_sources.cache_clear()
            self.assertEqual(realtime.trusted_origins(True), ["https://classroom.example:8443"])
            self.assertEqual(realtime.csp_websocket_sources(True), f"wss://classroom.example:{realtime.WS_PORT}")
        realtime.trusted_origins.cache_clear()
        realtime.csp_websocket_sources.cache_clear()

    def test_csp_uses_valid_narrow_sources_for_loopback_and_lan_hostnames(self):
        with patch.dict(os.environ, {
            "CSS_WS_ALLOWED_ORIGINS": "http://127.0.0.1:8080,http://[::1]:8080,http://192.168.1.12:8080,http://classroom.local:8080"
        }, clear=False):
            realtime.trusted_origins.cache_clear()
            realtime.csp_websocket_sources.cache_clear()
            origins = realtime.trusted_origins(False)
            self.assertIn("http://[::1]:8080", origins)  # Handshake Origin remains exact.
            self.assertIn("http://192.168.1.12:8080", origins)
            self.assertEqual(
                realtime.csp_websocket_sources(False),
                f"ws://127.0.0.1:{realtime.WS_PORT} ws://classroom.local:{realtime.WS_PORT} ws://localhost:{realtime.WS_PORT}",
            )
        realtime.trusted_origins.cache_clear()
        realtime.csp_websocket_sources.cache_clear()

    def test_non_loopback_ip_is_not_emitted_as_a_csp_host_source(self):
        with patch.dict(os.environ, {"CSS_WS_ALLOWED_ORIGINS": "https://192.168.1.12:8080"}, clear=False):
            realtime.trusted_origins.cache_clear()
            realtime.csp_websocket_sources.cache_clear()
            self.assertEqual(realtime.trusted_origins(True), ["https://192.168.1.12:8080"])
            self.assertEqual(realtime.csp_websocket_sources(True), "")
        realtime.trusted_origins.cache_clear()
        realtime.csp_websocket_sources.cache_clear()

    def test_default_port_origin_is_validated_without_loosening_origin_scope(self):
        with patch.dict(os.environ, {"CSS_WS_ALLOWED_ORIGINS": "https://classroom.example"}, clear=False):
            realtime.trusted_origins.cache_clear()
            realtime.csp_websocket_sources.cache_clear()
            self.assertEqual(realtime.trusted_origins(True), ["https://classroom.example"])
            self.assertEqual(realtime.csp_websocket_sources(True), f"wss://classroom.example:{realtime.WS_PORT}")
        realtime.trusted_origins.cache_clear()
        realtime.csp_websocket_sources.cache_clear()

    def test_invalid_origin_does_not_break_http_csp_generation(self):
        with patch.dict(os.environ, {"CSS_WS_ALLOWED_ORIGINS": "http://[invalid,https://classroom.example:bad"}, clear=False):
            realtime.trusted_origins.cache_clear()
            realtime.csp_websocket_sources.cache_clear()
            self.assertEqual(realtime.trusted_origins(False), [])
            self.assertEqual(realtime.csp_websocket_sources(False), "")
        realtime.trusted_origins.cache_clear()
        realtime.csp_websocket_sources.cache_clear()

    def test_notifications_route_only_to_authorized_role_and_student_identity(self):
        service = realtime.RealtimeService.__new__(realtime.RealtimeService)
        service._lock = threading.RLock()
        teacher = FakeClient("T1", "admin")
        student_a = FakeClient("S1", "student")
        student_b = FakeClient("S2", "student")
        service._clients = {teacher, student_a, student_b}
        service.publish("monitoring_changed")
        self.assertEqual(teacher.outbox.qsize(), 1)
        self.assertEqual(student_a.outbox.qsize(), 0)
        service.publish("student_deadline_changed", student_id="S1")
        self.assertEqual(student_a.outbox.qsize(), 1)
        self.assertEqual(student_b.outbox.qsize(), 0)
        self.assertEqual(teacher.outbox.qsize(), 1)

    def test_presence_invalidation_is_teacher_only_and_contains_no_account_data(self):
        service = realtime.RealtimeService.__new__(realtime.RealtimeService)
        service._lock = threading.RLock()
        teacher_a = FakeClient("T1", "admin")
        teacher_b = FakeClient("T2", "admin")
        student = FakeClient("S1", "student")
        service._clients = {teacher_a, teacher_b, student}
        service.publish_presence()
        self.assertEqual(teacher_a.outbox.qsize(), 1)
        self.assertEqual(teacher_b.outbox.qsize(), 1)
        self.assertEqual(student.outbox.qsize(), 0)
        message = json.loads(teacher_a.outbox.get_nowait())
        self.assertEqual(message["type"], "presence_changed")
        self.assertEqual(set(message), {"type", "event_id", "occurred_at"})

    def test_authenticated_websocket_delivers_student_invalidation(self):
        try:
            from websockets.sync.client import connect
        except ImportError:
            self.skipTest("websockets sync client is unavailable")
        token = "realtime-integration-session"
        key = hashlib.sha256(token.encode()).hexdigest()
        session = {"user_id": "S1", "role": "student", "expires_at": time.time() + 60}
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        reads = {
            "sessions.json": {key: session},
            "students.json": {"S1": {"active": True}},
        }
        with patch.dict(os.environ, {"CSS_WS_ALLOWED_ORIGINS": "http://localhost:8080"}, clear=False), \
             patch.object(realtime, "read_json", side_effect=lambda name: reads[name]):
            realtime.trusted_origins.cache_clear()
            realtime.csp_websocket_sources.cache_clear()
            service = realtime.RealtimeService(host="127.0.0.1", port=port)
            service.start()
            try:
                with connect(
                    f"ws://127.0.0.1:{port}/", origin="http://localhost:8080",
                    additional_headers={"Cookie": f"css_session={token}"}, open_timeout=3,
                ) as client:
                    deadline = time.monotonic() + 3
                    while not service._clients and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(len(service._clients), 1)
                    service.publish("student_deadline_changed", student_id="S1")
                    first = json.loads(client.recv(timeout=3))
                    self.assertEqual(first["type"], "student_deadline_changed")
                    service.publish("student_completion_changed", student_id="S1")
                    second = json.loads(client.recv(timeout=3))
                    self.assertEqual(second["type"], "student_completion_changed")
                    self.assertEqual(len(service._clients), 1, "successful notifications don't force reconnects")
                    self.assertNotIn("last_seen", session, "WebSocket traffic doesn't alter HTTP presence")
            finally:
                service.stop()
            realtime.trusted_origins.cache_clear()
            realtime.csp_websocket_sources.cache_clear()


if __name__ == "__main__":
    unittest.main()
