@echo off
chcp 65001 >nul
title Lead Finder - проверка фильтра
cd /d "%~dp0"
python -m pip install -q -r requirements.txt
echo.
python bot.py --selftest
echo.
python bot.py --test
pause
