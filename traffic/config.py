import os
from pathlib import Path

from dotenv import load_dotenv

# .env ищем в первую очередь рядом с config.py, а не в текущей рабочей папке —
# так бот находит настройки, даже если его запустили из другого каталога.
_BASE_DIR = Path(__file__).resolve().parent
_ENV_PATH = _BASE_DIR / ".env"

load_dotenv(_ENV_PATH)
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = [
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()
]
DB_PATH = os.getenv("DB_PATH", "bot.db").strip() or "bot.db"
SESSIONS_DIR = os.getenv("SESSIONS_DIR", "sessions").strip() or "sessions"
DEFAULT_API_ID = int(os.getenv("API_ID") or 0)
DEFAULT_API_HASH = os.getenv("API_HASH", "").strip()
PARSE_INTERVAL = max(5, int(os.getenv("PARSE_INTERVAL") or 30))
CHECK_ONLINE_INTERVAL = max(60, int(os.getenv("CHECK_ONLINE_INTERVAL") or 300))


_KNOWN_KEYS = (
    "BOT_TOKEN",
    "ADMIN_IDS",
    "DB_PATH",
    "SESSIONS_DIR",
    "API_ID",
    "API_HASH",
    "PARSE_INTERVAL",
    "CHECK_ONLINE_INTERVAL",
)


def _env_diagnostics() -> str:
    lines: list[str] = []
    if not _ENV_PATH.exists():
        lines.append(f"Файл .env не найден (искали здесь: {_ENV_PATH}).")
        txt = _BASE_DIR / ".env.txt"
        if txt.exists():
            lines.append(
                f"Зато найден файл '{txt.name}' - скорее всего, Блокнот дописал '.txt'. "
                f"Включите показ расширений и переименуйте его просто в '.env'."
            )
        return "\n".join(lines)

    raw = _ENV_PATH.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or (
        len(raw) >= 2 and raw[1] == 0 and raw[0] != 0
    ):
        lines.append(
            "Файл .env сохранён в кодировке UTF-16 - так его не прочитать. "
            "Откройте его в Блокноте и пересохраните: Файл -> Сохранить как -> "
            "внизу выберите кодировку UTF-8."
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", "replace")

    keys = []
    for ln in text.splitlines():
        ln = ln.strip()
        if "=" in ln and not ln.startswith("#"):
            # убираем непечатаемые символы (например, от UTF-16), чтобы
            # сообщение можно было вывести в любой консоли Windows
            k = "".join(
                ch for ch in ln.split("=", 1)[0].strip() if ch.isprintable() and ch != "\ufffd"
            )
            if k:
                keys.append(k)
    if keys:
        lines.append(f"Ключи в .env: {', '.join(keys)}.")
    else:
        lines.append("Файл .env найден, но в нём нет ни одной строки вида КЛЮЧ=значение (файл пуст?).")

    token = os.getenv("BOT_TOKEN", "")
    if token.lower().startswith(("123456789:aaf", "your")) or "here" in token.lower():
        lines.append("BOT_TOKEN выглядит как заглушка из .env.example — вставьте реальный токен от @BotFather.")

    loaded = [k for k in _KNOWN_KEYS if k in os.environ]
    lines.append(f"Ключей реально загружено в программу: {len(loaded)} из {len(_KNOWN_KEYS)}.")
    return "\n".join(lines)


def validate() -> None:
    problems = []
    if not BOT_TOKEN:
        problems.append("BOT_TOKEN не задан")
    if not ADMIN_IDS:
        problems.append("ADMIN_IDS не задан (id через запятую)")
    if problems:
        raise SystemExit(
            "Заполните .env (по образцу .env.example): "
            + "; ".join(problems)
            + "\n\nДиагностика:\n"
            + _env_diagnostics()
        )
