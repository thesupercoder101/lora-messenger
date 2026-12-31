@echo off
rem LoRa Messenger on Windows. The radio plugs into a Raspberry Pi, so on Windows:
rem   start.bat                     preview with fake replies
rem   start.bat raspberrypi.local   open the real version running on your Pi
setlocal
cd /d "%~dp0"
if not "%~1"=="" goto open_pi

set "PY=py -3"
py -3 --version >nul 2>&1
if not errorlevel 1 goto run
set "PY=python"
python --version >nul 2>&1
if not errorlevel 1 goto run
echo Python 3 is needed. Install it from https://www.python.org/downloads/ and run this again.
pause
exit /b 1

:run
echo This is the preview. To use the real version on your Pi, run: start.bat raspberrypi.local
echo Press Ctrl+C to stop.
%PY% lora_gui.py --demo --open --host 127.0.0.1
if errorlevel 1 pause
exit /b

:open_pi
start "" "http://%~1:8080"
exit /b
