@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [PDF Studio] Dang khoi tao moi truong Python...
    python -m venv .venv
    .venv\Scripts\pip.exe install -r requirements.txt
)

if "%~1"=="" (
    start "" ".venv\Scripts\pythonw.exe" "run.py"
) else (
    start "" ".venv\Scripts\pythonw.exe" "run.py" "%~1"
)
