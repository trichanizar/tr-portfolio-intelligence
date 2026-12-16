@echo off
rem Double-click to open the dashboard. Closing this window (or Ctrl+C) stops the local server.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
chcp 65001 >nul

if exist ".venv\Scripts\python.exe" goto run

rem First run: find Python ("py" launcher from python.org first, then "python")
set "PY="
py -3 -c "import sys" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo Python is not installed.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
  echo then double-click this file again.
  pause
  exit /b 1
)
echo First-time setup with %PY% (1-2 minutes, needs internet)...
%PY% -m venv .venv || goto fail
".venv\Scripts\python.exe" -m pip install -q --upgrade pip || goto fail
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto fail

:run
".venv\Scripts\python.exe" -u -m tracker.serve --port 8765 --open
pause
exit /b 0

:fail
rmdir /s /q .venv 2>nul
echo Setup failed.
pause
exit /b 1
