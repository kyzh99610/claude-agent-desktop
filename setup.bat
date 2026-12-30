@echo off
setlocal
title Setup - Claude Agent
cd /d "%~dp0"

rem Prefer a supported Python (3.14, then 3.13, then 3.12) even when a newer one such as 3.15 is installed:
rem plain "py -3" picks the newest version, which the locked packages do not support yet.
rem A version that is not installed just fails quietly (input from nul, so a hidden question can never wait forever).
if not exist ".venv\Scripts\python.exe" echo Creating Python environment ^(this can take a minute^)...
for %%V in (3.14 3.13 3.12) do if not exist ".venv\Scripts\python.exe" py -%%V -m venv .venv <nul >nul 2>&1

rem No supported Python yet: offer to install it with winget (part of Windows 10 and 11), only after you say yes.
if exist ".venv\Scripts\python.exe" goto :have_venv
where winget >nul 2>&1
if errorlevel 1 goto :no_winget
echo.
echo Python 3.12, 3.13 or 3.14 was not found. Setup can install Python 3.14 for you now
echo with winget, the installer that comes with Windows ^(about 30 MB, from python.org^).
choice /c YN /n /m "Install Python 3.14? [Y/N] "
if errorlevel 2 goto :no_winget
call winget install --id Python.Python.3.14 --exact --source winget --scope user --accept-source-agreements --accept-package-agreements
rem The new Python is not on this window's PATH yet, so look where it was put.
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python314\python.exe" "%ProgramFiles%\Python314\python.exe") do if not exist ".venv\Scripts\python.exe" if exist %%P %%P -m venv .venv
:no_winget
if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if not exist ".venv\Scripts\python.exe" (
  echo Could not create the Python environment. Install Python 3.14 and try again:
  echo   - download "Windows installer (64-bit)" under Python 3.14 at https://www.python.org/downloads/windows/
  echo   - or, if you have the Python install manager, run   py install 3.14   in a command window.
  pause
  exit /b 1
)
:have_venv
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] < (3, 15) else 1)"
if errorlevel 1 (
  echo Python 3.12, 3.13 or 3.14 is required ^(3.13 or 3.14 recommended^); some locked packages do not support other versions.
  echo You do not need to uninstall other versions: setup.bat uses 3.14, 3.13 or 3.12 first when one is installed.
  echo To get Python 3.14:
  echo   - download "Windows installer (64-bit)" under Python 3.14 at https://www.python.org/downloads/windows/
  echo   - or, if you have the Python install manager, run   py install 3.14   in a command window.
  echo Then delete the .venv folder and run setup.bat again.
  pause
  exit /b 1
)

rem Git is optional, but without it there are no automatic snapshots and no one-click undo.
where git >nul 2>&1
if not errorlevel 1 goto :git_done
where winget >nul 2>&1
if errorlevel 1 goto :git_done
echo.
echo Git for Windows was not found. The app uses it for automatic snapshots and one-click undo.
choice /c YN /n /m "Install Git now with winget? [Y/N] "
if errorlevel 2 goto :git_done
call winget install --id Git.Git --exact --source winget --accept-source-agreements --accept-package-agreements
:git_done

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
