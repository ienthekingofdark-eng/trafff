import asyncio
import html
import logging
import time

from aiogram import Dispatcher, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import accounts
import db
from states import EditBase
from utils import IsAdmin, parse_delays, spawn_background_instance

router = Router(name="common")
router.callback_query.filter(IsAdmin())
router.message.filter(IsAdmin())

_pending_bg = 0.0


def main_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👤 Аккаунты", callback_data="acc_list")],
            [
                InlineKeyboardButton(text="🔎 Парсинг", callback_data="parse_menu"),
                InlineKeyboardButton(text="📨 Рассылка", callback_data="mail_menu"),
            ],
            [
                InlineKeyboardButton(text="⚙️ Настройки", callback_data="base_menu"),
                InlineKeyboardButton(text="🚀 В фон", callback_data="bot_bg"),
            ],
            [InlineKeyboardButton(text="📋 Логи", callback_data="logs")],
        ]
    )


@router.message(CommandStart())
async def cmd_start(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Главное меню", reply_markup=main_menu_kb())


@router.callback_query(F.data == "menu")
async def menu_cb(cq: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        if cq.message:
            await cq.message.edit_text("Главное меню", reply_markup=main_menu_kb())
    except Exception as e:
        logging.debug(f"edit_text: {e}")
    await cq.answer()


@router.callback_query(F.data == "bot_bg")
async def bot_bg_cb(cq: CallbackQuery, dp: Dispatcher):
    """Запуск бота фоновым процессом Windows и остановка текущего экземпляра."""
    global _pending_bg
    now_ts = time.time()
    if _pending_bg <= now_ts - 60:
        _pending_bg = now_ts
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🚀 Подтвердить запуск в фоне", callback_data="bot_bg")],
                [InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")],
            ]
        )
        try:
            if cq.message:
                await cq.message.edit_text(
                    "🚀 Запустить бота как фоновый процесс Windows?\n"
                    "Новый экземпляр стартует без окна консоли (логи: run_out.log / run_err.log),\n"
                    "а этот экземпляр остановится — консоль можно будет закрыть.\n"
                    "Нажмите ещё раз для подтверждения.",
                    reply_markup=kb,
                )
        except Exception as e:
            logging.debug(f"edit_text: {e}")
        return await cq.answer()

    _pending_bg = 0.0
    ok, info = spawn_background_instance()
    if not ok:
        return await cq.answer(f"Не удалось запустить фоновый процесс: {info}", show_alert=True)
    await db.log_write("system", f"Бот запущен в фоновом режиме ({info})")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")]]
    )
    try:
        if cq.message:
            await cq.message.edit_text(
                f"🚀 Бот запущен в фоновом режиме ({info}).\n"
                "Через несколько секунд этот экземпляр остановится — консоль можно закрыть.\n"
                "Бот пришлёт уведомление «Бот запущен», когда фоновый экземпляр поднимется.",
                reply_markup=kb,
            )
    except Exception as e:
        logging.debug(f"edit_text: {e}")
    await cq.answer("Запущено в фоне")
    await asyncio.sleep(1.5)  # даём отправиться сообщениям
    await dp.stop_polling()  # плавная остановка текущего экземпляра


@router.message(StateFilter("*"), Command("cancel"))
async def cmd_cancel(m: Message, state: FSMContext):
    await state.clear()
    await accounts.abort_login()
    await m.answer("Отменено.", reply_markup=main_menu_kb())


@router.callback_query(F.data == "base_menu")
async def base_menu(cq: CallbackQuery, state: FSMContext):
    await state.clear()
    lo = await db.get_setting_int("mail_delay_min", 30)
    hi = await db.get_setting_int("mail_delay_max", 60)
    users_all = await db.count_users()
    users_unsent = await db.count_users(unsent=True)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⏱ Задержки рассылки", callback_data="base_delays")],
            [InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")],
        ]
    )
    try:
        if cq.message:
            await cq.message.edit_text(
                "⚙️ Настройки\n"
                f"Задержка рассылки: <b>{lo}–{hi}</b> сек (минимум 5)\n"
                f"Юзеров в базе: {users_all} (не отправлено: {users_unsent})",
                reply_markup=kb,
            )
    except Exception as e:
        logging.debug(f"edit_text: {e}")
    await cq.answer()


@router.callback_query(F.data == "base_delays")
async def base_delays_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(EditBase.delays)
    try:
        if cq.message:
            await cq.message.edit_text(
                "Введите задержку между сообщениями рассылки: min и max в секундах через пробел.\n"
                "Минимум 5 сек. Если min > max, max подтянется к min.\n"
                "Пример: 30 60"
            )
    except Exception as e:
        logging.debug(f"edit_text: {e}")
    await cq.answer()


@router.message(EditBase.delays, F.text)
async def base_delays_set(m: Message, state: FSMContext):
    delays = parse_delays(m.text)
    if delays is None:
        return await m.answer("Нужно два целых числа ≥ 5. Пример: 30 60")
    lo, hi = delays
    await db.set_setting("mail_delay_min", str(lo))
    await db.set_setting("mail_delay_max", str(hi))
    await db.log_write("settings", f"Задержка рассылки → {lo}–{hi} сек")
    await state.clear()
    await m.answer(f"✅ Сохранено: задержка рассылки {lo}–{hi} сек")


@router.callback_query(F.data == "logs")
async def logs_cb(cq: CallbackQuery):
    rows = await db.get_logs(20)
    if not rows:
        text = "Логов пока нет."
    else:
        text = "\n".join(
            f"{r['ts']} [{r['level']}] {html.escape(r['category'])}: "
            f"{html.escape(r['message'][:110])}"
            for r in reversed(rows)
        )
        text = text[-4000:]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")]]
    )
    try:
        if cq.message:
            await cq.message.edit_text(
                f"📋 Последние события:\n\n<code>{text}</code>", reply_markup=kb
            )
    except Exception as e:
        logging.debug(f"edit_text: {e}")
    await cq.answer()
