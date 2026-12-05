@echo off
REM One-click run on Windows.
REM   run.bat                                  uses the paths in config\settings.yaml
REM   run.bat --products "X.xlsx" --farmer "Y.xlsx" --out output
REM   run.bat --dry-run                        report only, catalogue not written
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
    if errorlevel 1 (
        echo Could not create a virtual environment. Install Python 3.10+ from python.org first.
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
    ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
    if errorlevel 1 (
        echo Installing dependencies failed.
        exit /b 1
    )
)

set "PYTHONPATH=%~dp0src"
".venv\Scripts\python.exe" -m product_sync %*
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" (
    echo.
    echo Done. Open the output folder for the updated catalogue and the report.
) else (
    echo.
    echo Finished with errors ^(exit code %RC%^). See output\run.log
)
endlocal & exit /b %RC%
