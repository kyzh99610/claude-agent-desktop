@echo off
rem Open the Claude assistant window (graphical interface).
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\pythonw.exe" (
  echo Python environment not found. Please double-click setup.bat first.
  pause
  exit /b 1
)
rem The window runs without a console (pythonw), so a missing package would fail silently: check first.
".venv\Scripts\python.exe" -c "import importlib.util as u, sys; sys.exit(any(u.find_spec(m) is None for m in ('dotenv', 'aiohttp', 'claude_agent_sdk', 'markdown_it', 'cryptography')))"
if errorlevel 1 (
  echo Some packages are missing ^(the last setup did not finish^). Please double-click setup.bat again, with the internet on.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "app\gui.py"
