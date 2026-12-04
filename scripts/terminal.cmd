@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONPATH=%~dp0..\src
echo Starting GFMS terminal on http://127.0.0.1:8765/
python -m gfms.server.app --port 8765
pause
