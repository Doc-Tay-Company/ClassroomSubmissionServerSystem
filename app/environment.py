"""Phiên bản môi trường bắt buộc và hàm dò Python/Java dùng chung."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import INSTALLER_DIR, REQUIRED_JAVA_MAJOR, MINIMUM_PYTHON, RECOMMENDED_PYTHON


@dataclass(frozen=True)
class ToolStatus:
    """Kết quả kiểm tra một công cụ bắt buộc (Python hoặc Java)."""

    name: str
    label: str
    found: bool
    version: str
    required: str
    ok: bool
    path: str
    install_hint: str


def java_major(version_text: str) -> int:
    """Đọc major version từ ``java -version`` hoặc ``javac -version``."""
    match = re.search(r"(\d+)(?:\.(\d+))?", version_text or "")
    if not match:
        return 0
    major = int(match.group(1))
    return int(match.group(2) or 0) if major == 1 else major


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text or "")[:3])


def _run(executable: str, arguments: list[str], timeout: int = 20) -> subprocess.CompletedProcess:
    return subprocess.run(
        [executable, *arguments],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def python_version_text(executable: str | None = None) -> str:
    if executable is None:
        return ".".join(str(part) for part in sys.version_info[:3])
    try:
        result = _run(executable, ["-c", "import sys; print('.'.join(str(p) for p in sys.version_info[:3]))"])
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def installed_python_versions() -> list[tuple[str, str]]:
    """Trả về các cặp ``(phiên bản, đường dẫn)`` của Python có trên máy."""
    versions: list[tuple[str, str]] = [(python_version_text(), sys.executable)]
    launcher = shutil.which("py")
    if launcher:
        try:
            result = _run(launcher, ["-0p"])
        except (OSError, subprocess.SubprocessError):
            result = None
        if result is not None:
            for line in (result.stdout or "").splitlines():
                match = re.search(r"([A-Za-z]:\\\S*?python\S*\.exe)\s*$", line.strip())
                if not match:
                    continue
                path = match.group(1)
                version = python_version_text(path)
                if version:
                    versions.append((version, path))
    for base in filter(None, (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA"))):
        root = Path(base)
        for pattern in ("Python3*/python.exe", "Programs/Python/Python3*/python.exe"):
            for candidate in sorted(root.glob(pattern)):
                version = python_version_text(str(candidate))
                if version:
                    versions.append((version, str(candidate)))
    unique: dict[str, tuple[str, str]] = {}
    for version, path in versions:
        if path:
            unique[path.lower()] = (version, path)
    return list(unique.values())


def python_status() -> ToolStatus:
    best_version, best_path = "", ""
    for version, path in installed_python_versions():
        if _version_tuple(version) > _version_tuple(best_version):
            best_version, best_path = version, path
    required = ".".join(str(part) for part in MINIMUM_PYTHON)
    return ToolStatus(
        name="python",
        label="Python",
        found=bool(best_version),
        version=best_version or "chưa cài",
        required=f"≥ {required}",
        ok=bool(best_version) and _version_tuple(best_version)[:2] >= MINIMUM_PYTHON,
        path=best_path,
        install_hint="Cài Python 3.13",
    )


def _java_candidates() -> list[Path]:
    candidates: list[Path] = []
    home = os.environ.get("JAVA_HOME")
    if home:
        candidates.append(Path(home) / "bin" / "javac.exe")
    located = shutil.which("javac")
    if located:
        candidates.append(Path(located))
    for base in filter(None, (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA"))):
        root = Path(base)
        for pattern in (
            "Java/jdk-*/bin/javac.exe",
            "Java/jdk*/bin/javac.exe",
            "Microsoft/jdk-*/bin/javac.exe",
            "Eclipse Adoptium/jdk-*/bin/javac.exe",
            "Amazon Corretto/jdk*/bin/javac.exe",
            "Programs/Eclipse Adoptium/jdk-*/bin/javac.exe",
            "Programs/Microsoft/jdk-*/bin/javac.exe",
        ):
            candidates.extend(root.glob(pattern))
    return [path for path in dict.fromkeys(candidates) if path.is_file()]


def java_status() -> ToolStatus:
    best_version, best_path, best_major = "", "", 0
    for candidate in _java_candidates():
        try:
            result = _run(str(candidate), ["-version"])
        except (OSError, subprocess.SubprocessError):
            continue
        text = (result.stderr or "") + (result.stdout or "")
        major = java_major(text)
        if major > best_major:
            first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
            best_major, best_version, best_path = major, first_line, str(candidate)
    return ToolStatus(
        name="java",
        label="Java (JDK)",
        found=bool(best_path),
        version=best_version or "chưa cài",
        required=f"≥ {REQUIRED_JAVA_MAJOR}",
        ok=best_major >= REQUIRED_JAVA_MAJOR,
        path=best_path,
        install_hint=f"Cài Java {REQUIRED_JAVA_MAJOR}",
    )


def environment_report() -> list[ToolStatus]:
    return [python_status(), java_status()]


def installer_candidates(*patterns: str) -> list[Path]:
    """Liệt kê bộ cài offline trong ``installers/`` theo mẫu tên file."""
    if not INSTALLER_DIR.is_dir():
        return []
    found: list[Path] = []
    for pattern in patterns:
        found.extend(sorted(INSTALLER_DIR.glob(pattern)))
    return list(dict.fromkeys(found))
