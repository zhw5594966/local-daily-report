@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=D:\indra-ocr-tool\runtime\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0run_server.py" --open-browser %*
pause
