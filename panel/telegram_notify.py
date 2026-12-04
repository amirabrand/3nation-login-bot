"""نوتیفیکیشن تلگرام برای سفارش‌ها — ارسال پیام با Telegram Bot API (بدون وابستگی جدید).

تنظیمات (پنل مدیریت ← تنظیمات فروشگاه ← بخش «نوتیفیکیشن تلگرام سفارش‌ها»):
    tg_bot_token      توکن ربات — ساخت با @BotFather
    tg_admin_chat_id  شناسه عددی چت مدیر؛ سفارش‌های جدید بلافاصله به این چت ارسال می‌شود

اختیاری برای کاربران:
    کاربر در «تنظیمات حساب» شناسه عددی تلگرام خود (users.telegram_chat_id) را ثبت می‌کند
    و نتیجه بررسی سفارش (تایید یا رد شدن) بلافاصله به تلگرام او پیام داده می‌شود.

نکته: توکن ربات هرگز در پیام‌های خطا یا لاگ‌ها نمایش داده نمی‌شود.
"""
import json
import urllib.error
import urllib.request
from html import escape

import db as database

API_URL = "https://api.telegram.org/bot{}/{}"
TIMEOUT = 10


def _clean(value):
    return (str(value or "")).strip()


def _e(value, default="—"):
    text = _clean(value)
    return escape(text) if text else default


def _price(amount):
    return "{} تومان".format(database.fa_price(amount))


def send_message(chat_id, text):
    """ارسال پیام HTML به یک chat_id. خروجی: (ok, پیام وضعیت). هرگز استثنا نمی‌دهد."""
    token = _clean(database.get_setting("tg_bot_token", ""))
    chat_id = _clean(chat_id)
    if not token:
        return False, "توکن ربات تلگرام در تنظیمات فروشگاه ذخیره نشده است."
    if not chat_id:
        return False, "شناسه چت تنظیم نشده است."
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(
        API_URL.format(token, "sendMessage"),
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        desc = ""
        try:
            body = json.loads(exc.read().decode("utf-8"))
            desc = body.get("description", "")
        except Exception:
            pass
        return False, "تلگرام پیام را نپذیرفت{} (کد {})".format(
            ": " + desc if desc else "", exc.code)
    except Exception as exc:
        return False, "خطای اتصال به تلگرام ({}).".format(exc.__class__.__name__)
    if data.get("ok"):
        return True, "پیام با موفقیت به تلگرام ارسال شد."
    return False, "خطای تلگرام: {}".format(data.get("description", "نامشخص"))


def last_chat_id():
    """آخرین chat_id که با ربات گفتگو کرده است — برای پیدا کردن سریع شناسه مدیر.

    کاربر/مدیر باید اول در تلگرام به ربات یک پیام بدهد (مثلاً /start).
    خروجی: (ok, chat_id یا پیام خطا)
    """
    token = _clean(database.get_setting("tg_bot_token", ""))
    if not token:
        return False, "اول توکن ربات را در تنظیمات ذخیره کنید."
    url = API_URL.format(token, "getUpdates?timeout=0&limit=100")
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        desc = ""
        try:
            body = json.loads(exc.read().decode("utf-8"))
            desc = body.get("description", "")
        except Exception:
            pass
        return False, "دریافت Updates ناموفق بود{} (کد {})".format(
            ": " + desc if desc else "", exc.code)
    except Exception:
        return False, "خطای اتصال به تلگرام."
    updates = data.get("result") or []
    chat = None
    for upd in reversed(updates):
        msg = (upd.get("message") or upd.get("edited_message")
               or upd.get("channel_post") or {})
        if msg.get("chat", {}).get("id") is not None:
            chat = msg["chat"]
            break
    if not chat:
        return False, ("هیچ پیامی به این ربات ارسال نشده؛ اول در تلگرام به ربات خودتان "
                       "پیام بدهید (مثلاً /start) و دوباره امتحان کنید.")
    username = chat.get("username")
    info = str(chat["id"])
    if username:
        info += " (@{})".format(username)
    return True, info


def notify_new_order(order, base_url=""):
    """سفارش جدید ثبت شد — اطلاع‌رسانی فوری به چت مدیر."""
    chat_id = _clean(database.get_setting("tg_admin_chat_id", ""))
    if not chat_id:
        return False, "شناسه چت مدیر تنظیم نشده است؛ پیام تلگرام ارسال نشد."
    lines = [
        "<b>سفارش جدید ثبت شد</b>",
        "— — —",
        "شناسه سفارش: <b>#{} </b>".format(order["id"]),
        "کاربر: <b>{}</b>".format(_e(order["username"])),
        "پلن: {}".format(_e(order["plan_name"])),
        "مبلغ: {}".format(_price(order["amount"])),
        "کد پیگیری واریز: <code>{}</code>".format(_e(order["receipt"])),
        "زمان: {}".format(database.fa_datetime(order["created_at"])),
    ]
    if _clean(base_url):
        lines.append("بررسی سفارش: {}".format(base_url.rstrip("/") + "/admin/orders"))
    return send_message(chat_id, "\n".join(lines))


def notify_order_approved(order, new_expires, base_url=""):
    """نتیجه سفارش (تایید) به کاربر — اگر شناسه تلگرامش را ثبت کرده باشد."""
    chat_id = _clean(order["telegram_chat_id"])
    if not chat_id:
        return False, "کاربر شناسه تلگرام ثبت نکرده است؛ پیام ارسال نشد."
    dl = database.days_left(new_expires)
    lines = [
        "<b>سفارش شما تایید شد و اشتراک فعال/تمدید شد</b>",
        "— — —",
        "شناسه سفارش: #{}".format(order["id"]),
        "پلن: {}".format(_e(order["plan_name"])),
        "مبلغ: {}".format(_price(order["amount"])),
        "اعتبار اشتراک تا: {}".format(database.fa_date(new_expires)),
        "روزهای باقی‌مانده: {}".format(dl if dl is not None else "—"),
    ]
    if _clean(base_url):
        lines.append("ورود به پنل و اجرای ربات: {}".format(base_url.rstrip("/") + "/panel"))
    return send_message(chat_id, "\n".join(lines))


def notify_order_rejected(order, note, base_url=""):
    """نتیجه سفارش (رد شدن) به کاربر — اگر شناسه تلگرامش را ثبت کرده باشد."""
    chat_id = _clean(order["telegram_chat_id"])
    if not chat_id:
        return False, "کاربر شناسه تلگرام ثبت نکرده است؛ پیام ارسال نشد."
    support = _clean(database.get_setting("telegram_id", ""))
    lines = [
        "<b>سفارش شما رد شد</b>",
        "— — —",
        "شناسه سفارش: #{}".format(order["id"]),
        "پلن: {}".format(_e(order["plan_name"])),
        "مبلغ: {}".format(_price(order["amount"])),
        "دلیل: {}".format(_e(note, "دلیلی ثبت نشده است")),
    ]
    if support:
        lines.append("برای پیگیری با پشتیبانی در تماس باشید: {}".format(_e(support)))
    return send_message(chat_id, "\n".join(lines))
