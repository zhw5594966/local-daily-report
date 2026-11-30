@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYW=D:\indra-ocr-tool\runtime\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
start "" "%PYW%" "%~dp0run_desktop.py" %*
