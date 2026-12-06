@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo [1/3] full test suite
python -m pytest
if errorlevel 1 goto fail
echo [2/3] acceptance A1-A22
python scripts/acceptance.py
if errorlevel 1 goto fail
echo [3/3] performance benchmark
python scripts/benchmark.py
if errorlevel 1 goto fail
echo ALL CHECKS PASSED
pause
exit /b 0
:fail
echo CHECK FAILED
pause
exit /b 1
