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
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] < (3, 15) else 1)"
if errorlevel 1 (
  echo Python 3.12, 3.13 or 3.14 is required ^(3.13 or 3.14 recommended^); some locked packages do not support other versions.
  echo Install it from https://www.python.org/downloads/ , delete the .venv folder, and run setup.bat again.
  pause
  exit /b 1
)

echo %~dp0 | findstr /i /c:"OneDrive" >nul
if not errorlevel 1 (
  echo.
  echo WARNING: this folder is inside OneDrive. Your API key ^(.env^) and chat history would be synced to the cloud,
  echo and OneDrive locking files often makes the install fail. Better: close this window, move the whole folder
  echo to a place like C:\ClaudeHelper, and run setup.bat there. Press any key to continue here anyway.
  pause >nul
)

echo Installing / updating packages...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt -q
if errorlevel 1 (
  echo Package install failed. Check your internet connection ^(and that Python is 3.12-3.14^) and run setup.bat again.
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
