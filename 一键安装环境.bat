@echo off
chcp 65001 >nul
title 今日头条双号投递工作台 - 环境安装向导

echo ========================================================
echo   正在为你初始化「今日头条双号 Deep Research 投递工作台」
echo ========================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10 或更高版本并勾选 Add Python to PATH。
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/3] 正在创建独立虚拟环境 .venv ...
    python -m venv .venv
)

echo [2/3] 正在安装 Python 依赖包（使用国内清华镜像加速）...
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

echo [3/3] 正在检查浏览器驱动支持...
echo 提示：如果你的 Windows 已安装自带的 Microsoft Edge 或 Google Chrome，程序会优先直接调用，无需额外下载大体积内核；下面顺带拉取备用 Chromium 驱动（若网络较慢可按 Ctrl+C 跳过）。
playwright install chromium

echo.
echo ========================================================
echo   环境安装全部完成！请双击「启动双号发布台.bat」开始使用。
echo ========================================================
pause
