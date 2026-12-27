@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Запуск бота... (остановка: Ctrl+C в этом окне)
python main.py
if errorlevel 1 echo [ОШИБКА] Бот завершился с кодом %errorlevel%. Текст ошибки выше, подробности в bot.log
echo.
pause
