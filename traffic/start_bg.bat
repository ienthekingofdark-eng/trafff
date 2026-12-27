@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import utils; ok, info = utils.spawn_background_instance(); print(('Бот запущен в фоновом режиме: ' + info) if ok else ('Не удалось запустить: ' + info))"
