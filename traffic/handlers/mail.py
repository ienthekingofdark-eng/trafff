import html
import logging
import re
import time

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import accounts
import db
import jobs
from states import MailCfg
from utils import IsAdmin, norm_user_token, parse_delays, to_int

router = Router(name="mail")
router.callback_query.filter(IsAdmin())
router.message.filter(IsAdmin())

_pending_clear = 0.0


async def _edit(cq: CallbackQuery, text: str, kb: InlineKeyboardMarkup) -> None:
    try:
        if cq.message:
            await cq.message.edit_text(text, reply_markup=kb)
    except Exception as e:
        logging.debug(f"edit_text: {e}")


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data="mail_menu")]]
    )


async def _show(cq: CallbackQuery) -> None:
    text_tmpl = await db.get_setting("mail_text", "")
    preview = (text_tmpl[:80] + "…") if len(text_tmpl) > 80 else (text_tmpl or "— не задан")
    acc_id = await db.get_setting("mail_account", "0")
    acc = await db.get_account(int(acc_id)) if acc_id.isdigit() else None
    acc_str = (
        f"{acc['name']} (#{acc['id']}, {'🟢' if acc['is_online'] else '🔴'})" if acc else "— не задан"
    )
    lo = await db.get_setting_int("mail_delay_min", 30)
    hi = await db.get_setting_int("mail_delay_max", 60)
    batch = await db.get_setting_int("mail_batch", 0)
    _, running = jobs.jobs_running()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Текст", callback_data="mail_text"),
                InlineKeyboardButton(text="👥 Вставить юзы", callback_data="mail_users"),
            ],
            [
                InlineKeyboardButton(text="🧹 Очистить юзы", callback_data="mail_clear"),
                InlineKeyboardButton(text="⏱ Задержки", callback_data="mail_delays"),
            ],
            [
                InlineKeyboardButton(text="⚙️ Аккаунт", callback_data="mail_acc"),
                InlineKeyboardButton(text="🔢 Сколько отправить", callback_data="mail_batch"),
            ],
            [
                InlineKeyboardButton(text="▶️ Начать рассылку", callback_data="mail_start"),
                InlineKeyboardButton(text="⏹ Остановить", callback_data="mail_stop"),
            ],
            [InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")],
        ]
    )
    await _edit(
        cq,
        "📨 <b>Рассылка</b>\n"
        f"Текст: {html.escape(preview)}\n"
        f"Юзеров: {await db.count_users()} (не отправлено: {await db.count_users(unsent=True)})\n"
        f"За раз отправить: <b>{'все' if batch == 0 else str(batch)}</b>\n"
        f"Задержка: {lo}–{hi} сек\n"
        f"Аккаунт: {html.escape(acc_str)}\n"
        f"Статус: {'🟡 идёт рассылка' if running else '⚪️ ожидание'}\n\n"
        "В тексте: спинтакс {вариант1|вариант2}, подстановка {юзер},\n"
        "премиум-эмодзи (вставьте их в текст прямо в Telegram)\n"
        "Отправленные удаляются из базы, в конце приходит обновлённая база файлом.",
        kb,
    )
    await cq.answer()


@router.callback_query(F.data == "mail_menu")
async def mail_menu(cq: CallbackQuery, state: FSMContext):
    await state.clear()
    await _show(cq)


@router.callback_query(F.data == "mail_start")
async def mail_start(cq: CallbackQuery, bot: Bot):
    acc_id = await db.get_setting("mail_account", "0")
    if not acc_id.isdigit():
        return await cq.answer("Задайте аккаунт рассылки", show_alert=True)
    if accounts.get_client(int(acc_id)) is None:
        return await cq.answer("Аккаунт офлайн — включите его в разделе Аккаунты", show_alert=True)
    if not (await db.get_setting("mail_text", "")).strip():
        return await cq.answer("Задайте текст рассылки", show_alert=True)
    if await db.count_users(unsent=True) == 0:
        return await cq.answer("Нет юзеров для рассылки", show_alert=True)
    if not jobs.start_mail(bot):
        return await cq.answer("Рассылка уже идёт", show_alert=True)
    await cq.answer("Рассылка запущена")
    await _show(cq)


