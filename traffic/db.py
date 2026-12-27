import aiosqlite
from datetime import datetime

import config

_conn: aiosqlite.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    session_file TEXT NOT NULL UNIQUE,
    api_id INTEGER NOT NULL,
    api_hash TEXT NOT NULL,
    is_online INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    sent INTEGER NOT NULL DEFAULT 0,
    added_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_tg_id ON users(tg_id) WHERE tg_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username) WHERE username != '';
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "mail_delay_min": "30",
    "mail_delay_max": "60",
}


async def init() -> None:
    global _conn
    _conn = await aiosqlite.connect(config.DB_PATH)
    _conn.row_factory = aiosqlite.Row
    await _conn.execute("PRAGMA journal_mode=WAL")
    await _conn.execute("PRAGMA foreign_keys=ON")
    await _conn.executescript(SCHEMA)
    for key, value in DEFAULT_SETTINGS.items():
        await _conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, value)
        )
    await _conn.commit()


async def close() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _c() -> aiosqlite.Connection:
    if _conn is None:
        raise RuntimeError("db.init() не вызван")
    return _conn


async def _fetchall(sql: str, params: tuple = ()) -> list[aiosqlite.Row]:
    cur = await _c().execute(sql, params)
    rows = await cur.fetchall()
    await cur.close()
    return rows


async def _fetchone(sql: str, params: tuple = ()) -> aiosqlite.Row | None:
    cur = await _c().execute(sql, params)
    row = await cur.fetchone()
    await cur.close()
    return row


async def _exec(sql: str, params: tuple = ()) -> int:
    cur = await _c().execute(sql, params)
    await _c().commit()
    return cur.lastrowid


# ---------------- log ----------------


async def log_write(category: str, message: str, level: str = "INFO") -> None:
    await _exec(
        "INSERT INTO log(ts, level, category, message) VALUES(?, ?, ?, ?)",
        (now(), level, category, str(message)[:3900]),
    )


async def get_logs(limit: int = 30) -> list[aiosqlite.Row]:
    return await _fetchall("SELECT * FROM log ORDER BY id DESC LIMIT ?", (limit,))



# ---------------- accounts ----------------


async def add_account(
    name: str, phone: str, session_file: str, api_id: int, api_hash: str
) -> int:
    return await _exec(
        "INSERT INTO accounts(name, phone, session_file, api_id, api_hash, is_online, created_at)"
        " VALUES(?, ?, ?, ?, ?, 0, ?)",
        (name, phone, session_file, api_id, api_hash, now()),
    )


async def get_accounts() -> list[aiosqlite.Row]:
    return await _fetchall("SELECT * FROM accounts ORDER BY id")


async def get_account(account_id: int) -> aiosqlite.Row | None:
    return await _fetchone("SELECT * FROM accounts WHERE id = ?", (account_id,))


async def set_account_online(account_id: int, online: bool) -> None:
    await _exec(
        "UPDATE accounts SET is_online = ? WHERE id = ?",
        (1 if online else 0, account_id),
    )


async def delete_account(account_id: int) -> None:
    await _exec("DELETE FROM accounts WHERE id = ?", (account_id,))


async def count_accounts() -> int:
    row = await _fetchone("SELECT COUNT(*) AS n FROM accounts")
    return int(row["n"]) if row else 0


async def count_online_accounts() -> int:
    row = await _fetchone("SELECT COUNT(*) AS n FROM accounts WHERE is_online = 1")
    return int(row["n"]) if row else 0


# ---------------- users ----------------


async def clear_users() -> None:
    await _exec("DELETE FROM users")


async def add_user(tg_id: int, username: str, source: str) -> bool:
    cur = await _c().execute(
        "INSERT OR IGNORE INTO users(tg_id, username, source, added_at) VALUES(?, ?, ?, ?)",
        (tg_id, username, source, now()),
    )
    await _c().commit()
    return cur.rowcount > 0


async def add_user_manual(username: str, tg_id: int | None) -> bool:
    cur = await _c().execute(
        "INSERT OR IGNORE INTO users(tg_id, username, source, added_at) VALUES(?, ?, 'manual', ?)",
        (tg_id, username, now()),
    )
    await _c().commit()
    return cur.rowcount > 0


async def count_users(unsent: bool = False) -> int:
    sql = "SELECT COUNT(*) AS n FROM users" + (" WHERE sent = 0" if unsent else "")
    row = await _fetchone(sql)
    return int(row["n"]) if row else 0


async def get_unsent_users(limit: int = 0) -> list[aiosqlite.Row]:
    sql = "SELECT * FROM users WHERE sent = 0 ORDER BY id"
    params: tuple = ()
    if limit > 0:
        sql += " LIMIT ?"
        params = (limit,)
    return await _fetchall(sql, params)


async def delete_user(user_id: int) -> None:
    await _exec("DELETE FROM users WHERE id = ?", (user_id,))


async def get_all_usernames() -> list[str]:
    rows = await _fetchall("SELECT username FROM users WHERE username != '' ORDER BY id")
    return [r["username"] for r in rows]


async def mark_user_sent(user_id: int) -> None:
    await _exec("UPDATE users SET sent = 1 WHERE id = ?", (user_id,))


# ---------------- settings ----------------


async def get_setting(key: str, default: str = "") -> str:
    row = await _fetchone("SELECT value FROM settings WHERE key = ?", (key,))
    return row["value"] if row else default


async def get_setting_int(key: str, default: int) -> int:
    raw = await get_setting(key, str(default))
    return int(raw) if raw.isdigit() else default


async def set_setting(key: str, value: str) -> None:
    await _exec(
        "INSERT INTO settings(key, value) VALUES(?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
