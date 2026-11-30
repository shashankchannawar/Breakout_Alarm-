@echo off
rem One-time install of Zoom Room Alarm for this Windows user.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_windows.ps1"
echo.
pause
