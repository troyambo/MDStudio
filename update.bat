@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run install.bat first.
    pause
    exit /b 1
)
echo Close MDStudio before running this updater.
".venv\Scripts\python.exe" "%~dp0updater.py" %*
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" echo Update failed. Read the message above.
pause
exit /b %RESULT%
