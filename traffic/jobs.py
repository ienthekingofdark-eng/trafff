import asyncio
import io
import logging
import random
import time
from datetime import datetime, timedelta, timezone

from aiogram.types import BufferedInputFile
from telethon import errors
from telethon.tl.types import MessageEntityCustomEmoji

import accounts
import config
import db
from utils import MIN_PAUSE, parse_mail_html, spin

parse_stop = asyncio.Event()
mail_stop = asyncio.Event()
parse_task: asyncio.Task | None = None
mail_task: asyncio.Task | None = None

SPAM_ERRORS = (
    errors.PeerFloodError,
)

# Ошибки конкретного получателя (закрытая личка, блокировка и т.п.),
# а не спамблок аккаунта: такого юзера пропускаем и продолжаем рассылку.
TARGET_ERRORS = (
    errors.ChatWriteForbiddenError,
    errors.UserBannedInChannelError,
    errors.UserPrivacyRestrictedError,
    errors.UserIsBlockedError,
)


def jobs_running() -> tuple[bool, bool]:
    p = parse_task is not None and not parse_task.done()
    m = mail_task is not None and not mail_task.done()
    return p, m


def start_parse(bot) -> bool:
    global parse_task
    if parse_task is not None and not parse_task.done():
        return False
    parse_stop.clear()
    parse_task = asyncio.create_task(run_parse(bot))
    return True


def stop_parse() -> bool:
    if parse_task is not None and not parse_task.done():
        parse_stop.set()
        return True
    return False


def start_mail(bot) -> bool:
    global mail_task
    if mail_task is not None and not mail_task.done():
        return False
    mail_stop.clear()
    mail_task = asyncio.create_task(run_mail(bot))
    return True


def stop_mail() -> bool:
    if mail_task is not None and not mail_task.done():
        mail_stop.set()
        return True
    return False


async def _report(
    bot, text: str, document_name: str | None = None, content: str | None = None
) -> None:
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text)
            if document_name and content is not None:
                await bot.send_document(
                    admin_id,
                    BufferedInputFile(
                        content.encode("utf-8"), filename=document_name
                    ),
                )
        except Exception as e:
            logging.warning(f"Отчёт админу {admin_id} не доставлен: {e}")


def _setting_int(raw: str, default: int) -> int:
    return int(raw) if raw.isdigit() else default


async def run_parse(bot) -> None:
    collected = 0
    try:
        acc_id = _setting_int(await db.get_setting("parse_account", "0"), 0)
        chat = (await db.get_setting("parse_chat", "")).strip()
        limit = _setting_int(await db.get_setting("parse_limit", "1000"), 1000)
        hours = _setting_int(await db.get_setting("parse_period", "24"), 24)
        client = accounts.get_client(acc_id)
        if client is None or not chat:
            await _report(bot, "❌ Парсинг не запущен: задайте аккаунт и чат в настройках парсинга.")
            return
        await db.log_write("parse", f"Старт парсинга '{chat}': до {limit} юзеров, период {hours} ч")
        started = time.monotonic()
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        await db.clear_users()
        seen: set[int] = set()
        last_progress = started
        async for msg in client.iter_messages(chat, offset_date=since, reverse=True):
            if parse_stop.is_set():
                break
            sender = msg.sender
            if sender is None or getattr(sender, "bot", False):
                continue
            username = getattr(sender, "username", None)
            if not username or sender.id in seen:
                continue
            seen.add(sender.id)
            if await db.add_user(sender.id, username, chat):
                collected += 1
                if collected >= limit:
                    break
            if time.monotonic() - last_progress >= 60:
                last_progress = time.monotonic()
                await _report(bot, f"🔎 Парсинг идёт: собрано {collected}/{limit}")
        elapsed = int(time.monotonic() - started)
        usernames = await db.get_all_usernames()
        content = "\n".join("@" + u for u in usernames)
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        stopped = " (остановлено вручную)" if parse_stop.is_set() else ""
        await db.log_write("parse", f"Парсинг '{chat}' завершён: {collected} юзеров за {elapsed} с")
        await _report(
            bot,
            f"✅ Парсинг{stopped} завершён.\n"
            f"Собрано: <b>{collected}</b> юзеров за {elapsed} сек.\n"
            f"Источник: {chat}\nСписок в файле ⬇️",
            document_name=f"users_{stamp}.txt",
            content=content,
        )
    except errors.FloodWaitError as e:
        await db.log_write("parse", f"FloodWait {e.seconds}s при парсинге", "WARNING")
        await _report(bot, f"⚠️ FloodWait {e.seconds} сек — парсинг прерван. Собрано: {collected}")
    except Exception as e:
        logging.exception("Ошибка парсинга")
        await db.log_write("parse", f"Ошибка парсинга: {e!r}", "ERROR")
        await _report(bot, f"❌ Ошибка парсинга: {e!r}. Собрано: {collected}")
