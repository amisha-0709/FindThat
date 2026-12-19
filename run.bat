@echo off
rem FindThat launcher for Windows: double-click.
rem First run creates .venv and installs requirements, then starts the app.
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto installed
rem FindThat needs Python 3.10 or newer; try the newest first.
set "PY="
for %%V in (3.14 3.13 3.12 3.11 3.10) do if not defined PY py -%%V -c "" >nul 2>&1 && set "PY=py -%%V"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo FindThat needs Python 3.10 or newer: https://www.python.org/downloads/
  pause
  exit /b 1
)
echo First start: setting up FindThat with %PY% ^(a few minutes^)...
%PY% -m venv .venv || (pause & exit /b 1)
:installed
rem Reinstall only when requirements.txt changed.
certutil -hashfile requirements.txt SHA256 | findstr /v ":" > .venv\new.sha
fc /b .venv\new.sha .venv\requirements.sha >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
  move /y .venv\new.sha .venv\requirements.sha >nul
)
if "%~1"=="desktop" goto desktop
.venv\Scripts\python -m streamlit run app.py
pause
exit /b
:desktop
rem pythonw has no console window; errors go to data\desktop.log.
start "" .venv\Scripts\pythonw.exe -m desktop
