@echo off
title OpenFront Duo Relay - port 8767
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
    python duo_relay.py
    goto :done
)
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 duo_relay.py
    goto :done
)
echo Python 3 was not found on this PC. Install it from https://www.python.org/downloads/
pause
:done
pause
