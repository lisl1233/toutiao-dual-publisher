@echo off
chcp 65001 >nul
title 同步 GitHub 最新代码
cd /d "%~dp0"

echo 正在从 GitHub 拉取最新代码更新（不会覆盖你本地的 data 登录态与 API Key）...
git pull --rebase
if %errorlevel% equ 0 (
    echo.
    echo [成功] 代码已更新到最新版本！如果后台窗口正在运行，重启「启动双号发布台.bat」即可生效。
) else (
    echo.
    echo [提示] 拉取遇到冲突或尚未绑定远程仓库，请检查上方输出信息。
)
pause
