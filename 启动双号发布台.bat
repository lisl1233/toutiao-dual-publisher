@echo off
chcp 65001 >nul
title 今日头条双号 Deep Research 投递工作台

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo 尚未初始化运行环境，正在自动为你调用「一键安装环境.bat」...
    call "一键安装环境.bat"
)

echo ========================================================
echo   今日头条双号 Deep Research 投递工作台已启动
echo   本地控制台地址: http://127.0.0.1:8765
echo   （请保持此黑色窗口开启，关闭窗口即停止后台服务）
echo ========================================================
.venv\Scripts\python.exe app.py
pause
