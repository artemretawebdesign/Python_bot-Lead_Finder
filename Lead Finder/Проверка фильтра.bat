@echo off
chcp 65001 >nul
setlocal
title Lead Finder - проверка
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [ОШИБКА] Python не найден. Установи с https://python.org/downloads
    pause
    exit /b 1
)

echo [1/3] Устанавливаю зависимости...
python -m pip install -q --disable-pip-version-check -r requirements.txt

echo.
echo [2/3] Офлайн-тесты фильтра (без интернета)...
python bot.py --selftest

echo.
echo [3/3] Проверка связи с Telegram...
python bot.py --check-tg

echo.
pause
