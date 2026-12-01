"""Shared authenticated-session presence calculation for admin views."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Mapping, Any

PRESENCE_TIMEOUT_SECONDS = 45


def latest_student_sessions(sessions: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Return the most recently active persisted session for each Student.

    Presence is based on HTTP-authenticated session ``last_seen`` values. A
    WebSocket connection never creates or refreshes this state.
    """
    latest: dict[str, dict[str, Any]] = {}
    for token, session in sessions.items():
        if session.get("role") != "student":
            continue
        student_id = session.get("user_id")
        if not student_id:
            continue
        previous = latest.get(str(student_id))
        if previous is None or str(session.get("last_seen", "")) > str(previous.get("last_seen", "")):
            latest[str(student_id)] = {**session, "session_token": token}
    return latest


def session_is_online(session: Mapping[str, Any] | None, now: datetime | None = None) -> bool:
    """Apply the existing 45-second server-side Online rule."""
    last_seen = session.get("last_seen") if session else None
    if not last_seen:
        return False
    now = now or datetime.now(timezone.utc)
    try:
        seen_at = datetime.fromisoformat(str(last_seen))
        if seen_at.tzinfo is None:
            seen_at = seen_at.replace(tzinfo=timezone.utc)
        return (now - seen_at).total_seconds() <= PRESENCE_TIMEOUT_SECONDS
    except (ValueError, TypeError):
        return False
