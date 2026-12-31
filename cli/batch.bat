@echo off
title Farsail - Batch (50%% off)
cd /d "%~dp0.."
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Please double-click setup.bat in the main folder first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" app\batch.py
pause
