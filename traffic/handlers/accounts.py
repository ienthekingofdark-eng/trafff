import html
import logging
import random
import time

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from telethon import TelegramClient, errors

import accounts
import config
import db
from handlers.common import main_menu_kb
from states import AddAccount
from utils import IsAdmin, cb, cb_arg

router = Router(name="accounts")
router.callback_query.filter(IsAdmin())
router.message.filter(IsAdmin())

PAGE_SIZE = 5
_pending_delete: dict[int, float] = {}


def _mark(online: bool) -> str:
    return "🟢" if online else "🔴"


async def _edit(cq: CallbackQuery, text: str, kb: InlineKeyboardMarkup) -> None:
    try:
        if cq.message:
            await cq.message.edit_text(text, reply_markup=kb)
    except Exception as e:
        logging.debug(f"edit_text: {e}")


async def _show_list(cq: CallbackQuery, page: int) -> None:
    accs = await db.get_accounts()
    online = sum(1 for a in accs if a["is_online"])
    total_pages = max(1, (len(accs) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    rows = [
        [
            InlineKeyboardButton(
                text=f"{_mark(a['is_online'])} {a['name']} (#{a['id']})",
                callback_data=cb("acct", a["id"]),
            )
        ]
        for a in accs[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    ]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=cb("pt", page - 1)))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=cb("pf", page + 1)))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="➕ Добавить аккаунт", callback_data="acc_add")])
    rows.append([InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")])
    await _edit(
        cq,
        f"👤 Аккаунты: {online}/{len(accs)} онлайн, страница {page + 1}/{total_pages}",
        InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await cq.answer()


@router.callback_query(F.data == "acc_list")
async def acc_list(cq: CallbackQuery, state: FSMContext):
    await state.clear()
    _pending_delete.clear()
    await _show_list(cq, 0)


@router.callback_query(F.data.startswith("pf:"))
async def acc_page_next(cq: CallbackQuery):
    raw = cb_arg(cq.data, "pf:")
    await _show_list(cq, int(raw) if raw.isdigit() else 0)


@router.callback_query(F.data.startswith("pt:"))
async def acc_page_prev(cq: CallbackQuery):
    raw = cb_arg(cq.data, "pt:")
    await _show_list(cq, int(raw) if raw.isdigit() else 0)


def _delete_kb(account_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🗑 Подтвердить удаление", callback_data=cb("accf", account_id))],
            [InlineKeyboardButton(text="⬅️ К списку", callback_data="acc_list")],
        ]
    )


async def _show_card(cq: CallbackQuery, account_id: int) -> None:
    acc = await db.get_account(account_id)
    if acc is None:
        return await cq.answer("Аккаунт не найден", show_alert=True)
    status = "🟢 онлайн" if acc["is_online"] else "🔴 офлайн"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔌 Включить" if not acc["is_online"] else "🔌 Выключить",
                    callback_data=cb("acc_o", account_id),
                )
            ],
            [InlineKeyboardButton(text="🗑 Удалить", callback_data=cb("accf", account_id))],
            [InlineKeyboardButton(text="⬅️ К списку", callback_data="acc_list")],
        ]
    )
    await _edit(
        cq,
        f"👤 Аккаунт #{acc['id']}\n"
        f"Имя: {html.escape(str(acc['name']))}\n"
        f"Телефон: {html.escape(acc['phone'])}\n"
        f"Статус: {status}\n"
        f"API_ID: {acc['api_id']}\n"
        f"Добавлен: {acc['created_at']}",
        kb,
    )
    await cq.answer()
@router.callback_query(F.data.startswith("acct:"))
async def acc_card(cq: CallbackQuery, state: FSMContext):
    await state.clear()
    raw = cb_arg(cq.data, "acct:")
    if raw.isdigit():
        _pending_delete.pop(int(raw), None)
        await _show_card(cq, int(raw))
    else:
        await cq.answer()


