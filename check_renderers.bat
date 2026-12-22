@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" diagnose.py --render
pause
