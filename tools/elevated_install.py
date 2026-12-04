"""Cài Python 3.13 / Java 25 với quyền Administrator.

Thứ tự nguồn cài:
1. ``winget`` (cần Internet) — nguồn chính.
2. Bộ cài do IT cung cấp, đặt trong ``installers/`` — phương án dự phòng.

Chạy trực tiếp (script sẽ tự kiểm tra quyền Administrator):
    python tools/elevated_install.py python
    python tools/elevated_install.py java
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app import environment  # noqa: E402
from app.config import INSTALLER_DIR, REQUIRED_JAVA_MAJOR, RECOMMENDED_PYTHON, SETUP_LOG_DIR  # noqa: E402

PYTHON_WINGET_IDS = ("Python.Python.3.13",)
JAVA_WINGET_IDS = (
    "Microsoft.OpenJDK.25",
    "EclipseAdoptium.Temurin.25.JDK",
    "Oracle.JDK.25",
)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log_path(kind: str) -> Path:
    return SETUP_LOG_DIR / f"install-{kind}.log"


def status_path(kind: str) -> Path:
    return SETUP_LOG_DIR / f"install-{kind}.status"


def _log(kind: str, message: str) -> None:
    SETUP_LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"[{time.strftime('%H:%M:%S')}] {message}"
    print(line, flush=True)
    with log_path(kind).open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def _run(kind: str, command: list[str]) -> int:
    _log(kind, "Chạy: " + " ".join(command))
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, check=False, creationflags=NO_WINDOW
        )
    except OSError as exc:
        _log(kind, f"Không chạy được lệnh: {exc}")
        return 1
    for stream, label in ((result.stdout, "stdout"), (result.stderr, "stderr")):
        for line in (stream or "").splitlines():
            if line.strip():
                _log(kind, f"{label}: {line.strip()}")
    _log(kind, f"Mã thoát: {result.returncode}")
    return result.returncode


def _winget_install(kind: str, package_id: str) -> bool:
    winget = shutil.which("winget")
    if not winget:
        _log(kind, "Không tìm thấy winget trên máy này.")
        return False
    _log(kind, f"Cài bằng winget: {package_id}")
    code = _run(
        kind,
        [
            winget,
            "install",
            "--id",
            package_id,
            "--exact",
            "--silent",
            "--accept-package-agreements",
            "--accept-source-agreements",
            "--disable-interactivity",
        ],
    )
    return code == 0


def _install_python_from_installers(kind: str) -> bool:
    installers = environment.installer_candidates(
        "python-3.13*.exe", "python-3.13*.msi", "python3.13*.exe", "python*.exe", "python*.msi"
    )
    if not installers:
        _log(kind, f"Không có bộ cài Python trong {INSTALLER_DIR}. Hãy nhờ IT cung cấp.")
        return False
    for installer in installers:
        if installer.suffix.lower() == ".msi":
            code = _run(
                kind,
                ["msiexec", "/i", str(installer), "/qn", "/norestart", "ALLUSERS=1", "PrependPath=1"],
            )
        else:
            code = _run(
                kind,
                [
                    str(installer),
                    "/quiet",
                    "InstallAllUsers=1",
                    "PrependPath=1",
                    "Include_pip=1",
                ],
            )
        if code == 0:
            return True
    return False


def _install_java_from_installers(kind: str) -> bool:
    installers = environment.installer_candidates(
        f"*jdk*{REQUIRED_JAVA_MAJOR}*.msi",
        f"*jdk*{REQUIRED_JAVA_MAJOR}*.exe",
        "openjdk*.msi",
        "openjdk*.exe",
    )
    if not installers:
        _log(kind, f"Không có bộ cài Java trong {INSTALLER_DIR}. Hãy nhờ IT cung cấp.")
        return False
    for installer in installers:
        if installer.suffix.lower() == ".msi":
            code = _run(kind, ["msiexec", "/i", str(installer), "/qn", "/norestart", "ADDLOCAL=ALL"])
        else:
            code = _run(kind, [str(installer), "/s"])
            if code != 0:
                code = _run(kind, [str(installer), "/quiet"])
        if code == 0:
            return True
    return False



def _recommended_python_installed() -> bool:
    status = environment.python_status()
    parts = tuple(int(part) for part in re.findall(r"\d+", status.version)[:2])
    return status.found and parts >= RECOMMENDED_PYTHON

def install_python(kind: str) -> bool:
    for package_id in PYTHON_WINGET_IDS:
        if _winget_install(kind, package_id) and _recommended_python_installed():
            return True
    _log(kind, "winget không cài được Python 3.13; chuyển sang bộ cài trong installers/.")
    if _install_python_from_installers(kind):
        return _recommended_python_installed()
    return _recommended_python_installed()


def install_java(kind: str) -> bool:
    for package_id in JAVA_WINGET_IDS:
        if _winget_install(kind, package_id) and environment.java_status().ok:
            return True
    _log(kind, f"winget không cài được Java {REQUIRED_JAVA_MAJOR}; chuyển sang bộ cài trong installers/.")
    if _install_java_from_installers(kind):
        return environment.java_status().ok
    return environment.java_status().ok


def launch_elevated(kind: str) -> tuple[bool, str]:
    """Yêu cầu UAC và chạy lại chính script này với quyền Administrator."""
    if os.name != "nt":
        return False, "Widget chỉ hỗ trợ Windows."
    script = Path(__file__).resolve()
    SETUP_LOG_DIR.mkdir(parents=True, exist_ok=True)
    status_path(kind).unlink(missing_ok=True)
    params = f'"{script}" {kind}'
    result = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, str(BASE_DIR), 1)
    if result <= 32:
        return False, "Không mở được hộp thoại quyền Administrator (có thể bạn đã bấm Hủy)."
    return True, "Đã gửi yêu cầu cài đặt tới Windows."


def main(argv: list[str]) -> int:
    kind = (argv[1] if len(argv) > 1 else "").strip().lower()
    if kind not in {"python", "java"}:
        print("Cách dùng: python tools/elevated_install.py python|java")
        return 2
    if os.name != "nt":
        print("Widget chỉ hỗ trợ Windows.")
        return 2
    SETUP_LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path(kind).write_text("", encoding="utf-8")
    status_path(kind).unlink(missing_ok=True)
    if not ctypes.windll.shell32.IsUserAnAdmin():
        _log(kind, "Không có quyền Administrator; đã hủy cài đặt.")
        ok = False
    else:
        ok = install_python(kind) if kind == "python" else install_java(kind)
    _log(kind, "Hoàn tất: " + ("thành công" if ok else "thất bại"))
    status_path(kind).write_text("1" if ok else "0", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
