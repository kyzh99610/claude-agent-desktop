@echo off
title Claude Agent
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Please double-click setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" app\chat.py --resume
pause
