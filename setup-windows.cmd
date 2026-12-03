@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 (
        echo Install Python 3.12 with the Python launcher, then run this file again.
        popd
        exit /b 1
    )
)
".venv\Scripts\python.exe" -m pip install -e .
if errorlevel 1 (
    popd
    exit /b 1
)
".venv\Scripts\python.exe" -m mtslinker.cli --doctor
set "mts_exit=%errorlevel%"
popd
exit /b %mts_exit%
