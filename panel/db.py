"""پایگاه داده SQLite و توابع کمکی پنل فروش ربات ۳ناشن."""
import os
import sqlite3
from datetime import datetime

from flask import g
from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("PANEL_DB", os.path.join(BASE_DIR, "panel.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    price INTEGER NOT NULL DEFAULT 0,
    duration_days INTEGER NOT NULL DEFAULT 30,
    description TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    plan_id INTEGER,
    expires_at TEXT,
    game_username TEXT NOT NULL DEFAULT '',
    game_password TEXT NOT NULL DEFAULT '',
    telegram_chat_id TEXT NOT NULL DEFAULT '',
    is_admin INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    last_login TEXT
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    plan_id INTEGER NOT NULL,
    amount INTEGER NOT NULL DEFAULT 0,
    receipt TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    admin_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""

DEFAULT_SETTINGS = {
    "site_title": "پنل فروش ربات ۳ناشن",
    "card_number": "6037-9999-9999-9999",
    "card_holder": "نام صاحب کارت",
    "telegram_id": "@your_support",
    "support_note": "پس از واریز، کد پیگیری را در فرم پایین ثبت کنید. سفارش‌ها حداکثر تا ۱۲ ساعت بررسی و تایید می‌شوند.",
    "tg_bot_token": "",
    "tg_admin_chat_id": "",
}

DEFAULT_PLANS = [
    ("پلن یک‌ماهه", 200000, 30, "دسترسی کامل به ربات ۳ناشن به مدت ۳۰ روز"),
    ("پلن سه‌ماهه", 550000, 90, "دسترسی کامل به ربات ۳ناشن به مدت ۹۰ روز"),
    ("پلن شش‌ماهه", 990000, 180, "دسترسی کامل به ربات ۳ناشن به مدت ۱۸۰ روز"),
    ("پلن یک‌ساله", 1800000, 365, "دسترسی کامل به ربات ۳ناشن به مدت ۳۶۵ روز"),
]


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_db():
    """اتصال SQLite مخصوص درخواست جاری (Flask application context)."""
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        g.db = conn
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def _ensure_column(conn, table, column, ddl):
    """مهاجرت ساده: اگر ستون در جدول موجود نبود، اضافه می‌کند (دیتابیس‌های قدیمی)."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info({})".format(table))]
    if column not in cols:
        conn.execute("ALTER TABLE {} ADD COLUMN {}".format(table, ddl))


def init_db():
    """ساخت جداول و مقادیر اولیه (مدیر پیش‌فرض، پلن‌ها و تنظیمات)."""
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(SCHEMA)
        _ensure_column(conn, "users", "game_password", "game_password TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "telegram_chat_id", "telegram_chat_id TEXT NOT NULL DEFAULT ''")
        if conn.execute("SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1").fetchone() is None:
            conn.execute(
                "INSERT INTO users (username, password_hash, is_admin, status, created_at) "
                "VALUES (?, ?, 1, 'active', ?)",
                ("admin", generate_password_hash("admin123"), now_str()),
            )
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value))
        if conn.execute("SELECT 1 FROM plans LIMIT 1").fetchone() is None:
            for name, price, days, desc in DEFAULT_PLANS:
                conn.execute(
                    "INSERT INTO plans (name, price, duration_days, description, is_active, created_at) "
                    "VALUES (?, ?, ?, ?, 1, ?)",
                    (name, price, days, desc, now_str()),
                )
        conn.commit()
    finally:
        conn.close()


def get_setting(key, default=""):
    row = get_db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def all_settings():
    data = dict(DEFAULT_SETTINGS)
    for row in get_db().execute("SELECT key, value FROM settings").fetchall():
        data[row["key"]] = row["value"]
    return data


# ---------------------------------------------------------------- تبدیل تاریخ


def to_jalali(dt):
    """تبدیل میلادی به جلالی (الگوریتم استاندارد jdf.scr.ir)."""
    gy, gm, gd = dt.year, dt.month, dt.day
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621
    gy2 = gy + 1 if gm > 2 else gy
    days = 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 - 80 + gd + g_d_m[gm - 1]
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd


def parse_dt(value):
    """تبدیل رشته/datetime به datetime؛ خروجی None برای مقدار نامعتبر."""
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    s = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def fa_date(value):
    dt = parse_dt(value)
    if dt is None:
        return "—"
    jy, jm, jd = to_jalali(dt)
    return "{}/{:02d}/{:02d}".format(jy, jm, jd)


def fa_datetime(value):
    dt = parse_dt(value)
    if dt is None:
        return "—"
    return "{} - {}".format(fa_date(dt), dt.strftime("%H:%M"))


def fa_price(value):
    try:
        return "{:,}".format(int(value))
    except (TypeError, ValueError):
        return str(value)


def days_left(expires_at):
    dt = parse_dt(expires_at)
    if dt is None:
        return None
    return max((dt - datetime.now()).days, 0)
