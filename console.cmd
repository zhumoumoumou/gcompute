@echo off
cd /d "%~dp0"
python -B client.py console
if errorlevel 1 pause
