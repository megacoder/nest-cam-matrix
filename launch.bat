@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" run.py %*
) else (
    echo Virtual environment not found. Run launch.ps1 or install requirements.txt first.
    pause
)
