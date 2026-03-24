import sqlite3
from datetime import datetime, date
from config import DB_PATH


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS groups (
            group_id INTEGER PRIMARY KEY,
            title TEXT,
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS polls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            poll_message_id INTEGER,
            date DATE NOT NULL,
            supplier TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (group_id) REFERENCES groups(group_id)
        );

        CREATE TABLE IF NOT EXISTS poll_options (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            poll_id INTEGER NOT NULL,
            option_index INTEGER NOT NULL,
            food_name TEXT NOT NULL,
            food_description TEXT,
            food_price INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (poll_id) REFERENCES polls(id)
        );

        CREATE TABLE IF NOT EXISTS group_config (
            group_id INTEGER PRIMARY KEY,
            fixed_price INTEGER,
            rate REAL DEFAULT 1.0,
            lang TEXT DEFAULT 'ru',
            FOREIGN KEY (group_id) REFERENCES groups(group_id)
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            poll_id INTEGER NOT NULL,
            option_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            group_id INTEGER NOT NULL,
            date DATE NOT NULL,
            food_name TEXT NOT NULL,
            food_price INTEGER NOT NULL DEFAULT 0,
            supplier TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (poll_id) REFERENCES polls(id),
            FOREIGN KEY (option_id) REFERENCES poll_options(id),
            FOREIGN KEY (user_id) REFERENCES users(user_id),
            FOREIGN KEY (group_id) REFERENCES groups(group_id)
        );
    """)
    conn.commit()

    # Migrate: add supplier columns if missing
    cursor = conn.execute("PRAGMA table_info(polls)")
    poll_cols = [row["name"] for row in cursor.fetchall()]
    if "supplier" not in poll_cols:
        conn.execute("ALTER TABLE polls ADD COLUMN supplier TEXT")
        conn.commit()

    cursor = conn.execute("PRAGMA table_info(orders)")
    order_cols = [row["name"] for row in cursor.fetchall()]
    if "supplier" not in order_cols:
        conn.execute("ALTER TABLE orders ADD COLUMN supplier TEXT")
        conn.commit()

    cursor = conn.execute("PRAGMA table_info(group_config)")
    config_cols = [row["name"] for row in cursor.fetchall()]
    if config_cols and "lang" not in config_cols:
        conn.execute("ALTER TABLE group_config ADD COLUMN lang TEXT DEFAULT 'ru'")
        conn.commit()

    conn.close()


def upsert_user(user_id: int, username: str | None, full_name: str):
    conn = get_connection()
    conn.execute(
        """INSERT INTO users (user_id, username, full_name)
           VALUES (?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name""",
        (user_id, username, full_name),
    )
    conn.commit()
    conn.close()


def upsert_group(group_id: int, title: str):
    conn = get_connection()
    conn.execute(
        """INSERT INTO groups (group_id, title)
           VALUES (?, ?)
           ON CONFLICT(group_id) DO UPDATE SET title=excluded.title""",
        (group_id, title),
    )
    conn.commit()
    conn.close()


def create_poll(group_id: int, poll_date: date, supplier: str | None = None) -> int:
    conn = get_connection()
    cur = conn.execute(
        "INSERT INTO polls (group_id, date, supplier) VALUES (?, ?, ?)",
        (group_id, poll_date.isoformat(), supplier),
    )
    poll_id = cur.lastrowid
    conn.commit()
    conn.close()
    return poll_id


def update_poll_message_id(poll_id: int, message_id: int):
    conn = get_connection()
    conn.execute(
        "UPDATE polls SET poll_message_id = ? WHERE id = ?",
        (message_id, poll_id),
    )
    conn.commit()
    conn.close()


def add_poll_option(poll_id: int, option_index: int, food_name: str, food_description: str, food_price: int) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO poll_options (poll_id, option_index, food_name, food_description, food_price)
           VALUES (?, ?, ?, ?, ?)""",
        (poll_id, option_index, food_name, food_description, food_price),
    )
    option_id = cur.lastrowid
    conn.commit()
    conn.close()
    return option_id


