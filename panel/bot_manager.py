"""مدیریت اجرای ربات برای کاربران پنل.

هر کاربر فقط یک اجرای هم‌زمان دارد؛ هر اجرا یک فرآیند مستقل python bot.py با
کرومیوم اختصاصی است. لاگ‌ها و اسکرین‌شات‌ها به‌تفکیک کاربر ذخیره می‌شوند:
    panel/shots/<user_id>/*.png

قبل از هر اجرا یک توکن یک‌بارمصرف به فرآیند ربات داده می‌شود تا خود ربات هم
قبل از شروع، اعتبار اشتراک را از اندپوینت /api/license پنل چک کند (لایه دوم).

متغیرهای محیطی قابل تنظیم:
    PANEL_MAX_BOTS    حداکثر تعداد اجرای موازی کل سرور (پیش‌فرض ۲)
"""
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent          # panel/
PROJECT_ROOT = BASE_DIR.parent                      # ریشه پروژه
BOT_PATH = PROJECT_ROOT / "bot.py"
SHOTS_BASE = BASE_DIR / "shots"
LOG_LIMIT = 400

try:
    MAX_RUNNING = max(1, int(os.environ.get("PANEL_MAX_BOTS", "2")))
except ValueError:
    MAX_RUNNING = 2

_lock = threading.Lock()
# uid -> {"proc", "running", "token", "logs", "started_at", "finished_at", "exit_code"}
_tasks = {}


def shots_dir(uid):
    """دایرکتوری اسکرین‌شات مخصوص یک کاربر (خودکار ساخته می‌شود)."""
    d = SHOTS_BASE / str(uid)
    d.mkdir(parents=True, exist_ok=True)
    return d


def running_count():
    """تعداد کل ربات‌های در حال اجرا روی سرور."""
    with _lock:
        return sum(1 for t in _tasks.values() if t["running"])


def running_uids():
    """شناسه کاربرانی که ربات‌شان الان در حال اجراست."""
    with _lock:
        return [uid for uid, t in _tasks.items() if t["running"]]


def _reader(uid, proc):
    """نخ پس‌زمینه: خروجی فرآیند ربات را به بافر لاگ می‌ریزد."""
    for line in proc.stdout:
        line = line.rstrip()
        if not line:
            continue
        with _lock:
            t = _tasks.get(uid)
            if t:
                t["logs"].append(line)
                if len(t["logs"]) > LOG_LIMIT:
                    t["logs"] = deque(list(t["logs"])[-LOG_LIMIT:], maxlen=LOG_LIMIT)
    code = proc.wait()
    with _lock:
        t = _tasks.get(uid)
        if t:
            t["running"] = False
            t["exit_code"] = code
            t["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            t["logs"].append("== اجرای ربات پایان یافت، کد خروج {} ==".format(code))


def start(uid, game_username, game_password):
    """اجرای یک نمونه ربات برای کاربر. خروجی: (ok, message)."""
    with _lock:
        t = _tasks.get(uid)
        if t and t["running"]:
            return False, "ربات برای حساب شما در حال اجراست؛ ابتدا آن را متوقف کنید."
        # داخل قفل هستیم؛ running_count() را مستقیم صدا نمی‌زنیم (قفل غیربازگشتی است)
        n_running = sum(1 for task in _tasks.values() if task["running"])
        if n_running >= MAX_RUNNING:
            return False, ("ظرفیت اجرای هم‌زمان ربات سرور پر است (حداکثر {}). "
                           "چند دقیقه بعد دوباره تلاش کنید.".format(MAX_RUNNING))
        if not BOT_PATH.exists():
            return False, "فایل ربات (bot.py) در ریشه پروژه پیدا نشد."
        if not game_username or not game_password:
            return False, "ابتدا نام کاربری و رمز اکانت بازی را در بخش «تنظیمات» ثبت کنید."

        env = dict(os.environ)
        env["T3N_USERNAME"] = game_username
        env["T3N_PASSWORD"] = game_password
        env["T3N_SHOT_DIR"] = str(shots_dir(uid))
        # لایه دوم مجوز: ربات قبل از شروع، اشتراک را با توکن یک‌بارمصرف از پنل چک می‌کند
        token = secrets.token_urlsafe(24)
        env["T3N_LICENSE_URL"] = "http://127.0.0.1:{}/api/license".format(
            os.environ.get("PANEL_PORT", "5001"))
        env["T3N_LICENSE_UID"] = str(uid)
        env["T3N_LICENSE_TOKEN"] = token
        # start_new_session: کل گروه فرآیند (کرومیوم فرزند) را بعداً بتوان کشت
        proc = subprocess.Popen(
            [sys.executable, str(BOT_PATH)],
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
            start_new_session=True,
        )
        _tasks[uid] = {
            "proc": proc,
            "running": True,
            "token": token,
            "logs": deque(["[{}] ربات اجرا شد (پروسه {})\n[{}] ابتدا صفحه بازی بارگذاری می‌شود؛ این مرحله ممکن است تا چند دقیقه طول بکشد...".format(
                time.strftime("%H:%M:%S"), proc.pid, time.strftime("%H:%M:%S"))], maxlen=LOG_LIMIT),
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
            "exit_code": None,
        }
        threading.Thread(target=_reader, args=(uid, proc), daemon=True).start()
    return True, "ربات اجرا شد؛ پیشرفت را در پایین همین صفحه دنبال کنید."


def license_check(uid, token):
    """اعتبارسنجی توکن اجرای ربات برای اندپوینت /api/license?uid=&token=."""
    with _lock:
        t = _tasks.get(uid)
        return bool(t and t.get("token") and t.get("token") == token)


def stop(uid):
    """توقف ربات کاربر (کل گروه فرآیند). خروجی: (ok, message)."""
    with _lock:
        t = _tasks.get(uid)
        if not t or not t["running"]:
            return False, "رباتی برای حساب شما در حال اجرا نیست."
        proc = t["proc"]
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except OSError:
            pass
    return True, "دستور توقف ربات ارسال شد."


def status(uid):
    """وضعیت و لاگ ربات یک کاربر (برای JSON API پنل)."""
    with _lock:
        t = _tasks.get(uid)
        if not t:
            return {"running": False, "started": False, "logs": []}
        return {
            "running": t["running"],
            "started": True,
            "started_at": t["started_at"],
            "finished_at": t["finished_at"],
            "exit_code": t["exit_code"],
            "logs": list(t["logs"])[-200:],
        }


def latest_screenshot(uid):
    """آخرین اسکرین‌شات ذخیره‌شده برای کاربر؛ اگر نبود None."""
    d = shots_dir(uid)
    files = sorted(d.glob("*.png"), key=lambda f: f.stat().st_mtime)
    return files[-1] if files else None


def clear_shots(uid):
    """پاک‌کردن اسکرین‌شات‌های قبلی قبل از اجرای جدید (دست آخرین اجرا حفظ شود)."""
    d = shots_dir(uid)
    for f in d.glob("*.png"):
        try:
            f.unlink()
        except OSError:
            pass


def shutdown_all():
    """هنگام خاموش‌شدن پنل، همه ربات‌های در حال اجرا متوقف می‌شوند."""
    with _lock:
        procs = [t["proc"] for t in _tasks.values() if t["running"]]
    for proc in procs:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                pass
