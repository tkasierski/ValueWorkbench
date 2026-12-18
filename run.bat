@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Setting up for first run...
  py -m venv .venv || goto :error
  .venv\Scripts\pip install -e ".[dev]" || goto :error
)
start "" .venv\Scripts\pythonw.exe -m valueworkbench
exit /b 0
:error
echo Setup failed. Is Python 3.11+ installed and on PATH?
pause
