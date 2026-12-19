@echo off
rem FindThat launcher for Windows: double-click.
rem First run creates .venv and installs requirements, then starts the app.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First start: setting up FindThat ^(a few minutes^)...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if errorlevel 1 (
    echo Python 3.10 or newer is needed: https://www.python.org/downloads/
    pause
    exit /b 1
  )
)
certutil -hashfile requirements.txt SHA256 | findstr /v ":" > .venv\new.sha
fc /b .venv\new.sha .venv\requirements.sha >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
  move /y .venv\new.sha .venv\requirements.sha >nul
)
.venv\Scripts\python -m streamlit run app.py
pause
