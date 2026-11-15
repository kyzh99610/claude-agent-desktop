@echo off
setlocal
title Setup - Claude Agent
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating Python environment...
  py -3 -m venv .venv
  if errorlevel 1 python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo Could not create the Python environment. Install Python from https://www.python.org/downloads/ and try again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/ , delete the .venv folder, and run setup.bat again.
  pause
  exit /b 1
)

echo Installing / updating packages...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt -q
if errorlevel 1 (
  echo Package install failed. Check your internet connection and run setup.bat again.
  pause
  exit /b 1
)

if not exist ".env" copy ".env.example" ".env" >nul

echo.
echo Installing extra tools for the agent (Python libraries, Word/PPT tools, skills)...
set PYTHONUTF8=1
".venv\Scripts\python.exe" "app\install_extras.py"
if errorlevel 1 (
  echo.
  echo Some extra tools failed to install (see the messages above^). The app still works; run setup.bat again later to retry.
)

echo.
echo Setup complete.
echo Next: double-click gui.bat. If you have no API key yet, paste it in Settings.
pause
