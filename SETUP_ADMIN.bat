@echo off
setlocal
cd /d "%~dp0"
set "ELARIS_PYTHON=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%ELARIS_PYTHON%" set "ELARIS_PYTHON=python"
"%ELARIS_PYTHON%" -c "import fastapi, uvicorn, bcrypt" >nul 2>&1
if errorlevel 1 (
  echo Python or the required packages were not found.
  echo Run INSTALL_REQUIREMENTS.bat first, then try again.
  pause
  exit /b 1
)
"%ELARIS_PYTHON%" create_admin.py
echo.
pause
