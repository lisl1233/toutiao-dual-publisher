@echo off
chcp 65001 >nul
title Setup - Toutiao Multi-Account Publisher
cd /d "%~dp0"

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python 3.10+ not found in PATH.
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/3] Creating virtual environment .venv ...
    python -m venv .venv
)

echo [2/3] Installing Python packages ...
call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

echo [3/3] Checking Playwright browser driver ...
playwright install chromium

echo.
echo [OK] Setup complete! Run 启动双号发布台.bat to start.
pause
