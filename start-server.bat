@echo off
title Perplexity All-in-One Server
cd /d "%~dp0"

echo --------------------------------------------------
echo   Perplexity AI - Startup Sequence
echo --------------------------------------------------
echo.

echo [1/3] Checking dependencies...
pip install -r requirements.txt --quiet
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install dependencies. Please check your Python/pip installation.
    pause
    exit /b
)

echo [2/3] Cleaning up existing processes...
taskkill /IM python.exe /F >nul 2>&1

echo [3/3] Starting Backend Server...
echo.
echo 🚀 App will open automatically at http://127.0.0.1:5000
echo    (You can also open index.html directly if the server is running)
echo.
echo --------------------------------------------------
echo Press CTRL+C to stop the server
echo --------------------------------------------------
echo.

python app.py
pause
