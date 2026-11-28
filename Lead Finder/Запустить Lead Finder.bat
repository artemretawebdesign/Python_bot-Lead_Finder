@echo off
chcp 65001 >nul
setlocal
title Lead Finder
cd /d "%~dp0"

echo ================================================
echo    Lead Finder v2
echo ================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ОШИБКА] Python не найден.
    echo Установи Python 3.10+ с https://python.org/downloads
    echo При установке поставь галочку "Add python.exe to PATH".
    echo.
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
        echo [!] Создал .env из шаблона.
        echo     Открой .env в блокноте и впиши BOT_TOKEN и OWNER_CHAT_ID.
        echo.
        notepad ".env"
    )
)

echo [1/2] Проверяю зависимости...
python -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo.
    echo [ОШИБКА] Не удалось установить библиотеки. Проверь интернет.
    pause
    exit /b 1
)

echo [2/2] Проверяю связь с Telegram...
python bot.py --check-tg
echo.
echo Запускаю поиск заявок. Это окно закрывать нельзя.
echo Чтобы остановить бота - закрой это окно.
echo.
python bot.py
pause