def get_poll_by_message_id(message_id: int) -> dict | None:
    conn = get_connection()
    row = conn.execute("SELECT * FROM polls WHERE poll_message_id = ?", (message_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_poll_options(poll_id: int) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM poll_options WHERE poll_id = ? ORDER BY option_index",
        (poll_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_order(poll_id: int, option_id: int, user_id: int, group_id: int, order_date: date, food_name: str, food_price: int, supplier: str | None = None):
    conn = get_connection()
    conn.execute(
        """INSERT INTO orders (poll_id, option_id, user_id, group_id, date, food_name, food_price, supplier)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (poll_id, option_id, user_id, group_id, order_date, food_name, food_price, supplier),
    )
    conn.commit()
    conn.close()


def remove_order(poll_id: int, option_id: int, user_id: int):
    conn = get_connection()
    conn.execute(
        "DELETE FROM orders WHERE poll_id = ? AND option_id = ? AND user_id = ?",
        (poll_id, option_id, user_id),
    )
    conn.commit()
    conn.close()


def set_group_config(group_id: int, fixed_price: int | None = None, rate: float | None = None, lang: str | None = None):
    conn = get_connection()
    existing = conn.execute("SELECT * FROM group_config WHERE group_id = ?", (group_id,)).fetchone()
    if existing:
        if fixed_price is not None:
            conn.execute("UPDATE group_config SET fixed_price = ? WHERE group_id = ?", (fixed_price, group_id))
        if rate is not None:
            conn.execute("UPDATE group_config SET rate = ? WHERE group_id = ?", (rate, group_id))
        if lang is not None:
            conn.execute("UPDATE group_config SET lang = ? WHERE group_id = ?", (lang, group_id))
    else:
        conn.execute(
            "INSERT INTO group_config (group_id, fixed_price, rate, lang) VALUES (?, ?, ?, ?)",
            (group_id, fixed_price, rate if rate is not None else 1.0, lang or "ru"),
        )
    conn.commit()
    conn.close()


def delete_group_config_field(group_id: int, field: str):
    conn = get_connection()
    if field == "fixed_price":
        conn.execute("UPDATE group_config SET fixed_price = NULL WHERE group_id = ?", (group_id,))
    elif field == "rate":
        conn.execute("UPDATE group_config SET rate = 1.0 WHERE group_id = ?", (group_id,))
    conn.commit()
    conn.close()


def get_group_config(group_id: int) -> dict:
    conn = get_connection()
    row = conn.execute("SELECT * FROM group_config WHERE group_id = ?", (group_id,)).fetchone()
    conn.close()
    if row:
        return dict(row)
    return {"group_id": group_id, "fixed_price": None, "rate": 1.0, "lang": "ru"}


def get_group_monthly_report(group_id: int, month: int, year: int) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        """SELECT u.full_name, u.username, o.supplier,
                  COUNT(*) as order_count,
                  SUM(o.food_price) as total_price
           FROM orders o
           JOIN users u ON o.user_id = u.user_id
           WHERE o.group_id = ?
             AND CAST(strftime('%m', o.date) AS INTEGER) = ?
             AND CAST(strftime('%Y', o.date) AS INTEGER) = ?
           GROUP BY o.user_id, o.supplier
           ORDER BY u.full_name, o.supplier""",
        (group_id, month, year),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_user_report(user_id: int, month: int, year: int, group_id: int | None = None) -> list[dict]:
    conn = get_connection()
    if group_id:
        rows = conn.execute(
            """SELECT o.date, o.food_name, o.food_price, o.supplier, g.title as group_title
               FROM orders o
               JOIN groups g ON o.group_id = g.group_id
               WHERE o.user_id = ?
                 AND o.group_id = ?
                 AND CAST(strftime('%m', o.date) AS INTEGER) = ?
                 AND CAST(strftime('%Y', o.date) AS INTEGER) = ?
               ORDER BY o.supplier, o.date""",
            (user_id, group_id, month, year),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT o.date, o.food_name, o.food_price, o.supplier, g.title as group_title
               FROM orders o
               JOIN groups g ON o.group_id = g.group_id
               WHERE o.user_id = ?
                 AND CAST(strftime('%m', o.date) AS INTEGER) = ?
                 AND CAST(strftime('%Y', o.date) AS INTEGER) = ?
               ORDER BY o.supplier, o.date""",
            (user_id, month, year),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
