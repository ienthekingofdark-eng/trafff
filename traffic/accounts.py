import asyncio
import logging
import os

from telethon import TelegramClient, errors

import config
import db

clients: dict[int, TelegramClient] = {}
login_client: TelegramClient | None = None


def session_path(session_file: str) -> str:
    return os.path.join(config.SESSIONS_DIR, session_file)


def get_client(account_id: int) -> TelegramClient | None:
    client = clients.get(account_id)
    return client if client and client.is_connected() else None


def bind_client(account_id: int, client: TelegramClient) -> None:
    clients[account_id] = client


def take_login_client() -> TelegramClient | None:
    global login_client
    client, login_client = login_client, None
    return client


def set_login_client(client: TelegramClient) -> None:
    global login_client
    login_client = client


async def _connect_and_store(acc) -> TelegramClient | None:
    client = TelegramClient(
        session_path(acc["session_file"]),
        acc["api_id"],
        acc["api_hash"],
        device_model="auto-parser",
    )
    try:
        await client.connect()
        if not await client.is_user_authorized():
            await client.disconnect()
            await db.log_write(
                "accounts", f"Аккаунт {acc['name']}: сессия не авторизована", "WARNING"
            )
            return None
    except Exception as e:
        logging.warning(f"Аккаунт {acc['name']}: ошибка подключения: {e}")
        await db.log_write(
            "accounts", f"Аккаунт {acc['name']}: ошибка подключения: {e!r}", "ERROR"
        )
        return None
    clients[acc["id"]] = client
    return client


async def restore_all() -> None:
    for acc in await db.get_accounts():
        client = await _connect_and_store(acc)
        await db.set_account_online(acc["id"], client is not None)
        await db.log_write(
            "accounts",
            f"Восстановление сессии {acc['name']}: "
            f"{'успешно' if client else 'не удалось (нет файла или не авторизована)'}",
            "INFO" if client else "WARNING",
        )
        await asyncio.sleep(1)


async def reconnect(account_id: int) -> TelegramClient | None:
    acc = await db.get_account(account_id)
    if acc is None:
        return None
    existing = clients.get(account_id)
    if existing and existing.is_connected():
        return existing
    return await _connect_and_store(acc)


async def disconnect(account_id: int) -> None:
    client = clients.pop(account_id, None)
    if client is None:
        return
    try:
        await client.disconnect()
    except Exception as e:
        logging.warning(f"Ошибка отключения аккаунта #{account_id}: {e}")


async def check_online() -> None:
    for acc in await db.get_accounts():
        client = clients.get(acc["id"])
        online = False
        if client is not None:
            try:
                await client.get_me()
                online = client.is_connected()
            except errors.FloodWaitError as e:
                logging.warning(f"FloodWait {e.seconds}s при проверке {acc['name']}")
                await db.log_write(
                    "accounts", f"FloodWait {e.seconds}s при проверке {acc['name']}", "WARNING"
                )
                await asyncio.sleep(e.seconds + 1)
                online = client.is_connected()
            except Exception as e:
                logging.warning(f"Аккаунт {acc['name']}: проверка онлайн не удалась: {e}")
        if bool(acc["is_online"]) != online:
            await db.log_write(
                "accounts",
                f"Аккаунт {acc['name']}: {'онлайн' if online else 'офлайн'}",
                "INFO" if online else "WARNING",
            )
        await db.set_account_online(acc["id"], online)


async def online_watcher() -> None:
    while True:
        await asyncio.sleep(config.CHECK_ONLINE_INTERVAL)
        try:
            await check_online()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logging.exception("Ошибка проверки онлайн-статусов")
            await db.log_write("accounts", f"Ошибка проверки статусов: {e!r}", "ERROR")


async def start_login(phone: str, api_id: int, api_hash: str, session_file: str) -> None:
    """Подключить временный клиент и запросить код. Ошибки Telethon пробрасываются."""
    global login_client
    await abort_login()
    client = TelegramClient(
        session_path(session_file), api_id, api_hash, device_model="auto-parser"
    )
    await client.connect()
    await client.send_code_request(phone)
    login_client = client


async def submit_code(phone: str, code: str) -> str:
    """'ok' | 'password' | 'fail'. Ошибки Telethon пробрасываются."""
    global login_client
    if login_client is None:
        return "fail"
    try:
        await login_client.sign_in(phone=phone, code=code)
        return "ok"
    except errors.SessionPasswordNeededError:
        return "password"


async def submit_password(password: str) -> TelegramClient | None:
    global login_client
    if login_client is None:
        return None
    await login_client.sign_in(password=password)
    return login_client


async def abort_login() -> None:
    global login_client
    if login_client is not None:
        try:
            await login_client.disconnect()
        except Exception as e:
            logging.warning(f"Ошибка закрыания login-клиента: {e}")
        login_client = None


async def shutdown() -> None:
    await abort_login()
    for account_id in list(clients):
        await disconnect(account_id)
