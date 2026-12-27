import html
import logging
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import accounts
import db
import jobs
from states import ParseCfg
from utils import IsAdmin, norm_chat, to_int

router = Router(name="parse")
router.callback_query.filter(IsAdmin())
router.message.filter(IsAdmin())


async def _edit(cq: CallbackQuery, text: str, kb: InlineKeyboardMarkup) -> None:
    try:
        if cq.message:
            await cq.message.edit_text(text, reply_markup=kb)
    except Exception as e:
        logging.debug(f"edit_text: {e}")


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data="parse_menu")]]
    )


async def _show(cq: CallbackQuery) -> None:
    chat = await db.get_setting("parse_chat", "")
    limit = await db.get_setting("parse_limit", "1000")
    period = await db.get_setting("parse_period", "24")
    acc_id = await db.get_setting("parse_account", "0")
    acc = await db.get_account(int(acc_id)) if acc_id.isdigit() else None
    acc_str = (
        f"{acc['name']} (#{acc['id']}, {'🟢' if acc['is_online'] else '🔴'})" if acc else "— не задан"
    )
    running, _ = jobs.jobs_running()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⚙️ Откуда", callback_data="parse_chat"),
                InlineKeyboardButton(text="⚙️ Сколько", callback_data="parse_limit"),
            ],
            [
                InlineKeyboardButton(text="⚙️ За время", callback_data="parse_period"),
                InlineKeyboardButton(text="⚙️ Аккаунт", callback_data="parse_acc"),
            ],
            [
                InlineKeyboardButton(text="▶️ Начать парсинг", callback_data="parse_start"),
                InlineKeyboardButton(text="⏹ Остановить", callback_data="parse_stop"),
            ],
            [
                InlineKeyboardButton(text="📤 Выгрузить юзы", callback_data="parse_export"),
            ],
            [InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")],
        ]
    )
    await _edit(
        cq,
        "🔎 <b>Парсинг пользователей</b>\n"
        f"Откуда: {html.escape(chat) if chat else '— не задано'}\n"
        f"Сколько: {limit} чел.\n"
        f"За время: последние {period} ч\n"
        f"Аккаунт: {html.escape(acc_str)}\n"
        f"В базе юзеров: {await db.count_users()} "
        f"(не отправлено: {await db.count_users(unsent=True)})\n"
        f"Статус: {'🟡 идёт парсинг' if running else '⚪️ ожидание'}",
        kb,
    )
    await cq.answer()


@router.callback_query(F.data == "parse_menu")
async def parse_menu(cq: CallbackQuery, state: FSMContext):
    await state.clear()
    await _show(cq)


@router.callback_query(F.data == "parse_start")
async def parse_start(cq: CallbackQuery, bot: Bot):
    chat = await db.get_setting("parse_chat", "")
    acc_id = await db.get_setting("parse_account", "0")
    if not chat or not acc_id.isdigit():
        return await cq.answer("Задайте откуда и аккаунт", show_alert=True)
    if accounts.get_client(int(acc_id)) is None:
        return await cq.answer("Аккаунт офлайн — включите его в разделе Аккаунты", show_alert=True)
    if not jobs.start_parse(bot):
        return await cq.answer("Парсинг уже идёт", show_alert=True)
    await cq.answer("Парсинг запущен")
    await _show(cq)


@router.callback_query(F.data == "parse_stop")
async def parse_stop_cb(cq: CallbackQuery):
    if jobs.stop_parse():
        await cq.answer("Останавливаю…")
    else:
        await cq.answer("Парсинг не запущен")
    await _show(cq)


@router.callback_query(F.data == "parse_export")
async def parse_export_cb(cq: CallbackQuery):
    usernames = await db.get_all_usernames()
    if not usernames:
        return await cq.answer("В базе нет юзеров — запустите парсинг", show_alert=True)
    content = "\n".join("@" + u for u in usernames)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    try:
        await cq.message.answer_document(
            BufferedInputFile(content.encode("utf-8"), filename=f"users_{stamp}.txt"),
            caption=f"📤 Юзеров в базе: {len(usernames)}",
        )
        await cq.answer("Отправил файл")
    except Exception as e:
        logging.warning(f"Выгрузка юзеров не удалась: {e}")
        await cq.answer("Ошибка выгрузки", show_alert=True)
@router.callback_query(F.data == "parse_chat")
async def parse_chat_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(ParseCfg.chat)
    await _edit(
        cq,
        "Отправьте чат, откуда собирать юзеров:\n@username, t.me/... или -100...\n(/cancel — отмена)",
        _cancel_kb(),
    )
    await cq.answer()


@router.message(ParseCfg.chat, F.text)
async def parse_chat_set(m: Message, state: FSMContext):
    chat = norm_chat(m.text)
    if chat is None:
        return await m.answer("Некорректный чат. Пример: @durov или -1001234567890")
    await db.set_setting("parse_chat", chat)
    await db.log_write("parse", f"Чат парсинга → {chat}")
    await state.clear()
    await m.answer(f"✅ Откуда: {html.escape(chat)}")


@router.callback_query(F.data == "parse_limit")
async def parse_limit_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(ParseCfg.limit)
    await _edit(cq, "Сколько юзеров собрать (целое число, только цифры):\nПример: 500", _cancel_kb())
    await cq.answer()


@router.message(ParseCfg.limit, F.text)
async def parse_limit_set(m: Message, state: FSMContext):
    value = to_int(m.text)
    if value is None or not (1 <= value <= 100000):
        return await m.answer("Нужно целое число от 1 до 100000. Пример: 500")
    await db.set_setting("parse_limit", str(value))
    await db.log_write("parse", f"Лимит парсинга → {value}")
    await state.clear()
    await m.answer(f"✅ Лимит: {value} юзеров")


@router.callback_query(F.data == "parse_period")
async def parse_period_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(ParseCfg.period)
    await _edit(
        cq,
        "За какое время собирать: последние N часов (целое число, 1–720).\n"
        "Пример: 24 — юзеры, писавшие в чат за последние сутки",
        _cancel_kb(),
    )
    await cq.answer()


@router.message(ParseCfg.period, F.text)
async def parse_period_set(m: Message, state: FSMContext):
    value = to_int(m.text)
    if value is None or not (1 <= value <= 720):
        return await m.answer("Нужно целое число часов от 1 до 720. Пример: 24")
    await db.set_setting("parse_period", str(value))
    await db.log_write("parse", f"Период парсинга → {value} ч")
    await state.clear()
    await m.answer(f"✅ Период: последние {value} ч")


@router.callback_query(F.data == "parse_acc")
async def parse_acc_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(ParseCfg.account)
    accs = await db.get_accounts()
    lines = "\n".join(
        f"#{a['id']} — {a['name']} ({'🟢' if a['is_online'] else '🔴'})" for a in accs
    ) or "нет аккаунтов"
    await _edit(cq, f"Каким аккаунтом парсить? Введите ID:\n{lines}", _cancel_kb())
    await cq.answer()


@router.message(ParseCfg.account, F.text)
async def parse_acc_set(m: Message, state: FSMContext):
    value = to_int(m.text)
    if value is None:
        return await m.answer("ID — только цифры.")
    acc = await db.get_account(value)
    if acc is None:
        return await m.answer("Аккаунт не найден. Введите ID из списка.")
    await db.set_setting("parse_account", str(value))
    await db.log_write("parse", f"Аккаунт парсинга → #{value} {acc['name']}")
    await state.clear()
    await m.answer(f"✅ Аккаунт парсинга: {html.escape(str(acc['name']))} (#{value})")

