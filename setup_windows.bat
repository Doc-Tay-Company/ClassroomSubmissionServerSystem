@echo off
setlocal
cd /d "%~dp0"
set PYTHONNOUSERSITE=1
set PIP_DISABLE_PIP_VERSION_CHECK=1
set PIP_NO_PYTHON_VERSION_WARNING=1

if exist ".venv\Scripts\python.exe" goto install_deps

py -3.13 --version >nul 2>&1
if not errorlevel 1 (
  set "PY_LAUNCH=py -3.13"
  goto create_venv
)
py --version >nul 2>&1
if not errorlevel 1 (
  set "PY_LAUNCH=py"
  goto create_venv
)
python --version >nul 2>&1
if not errorlevel 1 (
  set "PY_LAUNCH=python"
  goto create_venv
)
echo [ERROR] Python 3.10 or later is needed to run setup tools.
echo         Ask IT to install an approved Python runtime first. Do not disable Device Guard.
pause
exit /b 1

:create_venv
echo [INFO] Creating a virtual environment inside this project.
%PY_LAUNCH% -m venv .venv
if errorlevel 1 (
  echo [ERROR] Could not create .venv. Windows policy may be blocking Python.
  echo Contact IT; do not disable Device Guard or Application Control.
  pause
  exit /b 1
)

:install_deps
echo [INFO] Installing all project dependencies inside .venv.
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo [ERROR] Dependency installation failed. Check network/package access or ask IT for an approved wheel/source.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 10) else 1)"
if errorlevel 1 (
  echo [ERROR] Python 3.10 or later is required. Use setup_widget.bat or ask IT for an approved version.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 13) else 1)"
if errorlevel 1 echo [INFO] Python 3.10+ is supported; Python 3.13 is recommended.
echo.
echo [OK] Environment ready. Run start_windows.bat next.
pause
