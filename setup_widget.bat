@echo off
setlocal
cd /d "%~dp0"
set PYTHONNOUSERSITE=1
set PYTHONDONTWRITEBYTECODE=1

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" tools\setup_widget.py
  goto finished
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3 tools\setup_widget.py
  goto finished
)
where python >nul 2>&1
if not errorlevel 1 (
  python tools\setup_widget.py
  goto finished
)
echo [ERROR] Khong tim thay Python de mo widget. Hay nho IT cung cap bo cai Python 3.13.

:finished
pause
