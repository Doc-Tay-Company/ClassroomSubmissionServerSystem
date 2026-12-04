"""Widget kiểm tra và cài môi trường bắt buộc (tkinter, chỉ dùng thư viện chuẩn).

Mở bằng ``setup_widget.bat``. Widget chỉ đọc phiên bản hiện có; việc cài đặt
chạy trong một tiến trình riêng đã được cấp quyền Administrator qua UAC.
Mục "Phương án thủ công" đưa sẵn lệnh loại trừ Microsoft Defender và link tải
bộ cài chính thức khi winget/``installers/`` không dùng được.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
for _directory in (BASE_DIR, Path(__file__).resolve().parent):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

from app import environment  # noqa: E402
from app.config import INSTALLER_DIR, REQUIRED_JAVA_MAJOR, MINIMUM_PYTHON, RECOMMENDED_PYTHON  # noqa: E402
import elevated_install  # noqa: E402

try:
    import tkinter as tk
    from tkinter import messagebox, scrolledtext
except ImportError:  # pragma: no cover - Python trên Windows có sẵn tkinter
    tk = None

DOWNLOAD_URLS = {
    "python": "https://www.python.org/downloads/windows/",
    "java": "https://learn.microsoft.com/java/openjdk/download#openjdk-25",
}


def defender_commands() -> tuple[str, str]:
    """Lệnh PowerShell (Administrator) loại trừ thư mục ``installers/`` khỏi Defender."""
    path = str(INSTALLER_DIR)
    return (
        f'Add-MpPreference -ExclusionPath "{path}"',
        f'Remove-MpPreference -ExclusionPath "{path}"',
    )


class SetupWidget:
    def __init__(self, root: "tk.Tk") -> None:
        self.root = root
        self.busy = False
        self.status_vars: dict[str, "tk.StringVar"] = {}
        self.status_labels: dict[str, "tk.Label"] = {}
        self.install_buttons: dict[str, "tk.Button"] = {}
        self._build()
        self.refresh()

    def _build(self) -> None:
        self.root.title("Classroom Submission Server - Thiết lập môi trường")
        self.root.geometry("820x760")
        self.root.minsize(760, 640)

        header = tk.Frame(self.root, padx=18, pady=14)
        header.pack(fill="x")
        tk.Label(
            header, text="Kiểm tra môi trường máy chủ", font=("Segoe UI", 16, "bold")
        ).pack(anchor="w")
        minimum_python = ".".join(str(part) for part in MINIMUM_PYTHON)
        recommended_python = ".".join(str(part) for part in RECOMMENDED_PYTHON)
        tk.Label(
            header,
            text=f"Minimum supported Python {minimum_python}; Python {recommended_python} recommended. JDK {REQUIRED_JAVA_MAJOR} is the setup target.",
            fg="#52617a",
        ).pack(anchor="w", pady=(4, 0))

        rows = tk.Frame(self.root, padx=18)
        rows.pack(fill="x")
        for name, label in (("python", "Python"), ("java", "Java (JDK)")):
            frame = tk.Frame(rows, pady=6)
            frame.pack(fill="x")
            tk.Label(
                frame, text=label, width=12, anchor="w", font=("Segoe UI", 10, "bold")
            ).pack(side="left")
            variable = tk.StringVar(value="Đang kiểm tra…")
            value = tk.Label(frame, textvariable=variable, anchor="w", fg="#52617a")
            value.pack(side="left", fill="x", expand=True)
            button = tk.Button(
                frame,
                text="Cài Python 3.13" if name == "python" else f"Cài Java {REQUIRED_JAVA_MAJOR}",
                width=18,
                command=lambda target=name: self.install(target),
            )
            button.pack(side="right")
            self.status_vars[name] = variable
            self.status_labels[name] = value
            self.install_buttons[name] = button

        self._build_manual_section()

        log_frame = tk.Frame(self.root, padx=18, pady=10)
        log_frame.pack(fill="both", expand=True)
        tk.Label(log_frame, text="Nhật ký cài đặt", anchor="w", font=("Segoe UI", 10, "bold")).pack(fill="x")
        self.log_box = scrolledtext.ScrolledText(log_frame, height=7, wrap="word", state="disabled")
        self.log_box.pack(fill="both", expand=True, pady=(4, 0))

        footer = tk.Frame(self.root, padx=18, pady=12)
        footer.pack(fill="x")
        tk.Label(
            footer,
            text="Nguồn cài: winget (cần Internet) → bộ cài IT cấp trong installers/.",
            fg="#77849a",
            anchor="w",
        ).pack(side="left")
        self.close_button = tk.Button(footer, text="Đóng", width=10, command=self.root.destroy)
        self.close_button.pack(side="right")
        self.refresh_button = tk.Button(footer, text="Kiểm tra lại", width=12, command=self.refresh)
        self.refresh_button.pack(side="right", padx=(0, 8))

    def _build_manual_section(self) -> None:
        manual = tk.LabelFrame(self.root, text=" Phương án thủ công ", padx=12, pady=10)
        manual.pack(fill="x", padx=18, pady=(8, 0))

        tk.Label(
            manual,
            text=(
                "Bước 1 — Mở PowerShell với quyền Administrator và chạy lệnh dưới "
                "để loại trừ thư mục installers/ khỏi Microsoft Defender."
            ),
            anchor="w",
            justify="left",
            wraplength=760,
        ).pack(fill="x")
        allow_command, undo_command = defender_commands()
        self._command_row(manual, "Cho phép:", allow_command)
        self._command_row(manual, "Hoàn tác:", undo_command)
        tk.Label(
            manual,
            text=(
                "Chỉ loại trừ thư mục chứa bộ cài, không tắt Defender toàn bộ. "
                "Nếu bị Tamper Protection hoặc chính sách nhóm chặn, hãy nhờ IT."
            ),
            fg="#77849a",
            anchor="w",
            justify="left",
            wraplength=760,
        ).pack(fill="x", pady=(2, 8))

        tk.Label(
            manual,
            text=(
                "Bước 2 — Tải bộ cài chính thức, đặt file vào thư mục installers/ "
                "rồi bấm nút “Cài” ở trên."
            ),
            anchor="w",
            justify="left",
            wraplength=760,
        ).pack(fill="x")
        downloads = tk.Frame(manual)
        downloads.pack(fill="x", pady=(4, 0))
        tk.Button(
            downloads,
            text="Mở trang tải Python 3.13",
            command=lambda: self._open_url("python"),
        ).pack(side="left")
        tk.Button(
            downloads,
            text=f"Mở trang tải Java {REQUIRED_JAVA_MAJOR}",
            command=lambda: self._open_url("java"),
        ).pack(side="left", padx=8)
        tk.Button(
            downloads, text="Mở thư mục installers/", command=self._open_installers
        ).pack(side="left")

    def _command_row(self, parent: "tk.Widget", title: str, command: str) -> None:
        row = tk.Frame(parent)
        row.pack(fill="x", pady=2)
        tk.Label(row, text=title, width=10, anchor="w").pack(side="left")
        entry = tk.Entry(row, font=("Consolas", 9), readonlybackground="#f4f6fa")
        entry.insert(0, command)
        entry.configure(state="readonly")
        entry.pack(side="left", fill="x", expand=True)
        tk.Button(
            row, text="Sao chép", width=9, command=lambda: self._copy_command(command)
        ).pack(side="right", padx=(6, 0))

    def _copy_command(self, command: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(command)
        self._append(f"Đã sao chép lệnh: {command}")

    def _open_url(self, kind: str) -> None:
        url = DOWNLOAD_URLS[kind]
        webbrowser.open(url)
        self._append(f"Đã mở trang tải: {url}")

    def _open_installers(self) -> None:
        INSTALLER_DIR.mkdir(parents=True, exist_ok=True)
        opener = getattr(os, "startfile", None)
        if opener is None:  # pragma: no cover - chỉ dùng cho hệ điều hành không phải Windows
            messagebox.showinfo("Thư mục bộ cài", str(INSTALLER_DIR))
            return
        opener(str(INSTALLER_DIR))
        self._append(f"Đã mở thư mục: {INSTALLER_DIR}")

    def _append(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.refresh_button.configure(state=state)
        self.close_button.configure(state=state)
        for button in self.install_buttons.values():
            button.configure(state=state)

    def refresh(self) -> None:
        if self.busy:
            return
        for variable in self.status_vars.values():
            variable.set("Đang kiểm tra…")
        self._set_busy(True)
        threading.Thread(target=self._detect, daemon=True).start()

    def _detect(self) -> None:
        report = environment.environment_report()
        self.root.after(0, self._apply_report, report)

    def _apply_report(self, report) -> None:
        self._set_busy(False)
        for status in report:
            variable = self.status_vars.get(status.name)
            label = self.status_labels.get(status.name)
            if variable is None or label is None:
                continue
            state_text = "đạt yêu cầu" if status.ok else "chưa đạt"
            variable.set(f"{status.version} — {state_text} (cần {status.required})")
            label.configure(fg="#197348" if status.ok else "#b33232")
            button = self.install_buttons.get(status.name)
            if button is not None and status.ok:
                button.configure(state="disabled")

    def install(self, kind: str) -> None:
        if self.busy:
            return
        label = "Python 3.13" if kind == "python" else f"Java {REQUIRED_JAVA_MAJOR}"
        if not messagebox.askyesno(
            "Xác nhận cài đặt",
            f"Cài {label}?\n\nWindows sẽ hiện hộp thoại xin quyền Administrator. Hãy bấm Yes.",
        ):
            return
        started, message = elevated_install.launch_elevated(kind)
        self._append(f"[{time.strftime('%H:%M:%S')}] {message}")
        if not started:
            messagebox.showwarning("Không cài được", message)
            return
        self._set_busy(True)
        self.status_vars[kind].set("Đang cài đặt, vui lòng chờ…")
        threading.Thread(target=self._poll_install, args=(kind,), daemon=True).start()

    def _tail(self, path: Path, offset: int) -> int:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                chunk = handle.read()
                offset = handle.tell()
        except OSError:
            return offset
        if chunk.strip():
            self.root.after(0, self._append, chunk.rstrip())
        return offset

    def _poll_install(self, kind: str) -> None:
        status_file = elevated_install.status_path(kind)
        log_file = elevated_install.log_path(kind)
        deadline = time.time() + 30 * 60
        offset = 0
        while time.time() < deadline:
            offset = self._tail(log_file, offset)
            if status_file.exists():
                try:
                    ok = status_file.read_text(encoding="utf-8").strip() == "1"
                except OSError:
                    ok = False
                self.root.after(0, self._install_finished, kind, ok)
                return
            time.sleep(1)
        self.root.after(0, self._install_finished, kind, False)

    def _install_finished(self, kind: str, ok: bool) -> None:
        self._set_busy(False)
        name = "Python" if kind == "python" else "Java"
        self._append(f"[{time.strftime('%H:%M:%S')}] {name}: {'cài thành công' if ok else 'cài thất bại'}")
        if ok:
            messagebox.showinfo("Hoàn tất", f"Đã cài {name}. Widget sẽ kiểm tra lại phiên bản.")
        else:
            messagebox.showwarning(
                "Chưa cài được",
                f"Không cài được {name} bằng winget.\n\n"
                "Xem mục “Phương án thủ công” bên dưới: loại trừ thư mục installers/ "
                "khỏi Defender, tải bộ cài chính thức rồi đặt vào installers/ và bấm Cài lại.",
            )
        self.refresh()


def main() -> int:
    if tk is None:
        print("Không có tkinter. Hãy cài Python từ python.org (bản có Tcl/Tk) rồi chạy lại.")
        return 1
    root = tk.Tk()
    SetupWidget(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
