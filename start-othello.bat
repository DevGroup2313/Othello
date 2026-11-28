@echo off
rem Windows: double-click this file to start Othello. Keep the window open while you use it.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First start: setting up Othello. This needs the internet once and can take a few minutes.
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if not exist .venv\Scripts\python.exe (
    echo Othello needs Python 3.11 or newer. Install it from https://www.python.org/downloads/
    pause
    exit /b 1
  )
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python -m othello serve
pause
