@echo off
setlocal
cd /d "%~dp0"
set "ELARIS_PYTHON=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%ELARIS_PYTHON%" set "ELARIS_PYTHON=python"
"%ELARIS_PYTHON%" setup_otp.py
echo.
pause
