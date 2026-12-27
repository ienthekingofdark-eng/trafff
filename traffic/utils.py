import html
import logging
import os
import random
import re
import subprocess
import sys
from pathlib import Path

from aiogram import Bot
from aiogram.filters import Filter
from aiogram.types import CallbackQuery, Message
from telethon.extensions import html as tg_html
from telethon.tl.types import MessageEntitySpoiler

import config

DIGITS_RE = re.compile(r"^\d{1,9}$")
SPIN_RE = re.compile(r"\{([^{}]*)\}")
MIN_PAUSE = 5
BASE_DIR = Path(__file__).resolve().parent


def spawn_background_instance() -> tuple[bool, str]:
    """Запуск нового экземпляра main.py как фонового процесса Windows (без окна консоли).

    Новый процесс ждёт BG_STARTUP_DELAY секунд перед инициализацией, чтобы старый
    экземпляр успел освободить сессии Telethon и базу. Возвращает (успех, описание/ошибка).
    """
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    interpreter = pythonw if pythonw.exists() else exe
    out = err = None
    try:
        out = open(BASE_DIR / "run_out.log", "ab")
        err = open(BASE_DIR / "run_err.log", "ab")
        env = os.environ.copy()
        env["BG_STARTUP_DELAY"] = "6"
        env["PYTHONUNBUFFERED"] = "1"
        creationflags = 0
        if os.name == "nt":
            creationflags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen(
            [str(interpreter), str(BASE_DIR / "main.py")],
            cwd=str(BASE_DIR),
            stdout=out,
            stderr=err,
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=creationflags,
            close_fds=True,
        )
        return True, f"PID {proc.pid}"
    except Exception as e:
        return False, repr(e)
    finally:
        if out:
            out.close()
        if err:
            err.close()


def spin(text: str) -> str:
    """Спинтакс {a|b|c}, вложенность поддерживается (разворачивается изнутри)."""
    if "{" not in text or "|" not in text:
        return text
    prev = None
    while prev != text:
        prev = text
        text = SPIN_RE.sub(lambda m: random.choice(m.group(1).split("|")), text)
    return text



