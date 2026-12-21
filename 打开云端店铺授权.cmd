@echo off
setlocal
cd /d "%~dp0"
set "JUNRU_HOME=%LOCALAPPDATA%\Junru\Workspace"
set "JUNRU_PORT=17321"
set "JUNRU_SQLITE="
set "PYTHONUTF8=1"
set "JUNRU_PY=%JUNRU_HOME%\runtime28\Scripts\python.exe"
if not exist "%JUNRU_PY%" set "JUNRU_PY=%JUNRU_HOME%\env\Scripts\python.exe"
if not exist "%JUNRU_PY%" (
  echo Runtime not found. See README.md
  pause
  exit /b 1
)
"%JUNRU_PY%" -B scripts\cloud_desktop.py --connections
if errorlevel 1 pause
endlocal