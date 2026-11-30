"""Validation, parsing and password-normalization helpers for student accounts."""
from __future__ import annotations

import unicodedata


def normalize_password(value: str) -> str:
    """Return a password containing only letters and digits.

    The default student password is the date of birth, so ``06/07/2036`` becomes
    ``06072036``. Unicode is composed first so accented letters stay intact.
    This runs only when an account is created or its password is reset; login
    compares the typed password against the stored hash without normalizing it.
    """
    text = unicodedata.normalize("NFKC", value or "")
    return "".join(char for char in text if char.isalnum())


def parse_accounts(text: str) -> tuple[list[dict[str, str]], list[dict[str, object]]]:
    parsed: list[dict[str, str]] = []
    errors: list[dict[str, object]] = []
    seen: set[str] = set()

    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3:
            errors.append({"line": line_no, "message": "Cần đúng 3 trường: MSSV|Ngày sinh|Họ tên."})
            continue
        sid, dob, name = parts
        if not sid or len(sid) > 30 or not all(c.isalnum() or c in "_-" for c in sid):
            errors.append({"line": line_no, "message": "MSSV rỗng hoặc chứa ký tự không hợp lệ."})
            continue
        if not dob or not name:
            errors.append({"line": line_no, "message": "Ngày sinh và họ tên không được để trống."})
            continue
        password = normalize_password(dob)
        if not password:
            errors.append({"line": line_no, "message": "Ngày sinh không có chữ hoặc số để tạo mật khẩu."})
            continue
        if sid in seen:
            errors.append({"line": line_no, "message": f"MSSV {sid} bị lặp trong nội dung nhập."})
            continue
        seen.add(sid)
        parsed.append({"student_id": sid, "dob": dob, "password": password, "full_name": name})

    return parsed, errors
