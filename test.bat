@echo off
title Self-test - Claude Agent
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Please double-click setup.bat first.
  pause
  exit /b 1
)
echo Free self-test: no API requests, nothing is charged, your files are not touched.
echo.
".venv\Scripts\python.exe" -m unittest discover -s tests -v %*
if errorlevel 1 (
  echo.
  echo Some checks FAILED. Scroll up for the lines marked FAIL or ERROR.
) else (
  echo.
  echo All checks passed.
)
pause
