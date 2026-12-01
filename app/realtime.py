"""Authenticated, best-effort WebSocket invalidations; HTTP remains authoritative."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import queue
import secrets
import socket
import ssl
import threading
import time
from functools import lru_cache
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

from .config import PORT, SESSION_COOKIE, WS_HOST, WS_PORT, WS_MAX_CONNECTIONS
from .storage import read_json

log = logging.getLogger("classroom.realtime")
_ADMIN_EVENTS = {"monitoring_changed", "presence_changed"}
_EVENTS = _ADMIN_EVENTS | {"student_exam_changed", "student_deadline_changed", "student_completion_changed"}


@lru_cache(maxsize=2)
def trusted_origins(tls_enabled: bool) -> list[str]:
    configured = os.getenv("CSS_WS_ALLOWED_ORIGINS", "").strip()
    if not configured:
        configured = os.getenv("CSS_ALLOWED_ORIGINS", "").strip()
    if configured:
        origins = [item.strip().rstrip("/") for item in configured.split(",") if item.strip()]
    else:
        # Exact local origins make a fresh LAN setup usable while remaining an allowlist.
        scheme = "https" if tls_enabled else "http"
        hosts = {"localhost", "127.0.0.1", "[::1]", socket.gethostname()}
        try:
            hosts.update(info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None)
                         if info[0] == socket.AF_INET)
        except OSError:
            pass
        origins = [f"{scheme}://{host}:{PORT}" for host in hosts]
    valid = []
    for origin in origins:
        try:
            parsed = urlsplit(origin)
            port = parsed.port  # Access validates malformed and out-of-range ports.
            if (parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.path
                    and (port is None or port > 0) and not parsed.query and not parsed.fragment
                    and not parsed.username and not parsed.password):
                valid.append(origin)
        except ValueError:
            continue
    return sorted(set(valid))


@lru_cache(maxsize=2)
def csp_websocket_sources(tls_enabled: bool) -> str:
    scheme = "wss" if tls_enabled else "ws"
    sources = []
    for origin in trusted_origins(tls_enabled):
        parsed = urlsplit(origin)
        host = parsed.hostname or ""
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None:
            # CSP3 host-source matching excludes literal IP addresses other
            # than IPv4 loopback. IPv6 loopback clients use localhost below.
            if address.version == 6 and address.is_loopback:
                host = "localhost"
            elif address.version != 4 or not address.is_loopback:
                continue
        sources.append(f"{scheme}://{host}:{WS_PORT}")
    return " ".join(sorted(set(sources)))


class _Client:
    def __init__(self, ws, user_id: str, role: str):
        self.ws, self.user_id, self.role = ws, user_id, role
        self.outbox: queue.Queue[str | None] = queue.Queue(maxsize=32)
        self.closed = threading.Event()
        self.next_auth_check = time.monotonic() + 15

    def sender(self):
        while not self.closed.is_set():
            try:
                message = self.outbox.get(timeout=1)
            except queue.Empty:
                continue
            if message is None:
                return
            try:
                self.ws.send(message)
            except Exception:
                self.closed.set()
                try:
                    self.ws.close(1013, "realtime send failed")
                except Exception:
                    pass
                return


class RealtimeService:
    def __init__(self, host: str = WS_HOST, port: int = WS_PORT, max_connections: int = WS_MAX_CONNECTIONS):
        self.host, self.port = host, port
        self.max_connections = max(1, max_connections)
        self._lock = threading.RLock()
        self._clients: set[_Client] = set()
        self._server = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()
        self._tls_context = None
        self._origins: list[str] = []

    @property
    def running(self) -> bool:
        return bool(self._server and self._thread and self._thread.is_alive())

    @staticmethod
    def _identity(ws) -> tuple[str, str] | None:
        try:
            cookies = SimpleCookie()
            cookies.load(ws.request.headers.get("Cookie", ""))
            token = cookies.get(SESSION_COOKIE)
            if not token:
                return None
            token_value = token.value
            key = hashlib.sha256(token_value.encode("utf-8")).hexdigest()
            session = read_json("sessions.json").get(key)
            if not session or float(session.get("expires_at", 0)) <= time.time():
                return None
            role, user_id = session.get("role"), session.get("user_id")
            if role == "student":
                account = read_json("students.json").get(user_id)
            elif role == "admin":
                account = read_json("admins.json").get(user_id)
            else:
                return None
            if not account or account.get("active", True) is not True:
                return None
            return user_id, role
        except (ValueError, TypeError, OSError):
            return None

    def _still_authorized(self, client: _Client) -> bool:
        return self._identity(client.ws) == (client.user_id, client.role)

    def _handler(self, ws):
        from websockets.exceptions import ConnectionClosed

        identity = self._identity(ws)
        if identity is None:
            ws.close(1008, "authentication required")
            return
        user_id, role = identity
        with self._lock:
            if len(self._clients) >= self.max_connections:
                ws.close(1013, "connection capacity reached")
                return
            client = _Client(ws, user_id, role)
            self._clients.add(client)
        writer = threading.Thread(target=client.sender, name="realtime-send", daemon=True)
        writer.start()
        try:
            while not self._stopping.is_set() and not client.closed.is_set():
                if time.monotonic() >= client.next_auth_check:
                    client.next_auth_check = time.monotonic() + 15
                    if not self._still_authorized(client):
                        ws.close(1008, "session expired or revoked")
                        break
                try:
                    incoming = ws.recv(timeout=5)
                except TimeoutError:
                    continue
                except ConnectionClosed:
                    break
                if incoming is not None:
                    # Clients subscribe only through the authenticated connection identity.
                    ws.close(1008, "client messages are not supported")
                    break
        except Exception:
            log.exception("WebSocket client loop failed")
        finally:
            client.closed.set()
            try:
                client.outbox.put_nowait(None)
            except queue.Full:
                pass
            with self._lock:
                self._clients.discard(client)

    def _create_server(self):
        try:
            from websockets.sync.server import serve
        except ImportError as exc:
            raise RuntimeError("WebSocket dependency is unavailable; install the pinned requirements.txt") from exc
        return serve(self._handler, self.host, self.port, origins=self._origins, ssl=self._tls_context,
                     open_timeout=5, max_size=4096, max_queue=8, ping_interval=20, ping_timeout=20,
                     close_timeout=3, server_header=None)

    def _serve_loop(self):
        while not self._stopping.is_set():
            server = self._server
            if server is None:
                try:
                    server = self._create_server()
                    self._server = server
                except Exception:
                    log.exception("WebSocket listener restart failed; retrying while HTTP remains available")
                    self._stopping.wait(3)
                    continue
            try:
                server.serve_forever()
            except Exception:
                log.exception("WebSocket listener stopped unexpectedly")
            if self._stopping.is_set():
                break
            try:
                server.shutdown()
            except Exception:
                pass
            self._server = None
            self._stopping.wait(1)

    def start(self, tls_context: ssl.SSLContext | None = None) -> None:
        if self.running:
            return
        self._origins = trusted_origins(tls_context is not None)
        if not self._origins:
            raise RuntimeError("CSS_WS_ALLOWED_ORIGINS contains no valid HTTP(S) origins")
        self._tls_context = tls_context
        self._stopping.clear()
        # Bind synchronously so initial errors are reported without stopping HTTP.
        self._server = self._create_server()
        self._thread = threading.Thread(target=self._serve_loop, name="classroom-websocket", daemon=True)
        self._thread.start()
        log.info("WebSocket invalidation listener started at %s:%s", self.host, self.port)

    def publish(self, event_type: str, *, student_id: str | None = None) -> None:
        if event_type not in _EVENTS:
            raise ValueError("unsupported realtime event")
        message = json.dumps({"type": event_type, "event_id": secrets.token_hex(8),
                              "occurred_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, separators=(",", ":"))
        with self._lock:
            targets = [client for client in self._clients
                       if (event_type in _ADMIN_EVENTS and client.role == "admin")
                       or (event_type not in _ADMIN_EVENTS and client.role == "student" and client.user_id == student_id)]
        for client in targets:
            try:
                client.outbox.put_nowait(message)
            except queue.Full:
                client.closed.set()
                try:
                    client.ws.close(1013, "client is too slow")
                except Exception:
                    pass

    def publish_monitoring(self) -> None:
        self.publish("monitoring_changed")

    def publish_presence(self) -> None:
        """Invalidate Teacher presence views without disclosing account data."""
        self.publish("presence_changed")

    def publish_students(self, event_type: str, student_ids) -> None:
        for student_id in set(student_ids or ()):
            if student_id:
                self.publish(event_type, student_id=str(student_id))

    def stop(self) -> None:
        self._stopping.set()
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.ws.close(1001, "server shutting down")
            except Exception:
                pass
        if self._server:
            self._server.shutdown()
            self._server = None
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        self._thread = None

