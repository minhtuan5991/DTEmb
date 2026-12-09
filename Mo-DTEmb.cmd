@echo off
cd /d "%~dp0"
if exist "dist\DTEmb\DTEmb.exe" (
    start "" "dist\DTEmb\DTEmb.exe"
    exit /b
)
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "run_app.py"
    exit /b
)
echo Chua co ban dong goi. Xem README.md de cai thu vien va chay app.
pause