@router.callback_query(F.data.startswith("acc_o:"))
async def acc_toggle(cq: CallbackQuery):
    raw = cb_arg(cq.data, "acc_o:")
    if not raw.isdigit():
        return await cq.answer()
    account_id = int(raw)
    acc = await db.get_account(account_id)
    if acc is None:
        return await cq.answer("Аккаунт не найден", show_alert=True)
    turn_on = not acc["is_online"]
    if turn_on:
        client = await accounts.reconnect(account_id)
        await db.set_account_online(account_id, client is not None)
        await db.log_write(
            "accounts",
            f"Аккаунт {acc['name']} включён вручную: "
            f"{'онлайн' if client else 'подключить не удалось'}",
            "INFO" if client else "ERROR",
        )
    else:
        await accounts.disconnect(account_id)
        await db.set_account_online(account_id, False)
        await db.log_write("accounts", f"Аккаунт {acc['name']} выключен вручную")
    await _show_card(cq, account_id)


@router.callback_query(F.data.startswith("accf:"))
async def acc_delete(cq: CallbackQuery):
    raw = cb_arg(cq.data, "accf:")
    if not raw.isdigit():
        return await cq.answer()
    account_id = int(raw)
    acc = await db.get_account(account_id)
    if acc is None:
        _pending_delete.pop(account_id, None)
        return await cq.answer("Аккаунт не найден", show_alert=True)
    now_ts = time.time()
    if _pending_delete.get(account_id, 0) > now_ts - 60:
        _pending_delete.pop(account_id, None)
        await accounts.disconnect(account_id)
        await db.delete_account(account_id)
        await db.log_write(
            "accounts", f"Аккаунт {acc['name']} удалён (вместе с источниками)", "WARNING"
        )
        await cq.answer("Удалён")
        await _show_list(cq, 0)
    else:
        _pending_delete[account_id] = now_ts
        await _edit(
            cq,
            "⚠️ Точно удалить аккаунт? Его источники будут удалены тоже.\n"
            "Нажмите 🗑 ещё раз для подтверждения.",
            _delete_kb(account_id),
        )
        await cq.answer()


@router.callback_query(F.data == "acc_add")
async def acc_add_start(cq: CallbackQuery, state: FSMContext):
    await state.set_state(AddAccount.phone)
    await _edit(cq, "Отправьте номер телефона в формате +79991234567\n(/cancel — отмена)", main_menu_kb())
    await cq.answer()

@router.message(AddAccount.phone, F.text)
async def acc_add_phone(m: Message, state: FSMContext):
    digits = m.text.strip().lstrip("+").replace(" ", "").replace("-", "")
    if not digits.isdigit() or len(digits) < 7:
        return await m.answer("Некорректный номер. Пример: +79991234567")
    await state.update_data(phone="+" + digits)
    await state.set_state(AddAccount.api)
    await m.answer(
        "Отправьте API_ID и API_HASH через пробел (данные с my.telegram.org),\n"
        "или /skip — использовать значения из .env"
    )


@router.message(AddAccount.api, Command("skip"))
async def acc_add_api_skip(m: Message, state: FSMContext):
    if not (config.DEFAULT_API_ID and config.DEFAULT_API_HASH):
        return await m.answer("В .env нет API_ID/API_HASH — укажите вручную.")
    await state.update_data(api_id=config.DEFAULT_API_ID, api_hash=config.DEFAULT_API_HASH)
    await _send_code(m, state)


@router.message(AddAccount.api, F.text)
async def acc_add_api(m: Message, state: FSMContext):
    parts = m.text.split()
    if len(parts) != 2 or not parts[0].isdigit() or len(parts[1]) < 8:
        return await m.answer(
            "Формат: <API_ID> <API_HASH>.\nПример: 12345 abcdef0123456789abcdef0123456789"
        )
    await state.update_data(api_id=int(parts[0]), api_hash=parts[1].strip())
    await _send_code(m, state)


