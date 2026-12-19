@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
echo Starting local Python backend on http://127.0.0.1:8787
echo Open that address in Chrome. Keep this window open.
".venv\Scripts\python.exe" main.py
pause