async def run_mail(bot) -> None:
    sent = failed = 0
    total = 0
    try:
        acc_id = _setting_int(await db.get_setting("mail_account", "0"), 0)
        client = accounts.get_client(acc_id)
        text_tmpl = (await db.get_setting("mail_text", "")).strip()
        lo = max(MIN_PAUSE, await db.get_setting_int("mail_delay_min", 30))
        hi = await db.get_setting_int("mail_delay_max", 60)
        batch = await db.get_setting_int("mail_batch", 0)
        if hi < lo:
            hi = lo
        users = await db.get_unsent_users(batch)
        total = len(users)
        if client is None:
            await _report(bot, "❌ Рассылка не запущена: аккаунт офлайн — включите его в разделе Аккаунты.")
            return
        if not text_tmpl or total == 0:
            await _report(bot, "❌ Рассылка не запущена: нужен текст и юзеры в базе.")
            return
        mail_text_probe, mail_entities_probe = parse_mail_html(text_tmpl)
        try:
            await client.send_message(
                "me", mail_text_probe, formatting_entities=mail_entities_probe
            )
            can_premium_emoji = True
        except errors.PremiumAccountRequiredError:
            can_premium_emoji = False
            await db.log_write(
                "mail",
                "Аккаунт без Telegram Premium — премиум-эмодзи в тексте будут заменены обычными",
                "WARNING",
            )
            await _report(
                bot,
                "⚠️ У аккаунта рассылки нет Telegram Premium — премиум-эмодзи из текста заменятся обычными эмодзи.",
            )
        except Exception as e:
            await db.log_write("mail", f"Пробная отправка не удалась: {e!r}", "WARNING")
            can_premium_emoji = True
        await db.log_write(
            "mail",
            f"Старт рассылки: {total} получателей"
            + (f" (пакет {batch})" if batch else "")
            + f", задержка {lo}–{hi} с",
        )
        spamblocked = False
        for u in users:
            if mail_stop.is_set():
                break
            if u["username"]:
                target: str | int = "@" + u["username"]
                body = spin(text_tmpl).replace("{юзер}", "@" + u["username"]) if text_tmpl else ""
            else:
                target = int(u["tg_id"])
                body = spin(text_tmpl) if text_tmpl else ""
            ok = True
            if body.strip():
                mail_text, mail_entities = parse_mail_html(body)
                if not can_premium_emoji:
                    mail_entities = [
                        e for e in mail_entities
                        if not isinstance(e, MessageEntityCustomEmoji)
                    ]
                try:
                    await client.send_message(target, mail_text, formatting_entities=mail_entities)
                except errors.FloodWaitError as e:
                    await db.log_write("mail", f"FloodWait {e.seconds}s при рассылке", "WARNING")
                    await asyncio.sleep(e.seconds + 1)
                    try:
                        await client.send_message(target, mail_text, formatting_entities=mail_entities)
                    except Exception as e2:
                        ok = False
                        await db.log_write("mail", f"Не отправлено {target}: {e2!r}", "ERROR")
                except errors.PremiumAccountRequiredError:
                    can_premium_emoji = False
                    mail_entities = [
                        e for e in mail_entities
                        if not isinstance(e, MessageEntityCustomEmoji)
                    ]
                    try:
                        await client.send_message(target, mail_text, formatting_entities=mail_entities)
                    except Exception as e2:
                        ok = False
                        await db.log_write("mail", f"Не отправлено {target}: {e2!r}", "ERROR")
                except SPAM_ERRORS as e:
                    spamblocked = True
                    await db.log_write("mail", f"Спамблок при отправке {target}: {e!r}", "ERROR")
                    break
                except TARGET_ERRORS as e:
                    ok = False
                    await db.log_write(
                        "mail",
                        f"Не отправлено {target}: ограничение получателя: {e!r}",
                        "WARNING",
                    )
                except Exception as e:
                    ok = False
                    await db.log_write("mail", f"Не отправлено {target}: {e!r}", "ERROR")
            if ok:
                sent += 1
            else:
                failed += 1
            await db.delete_user(u["id"])
            if sent and sent % 25 == 0:
                await _report(bot, f"📨 Рассылка идёт: {sent}/{total}")
            await asyncio.sleep(random.randint(lo, hi))
        left = await db.count_users()
        usernames_left = await db.get_all_usernames()
        base_content = "\n".join("@" + x for x in usernames_left)
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        stopped = " (остановлено вручную)" if mail_stop.is_set() else ""
        if spamblocked:
            await db.log_write("mail", f"Рассылка остановлена: спамблок. Отправлено {sent}", "WARNING")
            await _report(
                bot,
                f"🚫 <b>Спамблок!</b> Рассылка остановлена.\n"
                f"Отправлено: <b>{sent}</b> из {total}\n"
                f"Ошибок: {failed}\nОсталось в базе: {left}\n"
                f"Обновлённая база в файле ⬇️",
                document_name=f"base_left_{stamp}.txt" if base_content else None,
                content=base_content if base_content else None,
            )
        else:
            await db.log_write("mail", f"Рассылка{stopped} завершена: {sent}/{total}, ошибок {failed}")
            await _report(
                bot,
                f"✅ Рассылка{stopped} завершена.\n"
                f"Отправлено: <b>{sent}</b> из {total} людям\n"
                f"Ошибок: {failed}\nОсталось в базе: {left}\n"
                f"Обновлённая база (без разосланных) в файле ⬇️",
                document_name=f"base_left_{stamp}.txt" if base_content else None,
                content=base_content if base_content else None,
            )
    except Exception as e:
        logging.exception("Ошибка рассылки")
        await db.log_write("mail", f"Ошибка рассылки: {e!r}", "ERROR")
        await _report(bot, f"❌ Ошибка рассылки: {e!r}. Отправлено до сбоя: {sent}")

