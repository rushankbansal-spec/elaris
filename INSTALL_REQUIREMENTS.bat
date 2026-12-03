@echo off
setlocal
cd /d "%~dp0"
set "ELARIS_PYTHON=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%ELARIS_PYTHON%" set "ELARIS_PYTHON=python"
echo Installing the packages required by ELARIS...
"%ELARIS_PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 (
  echo Installation failed. Check Python and your internet connection.
  pause
  exit /b 1
)
echo Installation complete. You can now start the website.
pause
