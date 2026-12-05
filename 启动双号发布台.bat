@echo off
chcp 65001 >nul
title Toutiao Multi-Account Publisher
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    call "%~dp0一键安装环境.bat"
)

".venv\Scripts\python.exe" app.py
pause
