@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    where py >nul 2>nul
    if not errorlevel 1 py -3.12 -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    python -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>nul
    if not errorlevel 1 python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    echo Install 64-bit Python 3.12 from https://www.python.org/downloads/ and try again.
    echo Enable the Python launcher or add Python to PATH during installation.
    goto fail
)
if not exist ".venv\smart-waste-ready" (
    echo Installing the prototype dependencies. Internet access is needed for this first step.
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 goto fail
    echo Dependencies installed.> ".venv\smart-waste-ready"
)
echo Opening Waste Collection Planner at http://127.0.0.1:8501
".venv\Scripts\python.exe" -m streamlit run app.py
if errorlevel 1 goto fail
popd
exit /b 0

:fail
echo.
echo Setup or launch did not finish. See the error above and the README.
pause
popd
exit /b 1
