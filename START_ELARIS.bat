@echo off
setlocal
cd /d "%~dp0"
call npm.cmd run dev
echo.
echo The local website has stopped.
pause