@router.callback_query(F.data == "mail_stop")
async def mail_stop_cb(cq: CallbackQuery):
    if jobs.stop_mail():
        await cq.answer("Останавливаю…")
    else:
        await cq.answer("Рассылка не запущена")
    await _show(cq)
@router.callback_query(F.data == "mail_text")
async def mail_text_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(MailCfg.text)
    await _edit(
        cq,
        "Отправьте текст рассылки.\n"
        "Форматируйте прямо здесь в Telegram (курсив, жирный, подчёркнутый и т.д.) — всё сохранится,\n"
        "вставляйте премиум-эмодзи прямо в текст — они уйдут получателям как есть,\n"
        "или используйте HTML-теги: &lt;b&gt;жирный&lt;/b&gt;, &lt;i&gt;курсив&lt;/i&gt;, &lt;u&gt;подчёркнутый&lt;/u&gt;, "
        "&lt;s&gt;зачёркнутый&lt;/s&gt;, &lt;code&gt;моноширинный&lt;/code&gt;, &lt;spoiler&gt;спойлер&lt;/spoiler&gt;.\n"
        "Подстановки: {юзер} — юзернейм получателя, спинтакс: {Привет|Здорово}.\n"
        "'нет' — убрать текст. (/cancel — отмена)",
        _cancel_kb(),
    )
    await cq.answer()


@router.message(MailCfg.text, F.text)
async def mail_text_set(m: Message, state: FSMContext):
    from utils import entities_to_html, parse_mail_html

    raw = m.text
    if raw.strip().lower() == "нет":
        await db.set_setting("mail_text", "")
        await db.log_write("mail", "Текст рассылки убран")
        await state.clear()
        return await m.answer("✅ Текст рассылки убран.")
    if m.entities:
        text = entities_to_html(raw, list(m.entities))
    else:
        text = raw
    text = text.strip()[:3500]
    if text and not m.entities and "<" in text:
        try:
            parsed_probe, _ = parse_mail_html(text)
            if parsed_probe != text:
                text = html.escape(raw).strip()[:3500]
        except Exception:
            text = html.escape(raw).strip()[:3500]
    if text:
        try:
            parse_mail_html(text)
        except Exception as e:
            return await m.answer(f"Ошибка разметки HTML: {e}\nИсправьте и отправьте снова.")
    await db.set_setting("mail_text", text)
    await db.log_write("mail", "Текст рассылки обновлён (с форматированием)" if m.entities else "Текст рассылки обновлён")
    await state.clear()
    await m.answer("✅ Текст рассылки сохранён вместе с форматированием." if m.entities else "✅ Текст рассылки сохранён.")


@router.callback_query(F.data == "mail_users")
async def mail_users_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(MailCfg.users)
    await _edit(
        cq,
        "Отправляйте юзеров: @username, t.me/link или числовой ID.\n"
        "Можно пачкой в одном сообщении (через пробел/запятую/с новой строки), можно несколькими сообщениями.\n"
        "Завершение: отправьте слово «готово». (/cancel — отмена)",
        _cancel_kb(),
    )
    await cq.answer()


@router.message(MailCfg.users, F.text)
async def mail_users_add(m: Message, state: FSMContext):
    if m.text.strip().lower() == "готово":
        await state.clear()
        return await m.answer(
            f"✅ Список готов. Юзеров: {await db.count_users()} "
            f"(не отправлено: {await db.count_users(unsent=True)})"
        )
    added = duplicates = bad = 0
    for token in re.split(r"[\s,;]+", m.text.strip()):
        parsed = norm_user_token(token)
        if parsed is None:
            bad += 1
            continue
        username, tg_id = parsed
        if await db.add_user_manual(username, tg_id):
            added += 1
        else:
            duplicates += 1
    await m.answer(
        f"Добавлено: {added}, дубликатов: {duplicates}, битых: {bad}\n"
        f"Всего в базе: {await db.count_users()}\n"
        "Пишите ещё или «готово» для завершения."
    )


