@echo off
setlocal
title ICM Segments Backend Server (Port 8000)
cd /d "%~dp0"
set "HOST=127.0.0.1"
set "PORT=8000"
echo ======================================================================
echo Starting Indian Classical Music (ICM) API Server on http://localhost:8000
echo ======================================================================
set "VENV_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%VENV_PYTHON%" (
    echo Python environment not found at "%~dp0.venv".
    echo Create it with: python -m venv .venv
    echo Then install dependencies with: .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)
"%VENV_PYTHON%" run_server.py
pause
