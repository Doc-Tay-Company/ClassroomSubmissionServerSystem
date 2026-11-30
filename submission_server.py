"""Compatibility entry point retaining the original project filename.

Run the server with::

    python submission_server.py runserver 127.0.0.1:8080

Without ``runserver`` the server starts with the configured CSS_HOST/CSS_PORT
(defaults ``0.0.0.0:8080``). The implementation lives under ``app/``.
"""
from __future__ import annotations

import os
import sys


def _configure_address(arguments: list[str]) -> None:
    """Apply ``runserver [host:port]`` before ``app.config`` reads the environment."""
    if not arguments or arguments[0] != "runserver":
        return
    address = arguments[1].strip() if len(arguments) > 1 and arguments[1].strip() else "127.0.0.1:8080"
    host, separator, port = address.rpartition(":")
    if not separator or not host or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise SystemExit(f"Địa chỉ không hợp lệ: {address}. Dùng dạng: runserver 127.0.0.1:8080")
    os.environ["CSS_HOST"] = host
    os.environ["CSS_PORT"] = port


_configure_address(sys.argv[1:])

from run_server import main  # noqa: E402  (must import after the address is applied)

if __name__ == "__main__":
    main()
