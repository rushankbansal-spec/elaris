@echo off
setlocal
cd /d "%~dp0"
call npm.cmd run setup
if errorlevel 1 (
  echo Setup failed. Check Node.js, Python and your internet connection.
  pause
  exit /b 1
)
echo Installation complete. You can now start the website.
pause
