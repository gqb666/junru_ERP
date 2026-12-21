@echo off
setlocal
cd /d "%~dp0"
set "JUNRU_HOME=%LOCALAPPDATA%\Junru\Workspace"
set "PYTHONUTF8=1"
"%JUNRU_HOME%\runtime28\Scripts\pythonw.exe" -B scripts\renew_worker.py
endlocal
