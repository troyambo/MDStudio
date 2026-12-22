@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -c "import struct; assert struct.calcsize('P')==8" >nul 2>&1
    if errorlevel 1 (
        python -c "import sys,struct; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8" >nul 2>&1
        if errorlevel 1 (
            echo Install 64-bit Python 3.12 from https://www.python.org/downloads/windows/ first.
            goto fail
        )
        python -m venv .venv
    ) else (
        py -3.12 -m venv .venv
    )
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -c "import sys,struct; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8, 'Python 3.12 x64 required'"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
set "QT_QPA_PLATFORM=offscreen"
".venv\Scripts\python.exe" -m unittest discover -s tests -v
if errorlevel 1 goto fail
set "QT_QPA_PLATFORM="
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcuts.ps1"
if errorlevel 1 (
    echo Shortcut creation failed. You can still start MDStudio with run.bat.
) else (
    echo Shortcuts created in the Start menu and on the desktop.
)
echo Installation completed. Open MDStudio using its icon or run.bat.
if /i not "%~1"=="--no-pause" pause
exit /b 0
:fail
echo Installation or tests failed. Read the error above.
if /i not "%~1"=="--no-pause" pause
exit /b 1