async def _send_code(m: Message, state: FSMContext):
    data = await state.get_data()
    session_file = f"acc_{int(time.time())}_{random.randint(1000, 9999)}"
    client = TelegramClient(
        accounts.session_path(session_file),
        data["api_id"],
        data["api_hash"],
        device_model="auto-parser",
    )
    try:
        await client.connect()
        await client.send_code_request(data["phone"])
    except errors.FloodWaitError as e:
        await client.disconnect()
        await db.log_write(
            "accounts",
            f"FloodWait {e.seconds}s при отправке кода на {data['phone']}",
            "WARNING",
        )
        return await m.answer(f"Telegram просит подождать {e.seconds} сек. Повторите позже.")
    except errors.ApiIdInvalidError:
        await client.disconnect()
        return await m.answer("Неверные API_ID/API_HASH. Начните заново: /start")
    except Exception as e:
        logging.warning(f"Ошибка отправки кода: {e}")
        await client.disconnect()
        await db.log_write("accounts", f"Ошибка отправки кода: {e!r}", "ERROR")
        return await m.answer("Ошибка связи с Telegram. Начните заново: /start")
    accounts.set_login_client(client)
    await state.update_data(session_file=session_file)
    await state.set_state(AddAccount.code)
    await m.answer("Введите код подтверждения из Telegram.")


@router.message(AddAccount.code, F.text)
async def acc_add_code(m: Message, state: FSMContext):
    data = await state.get_data()
    code = m.text.strip().replace(" ", "")
    if not code.isdigit():
        return await m.answer("Код должен состоять из цифр.")
    try:
        result = await accounts.submit_code(data["phone"], code)
    except errors.PhoneCodeInvalidError:
        return await m.answer("Неверный код, попробуйте ещё раз.")
    except errors.PhoneCodeExpiredError:
        await accounts.abort_login()
        await state.clear()
        return await m.answer("Код истёк. Начните заново: /start")
    except errors.FloodWaitError as e:
        await db.log_write("accounts", f"FloodWait {e.seconds}s при вводе кода", "WARNING")
        return await m.answer(f"FloodWait {e.seconds} сек. Повторите позже.")
    if result == "password":
        await state.set_state(AddAccount.password)
        return await m.answer("У аккаунта включена 2FA. Отправьте пароль.")
    if result == "ok":
        await _finalize(m, state)
    else:
        await state.clear()
        await m.answer("Сессия входа потеряна. Начните заново: /start")


@router.message(AddAccount.password, F.text)
async def acc_add_password(m: Message, state: FSMContext):
    try:
        client = await accounts.submit_password(m.text.strip())
    except errors.PasswordHashInvalidError:
        return await m.answer("Неверный пароль, попробуйте ещё раз.")
    except errors.FloodWaitError as e:
        await db.log_write("accounts", f"FloodWait {e.seconds}s при вводе пароля", "WARNING")
        return await m.answer(f"FloodWait {e.seconds} сек. Повторите позже.")
    if client is None:
        await state.clear()
        return await m.answer("Сессия входа потеряна. Начните заново: /start")
    await _finalize(m, state)


async def _finalize(m: Message, state: FSMContext):
    data = await state.get_data()
    client = accounts.take_login_client()
    await state.clear()
    if client is None:
        return await m.answer("Сессия входа потеряна. Начните заново: /start")
    try:
        me = await client.get_me()
    except Exception as e:
        logging.warning(f"get_me после входа не удался: {e}")
        me = None
    name = data["phone"]
    if me is not None:
        name = getattr(me, "username", None) or getattr(me, "first_name", None) or data["phone"]
    account_id = await db.add_account(
        str(name), data["phone"], data["session_file"], data["api_id"], data["api_hash"]
    )
    accounts.bind_client(account_id, client)
    await db.set_account_online(account_id, True)
    await db.log_write("accounts", f"Добавлен аккаунт {name} ({data['phone']})")
    await m.answer(f"✅ Аккаунт {html.escape(str(name))} добавлен и онлайн.")

