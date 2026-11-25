@echo off
chcp 65001 >nul
title Lead Finder
cd /d "%~dp0"
echo ================================================
echo   Lead Finder v2
echo ================================================
echo.
echo [1/2] Проверяю зависимости...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo.
    echo Не найден Python или pip. Установи Python с python.org и запусти снова.
    pause
    exit /b
)
echo [2/2] Запускаю поиск заявок...
echo  (закрой это окно, когда захочешь остановить бота)
echo.
python bot.py
pause
