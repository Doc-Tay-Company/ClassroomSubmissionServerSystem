import socket
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from app.config import MAX_REQUEST_SIZE
from app.main import Handler


class LoginHTTPConnectionTests(unittest.TestCase):
    def setUp(self):
        self.logs = []

        def capture_log(handler, fmt, *args):
            self.logs.append(fmt % args)

        self.log_patch = patch.object(Handler, "log_message", capture_log)
        self.log_patch.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)
        self.log_patch.stop()

    def _exchange(self, request):
        response = bytearray()
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as client:
            client.settimeout(3)
            client.sendall(request)
            while True:
                chunk = client.recv(8192)
                if not chunk:
                    break
                response.extend(chunk)
        return bytes(response)

    def test_rejected_post_closes_without_parsing_or_logging_unread_body(self):
        marker = b"synthetic-login-marker-7f92c1"
        body = b"username=synthetic&password=" + marker
        host = b"192.168.1.9:8080"
        rejected_post = (
            b"POST /login HTTP/1.1\r\n"
            + b"Host: " + host + b"\r\n"
            + b"Origin: null\r\n"
            + b"Content-Type: application/x-www-form-urlencoded\r\n"
            + b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
            + body
        )
        following_request = (
            b"GET /health HTTP/1.1\r\n"
            + b"Host: " + host + b"\r\n\r\n"
        )

        response = self._exchange(rejected_post + following_request)
        response_headers = response.split(b"\r\n\r\n", 1)[0].lower()
        log_text = "\n".join(self.logs)

        self.assertTrue(response.startswith(b"HTTP/1.1 403 "), "invalid Origin must remain rejected")
        self.assertIn(b"connection: close", response_headers, "rejected request must explicitly close")
        self.assertEqual(response.count(b"HTTP/1.1 "), 1, "the pipelined request must not be processed")
        self.assertNotIn(b"HTTP/1.1 501", response, "unread body must not become another request")
        self.assertFalse(marker.decode("ascii") in log_text, "synthetic body marker leaked into application logs")

    def test_valid_origin_consumes_body_and_keeps_original_request_flow(self):
        body = b"probe=synthetic-valid-origin"
        origin = f"http://127.0.0.1:{self.port}".encode("ascii")
        request = (
            b"POST /__origin_probe__ HTTP/1.1\r\n"
            + b"Host: 127.0.0.1:" + str(self.port).encode("ascii") + b"\r\n"
            + b"Origin: " + origin + b"\r\n"
            + b"Content-Type: application/x-www-form-urlencoded\r\n"
            + b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
            + body
            + b"GET /health HTTP/1.1\r\n"
            + b"Host: 127.0.0.1:" + str(self.port).encode("ascii") + b"\r\n"
            + b"Connection: close\r\n\r\n"
        )

        response = self._exchange(request)

        self.assertIn(b"HTTP/1.1 404 ", response, "valid Origin must reach normal route handling")
        self.assertIn(b"HTTP/1.1 200 ", response, "consumed body must leave the connection correctly framed")
        self.assertNotIn(b"HTTP/1.1 403 ", response, "same-origin request must remain accepted")

    def test_rejected_delete_with_body_also_closes_before_reuse(self):
        marker = b"synthetic-delete-marker-3b12"
        body = b"unused=" + marker
        host = b"192.168.1.9:8080"
        request = (
            b"DELETE /api/student/practice/progress/q1 HTTP/1.1\r\n"
            + b"Host: " + host + b"\r\n"
            + b"Origin: null\r\n"
            + b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
            + body
            + b"GET /health HTTP/1.1\r\n"
            + b"Host: " + host + b"\r\n\r\n"
        )

        response = self._exchange(request)
        response_headers = response.split(b"\r\n\r\n", 1)[0].lower()
        log_text = "\n".join(self.logs)

        self.assertTrue(response.startswith(b"HTTP/1.1 403 "), "invalid Origin must remain rejected")
        self.assertIn(b"connection: close", response_headers, "unconsumed DELETE body requires close")
        self.assertEqual(response.count(b"HTTP/1.1 "), 1, "the following request must not be processed")
        self.assertFalse(marker.decode("ascii") in log_text, "synthetic body marker leaked into application logs")

    def test_post_framing_errors_close_without_consuming_body(self):
        marker = b"synthetic-framing-marker-96d0"
        cases = (
            (
                b"Content-Length: invalid\r\n",
                b"",
                b"username=" + marker,
                b"400",
            ),
            (
                b"Content-Length: 1\r\n",
                b"Content-Length: 2\r\n",
                b"username=" + marker,
                b"400",
            ),
            (
                b"Transfer-Encoding: chunked\r\n",
                b"",
                str(len(marker)).encode("ascii") + b"\r\n" + marker + b"\r\n0\r\n\r\n",
                b"501",
            ),
            (
                b"Content-Length: " + str(MAX_REQUEST_SIZE + 1).encode("ascii") + b"\r\n",
                b"",
                b"",
                b"413",
            ),
        )

        for framing_header, extra_header, body, expected_status in cases:
            with self.subTest(status=expected_status.decode("ascii")):
                request = (
                    b"POST /login HTTP/1.1\r\n"
                    + b"Host: 127.0.0.1:" + str(self.port).encode("ascii") + b"\r\n"
                    + b"Origin: http://127.0.0.1:" + str(self.port).encode("ascii") + b"\r\n"
                    + framing_header
                    + extra_header
                    + b"\r\n"
                    + body
                    + b"GET /health HTTP/1.1\r\n"
                    + b"Host: 127.0.0.1:" + str(self.port).encode("ascii") + b"\r\n\r\n"
                )
                response = self._exchange(request)
                response_headers = response.split(b"\r\n\r\n", 1)[0].lower()
                log_text = "\n".join(self.logs)

                self.assertTrue(
                    response.startswith(b"HTTP/1.1 " + expected_status + b" "),
                    "malformed or oversized body framing must be rejected",
                )
                self.assertIn(b"connection: close", response_headers, "unconsumed body requires close")
                self.assertEqual(response.count(b"HTTP/1.1 "), 1, "following request must not be processed")
                self.assertFalse(marker.decode("ascii") in log_text, "synthetic body marker leaked into logs")


if __name__ == "__main__":
    unittest.main()
