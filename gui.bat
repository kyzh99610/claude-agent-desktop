@echo off
rem Open the Claude assistant window (graphical interface).
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\pythonw.exe" (
  echo Python environment not found. Please double-click setup.bat first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "app\gui.py"
