"""Small JSON/JSONL persistence layer with atomic replacement and a process lock."""
from __future__ import annotations
import json
import os
import threading
import errno
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from .config import DATA_DIR, LOG_DIR

_LOCK = threading.RLock()
DEFAULTS = {
    "students.json": {},
    "admins.json": {},
    "settings.json": {
        "exam_duration_minutes": 90,
        "submission_policy": "configurable",
        "max_submissions": 1,
        "accepted_submission_extensions": [".zip"],
        "overwrite_previous": True,
        "exam_password_enabled": False,
        "exam_password_hash": None,
        "distribution_mode": "random",
        "distribution_config": {},
        "exam_released": False,
        "exam_state": "idle",
        "exam_release_id": None,
        "exam_release_at": None,
        "exam_participants": [],
        "max_upload_bytes": 52428800,
        "allow_late_submission": False
    },
    "assignments.json": {},
    "submissions.json": {},
    "questions.json": {},
    "papers.json": {},
    "code_exams.json": {},
    "exams.json": {},
    "code_submissions.json": {},
    "code_runs.json": [],
    "code_attempts.json": {"attempts": {}},
    "manual_grades.json": {"revisions": []},
    "exam_result_releases.json": {},
    "exam_teacher_assignments.json": {},
    "sessions.json": {},
    "login_attempts.json": {},
    "machines.json": {},
    "notifications.json": [],
    "practice_progress.json": {},
    "exam_monitoring.json": {"attempts": {}},
}

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def _path(name: str) -> Path:
    if name.endswith(".jsonl"):
        return LOG_DIR / name
    return DATA_DIR / name

def initialize() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        for name, default in DEFAULTS.items():
            p = _path(name)
            if not p.exists():
                atomic_write(p, default)
            elif name == "settings.json":
                with p.open("r", encoding="utf-8") as f:
                    current = json.load(f)
                missing = {key: value for key, value in default.items() if key not in current}
                if "exam_state" not in current:
                    current["exam_state"] = "started" if current.get("exam_released") else "idle"
                    missing.pop("exam_state", None)
                if missing:
                    current.update(missing)
                    atomic_write(p, current)
        code_exams = read_json("code_exams.json")
        if (
            isinstance(code_exams, dict)
            and set(code_exams) == {"code_exams"}
            and isinstance(code_exams["code_exams"], dict)
        ):
            write_json("code_exams.json", code_exams["code_exams"])
        (LOG_DIR / "audit.jsonl").touch(exist_ok=True)

def atomic_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = json.dumps(value, ensure_ascii=False, indent=2)
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def read_json(name: str, default: Any = None) -> Any:
    with _LOCK:
        p = _path(name)
        if not p.exists():
            if default is not None:
                return default
            return DEFAULTS.get(name, {})
        try:
            with p.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            raise RuntimeError(f"Không thể đọc {p.name}; không tự ghi đè dữ liệu lỗi: {exc}") from exc

def write_json(name: str, value: Any) -> None:
    with _LOCK:
        atomic_write(_path(name), value)

def transaction():
    """Re-entrant process lock for multi-file read-check-write sequences."""
    return _LOCK


class SingleProcessLock:
    """Hold an OS-level lock for the lifetime of the server process."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._file = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    if exc.errno in {errno.EACCES, errno.EDEADLK, errno.EAGAIN}:
                        raise RuntimeError("Another server process already owns this data directory") from exc
                    raise
            else:
                import fcntl
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno in {errno.EACCES, errno.EAGAIN}:
                        raise RuntimeError("Another server process already owns this data directory") from exc
                    raise
            self._file = handle
        except Exception:
            handle.close()
            raise

    def release(self) -> None:
        handle, self._file = self._file, None
        if not handle:
            return
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

def update_json(name: str, mutator):
    with _LOCK:
        value = read_json(name)
        result = mutator(value)
        write_json(name, value)
        return result

def audit(event: str, actor: str | None, ip: str | None, details: dict | None = None) -> None:
    record = {"occurred_at": utc_now(), "event": event, "actor": actor, "ip": ip, "details": details or {}}
    p = _path("audit.jsonl")
    with _LOCK:
        with p.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
