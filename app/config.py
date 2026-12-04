from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
EXAM_DIR = BASE_DIR / "de-thi"
UPLOAD_DIR = BASE_DIR / "submissions"
STATIC_DIR = BASE_DIR / "static"
TEMPLATE_DIR = BASE_DIR / "templates"
HOST = os.getenv("CSS_HOST", "0.0.0.0")
PORT = int(os.getenv("CSS_PORT", "8080"))
WS_HOST = os.getenv("CSS_WS_HOST", HOST)

def _websocket_int_setting(name: str, default: int, minimum: int, maximum: int | None = None) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        parsed = int(value)
        if parsed >= minimum and (maximum is None or parsed <= maximum):
            return parsed
    except ValueError:
        pass
    print(f"WARNING: invalid {name}; using WebSocket default {default}.")
    return default


WS_PORT = _websocket_int_setting("CSS_WS_PORT", 8765, 1, 65535)
WS_MAX_CONNECTIONS = _websocket_int_setting("CSS_WS_MAX_CONNECTIONS", 256, 1)
MAX_REQUEST_SIZE = 50 * 1024 * 1024
MAX_ZIP_ENTRIES = 3000
MAX_UNCOMPRESSED_SIZE = 250 * 1024 * 1024
SESSION_COOKIE = "css_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
LOCKOUT_SECONDS = 15 * 60
MAX_FAILED_LOGINS = 3
MINIMUM_PYTHON = (3, 10)
RECOMMENDED_PYTHON = (3, 13)
REQUIRED_JAVA_MAJOR = 25
INSTALLER_DIR = BASE_DIR / "installers"
SETUP_LOG_DIR = LOG_DIR / "setup"
ALLOWED_EXAM_EXTENSIONS = {".pdf", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
