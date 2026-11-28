@echo off
chcp 65001 >nul
setlocal
title Lead Finder - отправить заново
cd /d "%~dp0"
echo Отправляю последние заявки повторно (30 штук)...
echo Если нужно больше - открой этот файл блокнотом и поменяй 30 на другое число.
echo.
python bot.py --resend 30
echo.
pause
