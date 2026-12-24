@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [Vi PDF] Dang dong goi file Vi_PDF.exe doc lap...
.venv\Scripts\pyinstaller.exe --clean --noconfirm Vi_PDF.spec
if %ERRORLEVEL% EQU 0 (
    echo.
    echo [THANH CONG] File EXE da duoc tao tai: %~dp0dist\Vi_PDF.exe
) else (
    echo.
    echo [LOI] Dong goi that bai!
)
pause