def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        handlers=[
            logging.FileHandler("bot.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


def to_int(text: str) -> int | None:
    """Строго цифры, иначе None."""
    text = (text or "").strip()
    return int(text) if DIGITS_RE.match(text) else None


def parse_hours(text: str) -> set[int] | None:
    """'8-22', '9,13,20', '0,8-12' -> множество часов 0..23, иначе None."""
    text = (text or "").replace(" ", "")
    if not text:
        return None
    result: set[int] = set()
    for part in text.split(","):
        if "-" in part:
            a, _, b = part.partition("-")
            if not (a.isdigit() and b.isdigit()):
                return None
            lo, hi = int(a), int(b)
            if lo > hi:
                lo, hi = hi, lo
            if lo < 0 or hi > 23:
                return None
            result.update(range(lo, hi + 1))
        else:
            if not part.isdigit():
                return None
            hour = int(part)
            if hour > 23:
                return None
            result.add(hour)
    return result or None


def parse_delays(text: str) -> tuple[int, int] | None:
    """'10 30' | '10,30' | '10-30' -> (min, max); минимум 5 сек; при min > max подтягиваем max до min."""
    text = (text or "").strip()
    if not text:
        return None
    parts = [p for p in re.split(r"[\s,;-]+", text) if p]
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    lo = max(MIN_PAUSE, int(parts[0]))
    hi = max(MIN_PAUSE, int(parts[1]))
    if lo > hi:
        hi = lo
    return lo, hi


def cb(*parts: object) -> str:
    """Экранированный callback_data: только префикс и числа/короткие ключи, максимум 64 байта."""
    return ":".join(str(p) for p in parts)[:64]


def cb_arg(data: str, prefix: str) -> str:
    return data[len(prefix):].split(":")[0] if data.startswith(prefix) else ""


USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")


def norm_chat(text: str) -> str | None:
    text = (text or "").strip()
    if not text or " " in text:
        return None
    if text.startswith("@") and re.fullmatch(r"@[\w]{3,64}", text):
        return text
    if text.lstrip("-").isdigit():
        return text
    low = text.lower()
    for pref in ("https://t.me/", "http://t.me/", "t.me/"):
        if low.startswith(pref):
            name = text[len(pref):].split("/")[0]
            return "@" + name if re.fullmatch(r"[\w]{3,64}", name or "") else None
    if re.fullmatch(r"[A-Za-z][\w]{2,63}", text):
        return "@" + text
    return None


def norm_user_token(raw: str) -> tuple[str, int | None] | None:
    """'@user' | 'user' | 't.me/user' -> (username, None); '12345' -> ('', 12345)."""
    t = (raw or "").strip().lstrip("@")
    for pref in ("https://t.me/", "http://t.me/", "t.me/"):
        if t.lower().startswith(pref):
            t = t[len(pref):].split("/")[0]
            break
    if t.isdigit() and len(t) <= 15:
        return "", int(t)
    if USERNAME_RE.fullmatch(t):
        return t.lower(), None
    return None


_TAGS = {
    "bold": "b",
    "italic": "i",
    "underline": "u",
    "strikethrough": "s",
    "code": "code",
    "spoiler": "spoiler",
}


def entities_to_html(text: str, entities: list) -> str:
    """Конвертация форматирования Telegram (entities) в HTML, с вложенностью."""
    if not entities:
        return text

    def py_offset(u16: int) -> int:
        count = 0
        for idx, ch in enumerate(text):
            if count >= u16:
                return idx
            count += 2 if ord(ch) > 0xFFFF else 1
        return len(text)

    items = []
    for e in entities:
        s = py_offset(e.offset)
        t = py_offset(e.offset + e.length)
        if t <= s:
            continue
        e._s_html = s
        e._e_html = t
        items.append(e)
    items.sort(key=lambda x: (x._s_html, -x._e_html))

    def wrap(e, inner: str) -> str:
        typ = e.type
        if typ == "text_link":
            url = html.escape(getattr(e, "url", "") or "", quote=True)
            return f'<a href="{url}">{inner}</a>'
        if typ == "custom_emoji":
            emoji_id = getattr(e, "custom_emoji_id", "") or ""
            return f'<tg-emoji emoji-id="{emoji_id}">{inner}</tg-emoji>'
        tag = _TAGS.get(typ)
        return inner if tag is None else f"<{tag}>{inner}</{tag}>"

    def render(start: int, end: int, pool: list) -> str:
        out: list[str] = []
        pos = start
        i = 0
        while i < len(pool):
            e = pool[i]
            s, t = e._s_html, e._e_html
            i += 1
            if s < pos or s >= end:
                continue
            out.append(html.escape(text[pos:s]))
            children = []
            j = i
            while j < len(pool):
                cj = pool[j]
                if cj._s_html >= t:
                    break
                if cj._e_html <= t:
                    children.append(cj)
                j += 1
            out.append(wrap(e, render(s, t, children)))
            pos = t
            i = j
        out.append(html.escape(text[pos:end]))
        return "".join(out)

    return render(0, len(text), items)


S_START = "\ue000"
S_END = "\ue001"
SPOILER_RE = re.compile(r"<(tg-spoiler|spoiler)>(.*?)</\1>", re.S | re.I)


def parse_mail_html(text: str) -> tuple[str, list]:
    """HTML (b/i/u/s/code/a/pre) + <spoiler>/<tg-spoiler> + <tg-emoji emoji-id> -> (text, entities)."""
    text = text.replace(S_START, "").replace(S_END, "")
    if "<" in text and "spoiler" in text.lower():
        text = SPOILER_RE.sub(lambda m: S_START + m.group(2) + S_END, text)
    parsed_text, entities = tg_html.parse(text)
    clean: list[str] = []
    spans: list[list[int]] = []
    u16 = [0]  # u16[k] — длина clean[:k] в UTF-16-юнитах (эмодзи = 2)
    for ch in parsed_text:
        if ch == S_START:
            spans.append([u16[-1], -1])
        elif ch == S_END:
            if spans and spans[-1][1] == -1:
                spans[-1][1] = u16[-1] - spans[-1][0]
        else:
            clean.append(ch)
            u16.append(u16[-1] + (2 if ord(ch) > 0xFFFF else 1))
    clean_text = "".join(clean)
    result = []
    for e in entities:
        removed_before = parsed_text[:e.offset].count(S_START)
        removed_before += parsed_text[:e.offset].count(S_END)
        e.offset -= removed_before
        result.append(e)
    for off, length in spans:
        if length > 0:
            result.append(MessageEntitySpoiler(offset=off, length=length))
    result.sort(key=lambda e: (e.offset, -e.length))
    return clean_text, result




async def notify_admins(bot: Bot, text: str) -> None:
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text)
        except Exception as e:
            logging.warning(f"Уведомление админу {admin_id} не доставлено: {e}")


class IsAdmin(Filter):
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        return bool(user and user.id in config.ADMIN_IDS)
