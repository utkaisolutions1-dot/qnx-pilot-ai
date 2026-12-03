@echo off
setlocal

set "PROJECT_ROOT=%~dp0.."
cd /d "%PROJECT_ROOT%"

echo ============================================================
echo   QNX-Pilot AI - Windows Setup
echo ============================================================

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.12+ is not in PATH. Install Python and retry.
    exit /b 1
)

if not exist ".venv" (
    echo [1/3] Creating Python virtual environment in .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        exit /b 1
    )
) else (
    echo [1/3] Existing .venv detected.
)

echo [2/3] Upgrading pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul

echo [3/3] Installing requirements.txt...
".venv\Scripts\pip.exe" install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    exit /b 1
)

echo.
echo [OK] QNX-Pilot AI dependencies installed successfully!
echo Next steps:
echo   1. Launch QNX 8.0 QEMU VM : scripts\start-qnx.bat
echo   2. Launch QNX-Pilot AI    : scripts\start-app.bat
endlocal
