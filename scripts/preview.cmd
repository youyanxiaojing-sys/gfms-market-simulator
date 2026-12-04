@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo Building GFMS preview from real headless run...
python scripts\build_preview.py
if errorlevel 1 (
  echo Build failed.
  pause
  exit /b 1
)
start "" "%~dp0..\docs\preview\index.html"
