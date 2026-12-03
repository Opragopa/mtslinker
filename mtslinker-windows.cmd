@echo off
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Run setup-windows.cmd first.
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -m mtslinker.cli %*
exit /b %errorlevel%
