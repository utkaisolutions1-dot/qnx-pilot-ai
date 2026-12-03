@echo off
setlocal

set "PROJECT_ROOT=%~dp0.."
cd /d "%PROJECT_ROOT%"

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Virtual environment not found. Running scripts\install.bat first...
    call "%~dp0install.bat"
    if errorlevel 1 exit /b 1
)

echo ============================================================
echo   Starting QNX-Pilot AI on http://localhost:8000
echo ============================================================

start "" http://localhost:8000
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

endlocal
