@echo off
chcp 65001 >nul
title GitHub Sync - Toutiao Publisher
cd /d "%~dp0"

echo ========================================================
echo   Syncing latest code from GitHub (git pull --rebase)...
echo ========================================================
git pull --rebase
echo.
pause