@router.callback_query(F.data == "mail_clear")
async def mail_clear_cb(cq: CallbackQuery):
    global _pending_clear
    now_ts = time.time()
    if _pending_clear > now_ts - 60:
        _pending_clear = 0.0
        await db.clear_users()
        await db.log_write("mail", "Список юзеров очищен", "WARNING")
        await cq.answer("Очищено")
        await _show(cq)
    else:
        _pending_clear = now_ts
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🗑 Подтвердить очистку", callback_data="mail_clear")],
                [InlineKeyboardButton(text="⬅️ Назад", callback_data="mail_menu")],
            ]
        )
        await _edit(cq, "⚠️ Удалить всех юзеров из базы? Нажмите ещё раз.", kb)
        await cq.answer()


@router.callback_query(F.data == "mail_batch")
async def mail_batch_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(MailCfg.batch)
    await _edit(
        cq,
        "Сколько человек отправить за раз (только цифры).\n"
        "0 — отправить всю базу.\n"
        "Отправленные удалятся из базы, в конце придёт обновлённая база файлом.\n"
        "Пример: 20",
        _cancel_kb(),
    )
    await cq.answer()


@router.message(MailCfg.batch, F.text)
async def mail_batch_set(m: Message, state: FSMContext):
    if m.text.strip().lower() == "все":
        value = 0
    else:
        value = to_int(m.text)
        if value is None or not (0 <= value <= 1000000):
            return await m.answer("Нужно целое число от 0 до 1000000 (0 = вся база). Пример: 20")
    await db.set_setting("mail_batch", str(value))
    await db.log_write("mail", f"Пакет рассылки → {'вся база' if value == 0 else value}")
    await state.clear()
    await m.answer("✅ За раз отправляем: всю базу." if value == 0 else f"✅ За раз отправляем: {value} чел.")


@router.callback_query(F.data == "mail_delays")
async def mail_delays_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(MailCfg.delays)
    await _edit(
        cq,
        "Задержка между сообщениями: min и max в секундах через пробел.\n"
        "Минимум 5 сек, при min > max max подтянется к min.\nПример: 30 60",
        _cancel_kb(),
    )
    await cq.answer()


@router.message(MailCfg.delays, F.text)
async def mail_delays_set(m: Message, state: FSMContext):
    delays = parse_delays(m.text)
    if delays is None:
        return await m.answer("Нужно два целых числа ≥ 5. Пример: 30 60")
    lo, hi = delays
    await db.set_setting("mail_delay_min", str(lo))
    await db.set_setting("mail_delay_max", str(hi))
    await db.log_write("mail", f"Задержка рассылки → {lo}–{hi} с")
    await state.clear()
    await m.answer(f"✅ Задержка рассылки: {lo}–{hi} сек")


@router.callback_query(F.data == "mail_acc")
async def mail_acc_cb(cq: CallbackQuery, state: FSMContext):
    await state.set_state(MailCfg.account)
    accs = await db.get_accounts()
    lines = "\n".join(
        f"#{a['id']} — {a['name']} ({'🟢' if a['is_online'] else '🔴'})" for a in accs
    ) or "нет аккаунтов"
    await _edit(cq, f"Каким аккаунтом рассылать? Введите ID:\n{lines}", _cancel_kb())
    await cq.answer()


@router.message(MailCfg.account, F.text)
async def mail_acc_set(m: Message, state: FSMContext):
    value = to_int(m.text)
    if value is None:
        return await m.answer("ID — только цифры.")
    acc = await db.get_account(value)
    if acc is None:
        return await m.answer("Аккаунт не найден. Введите ID из списка.")
    await db.set_setting("mail_account", str(value))
    await db.log_write("mail", f"Аккаунт рассылки → #{value} {acc['name']}")
    await state.clear()
    await m.answer(f"✅ Аккаунт рассылки: {html.escape(str(acc['name']))} (#{value})")

