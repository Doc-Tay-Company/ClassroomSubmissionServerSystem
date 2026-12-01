"""HTTP response helpers shared by the standard-library server."""
from __future__ import annotations

from pathlib import Path
import re
from urllib.parse import quote


def inline_filename_header(filename: str) -> str:
    """Build a Windows-safe inline filename header, including a UTF-8 name."""
    safe_name = Path(filename).name.replace('"', "_").replace("\r", "_").replace("\n", "_")
    fallback = safe_name.encode("ascii", "ignore").decode("ascii") or "exam"
    encoded = quote(safe_name, safe="")
    return f'inline; filename="{fallback}"; filename*=UTF-8\'\'{encoded}'


def attachment_filename_header(filename: str) -> str:
    """Build a safe attachment header with ASCII and RFC 5987 UTF-8 names."""
    safe_name = Path(filename).name.replace("\\", "_").replace('"', "_")
    safe_name = re.sub(r"[\r\n\x00-\x1f\x7f]", "_", safe_name)
    fallback = safe_name.encode("ascii", "ignore").decode("ascii") or "exam-results.xlsx"
    fallback = fallback.replace("\\", "_").replace('"', "_")
    encoded = quote(safe_name, safe="")
    return f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}'
