
@echo off
cd /d "%~dp0"

if not exist "logs" mkdir "logs"

".venv\Scripts\python.exe" manage.py generate_notifications >> "logs\notifications.log" 2>&1
