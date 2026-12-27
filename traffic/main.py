import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramConflictError
from aiogram.fsm.storage.memory import MemoryStorage

import accounts
import config
import db
from handlers import router
from utils import notify_admins, setup_logging


async def main() -> None:
    # Если бот запущен как фоновый экземпляр кнопкой «Запустить в фоне» —
    # ждём, пока старый экземпляр освободит сессии Telethon и базу.
    delay = int(os.getenv("BG_STARTUP_DELAY", "0") or 0)
    if delay > 0:
        await asyncio.sleep(delay)

    os.makedirs(config.SESSIONS_DIR, exist_ok=True)
    setup_logging()
    config.validate()
    await db.init()
    await accounts.restore_all()

    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp["dp"] = dp  # доступ к диспетчеру из хендлеров (для остановки поллинга кнопкой)
    dp.include_router(router)

    watcher_task = asyncio.create_task(accounts.online_watcher(), name="online_watcher")

    total = await db.count_accounts()
    online = await db.count_online_accounts()
    users = await db.count_users(unsent=True)
    await notify_admins(
        bot,
        f"🚀 Бот запущен. Онлайн-аккаунтов: <b>{online}</b> из {total}. "
        f"Юзеров в очереди на рассылку: {users}",
    )

    try:
        await dp.start_polling(bot)
    except TelegramConflictError:
        logging.error(
            "Конфликт: этот токен бота уже используется другим запущенным экземпляром "
            "(например, бот запущен на другом компьютере с этой же папкой/токеном). "
            "Остановите второй экземпляр или выдайте другу отдельный токен через @BotFather."
        )
        print(
            "\n[ОШИБКА] Этот токен бота уже используется другим запущенным экземпляром.\n"
            "Скорее всего, бот с этим же BOT_TOKEN запущен на другом компьютере "
            "(например, у друга, которому вы скидывали код).\n"
            "Решение: остановите второй экземпляр ИЛИ создайте другу отдельного бота "
            "через @BotFather и впишите его токен в его .env."
        )
        raise
    finally:
        watcher_task.cancel()
        await accounts.shutdown()
        await db.close()
        logging.info("Бот остановлен")


if __name__ == "__main__":
    asyncio.run(main())
