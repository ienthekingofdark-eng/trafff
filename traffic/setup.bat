@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo === Шаг 1. Проверка Python ===
python --version >nul 2>&1
if errorlevel 1 goto nopython
python --version
echo.
echo === Шаг 2. Установка библиотек ===
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 goto nopip
echo Библиотеки установлены.
echo.
echo === Шаг 3. Настройка .env ===
if exist .env goto envok
copy .env.example .env >nul
echo Создан файл .env. Открою его — впишите свои BOT_TOKEN и ADMIN_IDS, затем сохраните и закройте.
notepad .env
:envok
echo.
echo === Готово! Теперь запускайте start.bat ===
echo Если в .env ещё не заполнен BOT_TOKEN — бот подскажет об этом сам.
pause
exit /b 0

:nopython
echo.
echo [ОШИБКА] Python не найден на этом компьютере.
echo 1. Скачайте Python с python.org и при установке поставьте галочку "Add Python to PATH".
echo 2. После установки закройте это окно и запустите setup.bat заново.
pause
exit /b 1

:nopip
echo.
echo [ОШИБКА] Не удалось установить библиотеки. Проверьте интернет и запустите setup.bat заново.
pause
exit /b 1