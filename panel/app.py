"""پنل فروش اشتراک ربات ۳ناشن — پنل مدیریت + پنل کاربری.

اجرا:
    python3 panel/app.py          # پیش‌فرض روی پورت 5001
    PANEL_PORT=8000 python3 panel/app.py

مدیر پیش‌فرض:  admin / admin123  (بعد از اولین ورود عوض کنید)
"""
import atexit
import os
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for, jsonify)
from werkzeug.security import check_password_hash, generate_password_hash

import bot_manager
import db as database
import telegram_notify
from db import (all_settings, days_left, fa_date, fa_datetime, fa_price,
                get_db, get_setting)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SETTABLE_KEYS = ("site_title", "card_number", "card_holder", "telegram_id", "support_note",
                 "tg_bot_token", "tg_admin_chat_id")

STATUS_LABELS = {"active": "فعال", "expired": "منقضی", "none": "بدون اشتراک", "disabled": "غیرفعال"}
STATUS_BADGES = {"active": "badge-success", "expired": "badge-danger", "none": "badge-muted", "disabled": "badge-warn"}
ORDER_LABELS = {"pending": "در انتظار تایید", "paid": "تایید شده", "rejected": "رد شده"}
ORDER_BADGES = {"pending": "badge-warn", "paid": "badge-success", "rejected": "badge-danger"}


def _load_secret():
    """کلید نشست Flask: از متغیر محیطی یا فایل محلی (خودکار ساخته می‌شود)."""
    if os.environ.get("PANEL_SECRET"):
        return os.environ["PANEL_SECRET"]
    path = os.path.join(BASE_DIR, ".secret_key")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            key = fh.read().strip()
            if key:
                return key
    key = secrets.token_hex(32)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(key)
    return key


app = Flask(__name__)
app.secret_key = _load_secret()
app.permanent_session_lifetime = timedelta(days=7)
app.jinja_env.filters["fa_date"] = fa_date
app.jinja_env.filters["fa_datetime"] = fa_datetime
app.jinja_env.filters["fa_price"] = fa_price

database.init_db()
app.teardown_appcontext(database.close_db)
atexit.register(bot_manager.shutdown_all)


# ---------------------------------------------------------------- ابزارها


def current_user():
    if hasattr(g, "cu"):
        return g.cu
    uid = session.get("uid")
    g.cu = None
    if uid:
        g.cu = get_db().execute(
            "SELECT u.*, p.name AS plan_name, p.duration_days AS plan_days "
            "FROM users u LEFT JOIN plans p ON p.id = u.plan_id WHERE u.id = ?",
            (uid,),
        ).fetchone()
    return g.cu


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user():
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        u = current_user()
        if not u:
            return redirect(url_for("login", next=request.path))
        if not u["is_admin"]:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def sub_status(user):
    """وضعیت اشتراک کاربر: active / expired / none / disabled."""
    if user["status"] != "active":
        return "disabled"
    if not user["expires_at"]:
        return "none"
    exp = database.parse_dt(user["expires_at"])
    if exp is None:
        return "none"
    return "active" if exp >= datetime.now() else "expired"


def parse_local_dt(value):
    """تبدیل ورودی datetime-local فرم به رشته ذخیره‌سازی."""
    value = (value or "").strip()
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


@app.template_filter("dt_local")
def dt_local(value):
    dt = database.parse_dt(value)
    return dt.strftime("%Y-%m-%dT%H:%M") if dt else ""


@app.template_filter("days_left_text")
def days_left_text(expires_at):
    dl = days_left(expires_at)
    return "{} روز باقی‌مانده".format(dl) if dl is not None else "—"


@app.context_processor
def inject_globals():
    return {
        "site_title": get_setting("site_title", "پنل فروش ربات"),
        "current_user_row": current_user(),
        "STATUS_LABELS": STATUS_LABELS,
        "STATUS_BADGES": STATUS_BADGES,
        "ORDER_LABELS": ORDER_LABELS,
        "ORDER_BADGES": ORDER_BADGES,
        "sub_status_of": sub_status,
    }


@app.errorhandler(403)
def forbidden(_e):
    return render_template("error.html", code=403, msg="دسترسی غیرمجاز — این بخش فقط برای مدیر است."), 403


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, msg="صفحه مورد نظر پیدا نشد."), 404


# ---------------------------------------------------------------- ورود / خروج


@app.route("/")
def home():
    u = current_user()
    if not u:
        return redirect(url_for("login"))
    return redirect(url_for("admin_dashboard") if u["is_admin"] else url_for("panel"))


@app.route("/login", methods=["GET", "POST"])
def login():
    u = current_user()
    if u:
        return redirect(url_for("admin_dashboard") if u["is_admin"] else url_for("panel"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        row = get_db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            if row["status"] != "active":
                flash("حساب شما توسط مدیر غیرفعال شده است.", "error")
            else:
                session["uid"] = row["id"]
                session.permanent = True
                get_db().execute("UPDATE users SET last_login = ? WHERE id = ?",
                                 (database.now_str(), row["id"]))
                get_db().commit()
                nxt = request.values.get("next", "")
                if nxt.startswith("/") and not nxt.startswith("//"):
                    return redirect(nxt)
                return redirect(url_for("admin_dashboard") if row["is_admin"] else url_for("panel"))
        else:
            flash("نام کاربری یا رمز عبور اشتباه است.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------- پنل کاربری


@app.route("/panel")
@login_required
def panel():
    u = current_user()
    st = sub_status(u)
    dl = days_left(u["expires_at"]) if st == "active" else 0
    total = u["plan_days"] or 30
    progress = min(100, round((dl or 0) * 100 / total)) if st == "active" else 0
    orders = get_db().execute(
        "SELECT o.*, p.name AS plan_name FROM orders o LEFT JOIN plans p ON p.id = o.plan_id "
        "WHERE o.user_id = ? ORDER BY o.id DESC LIMIT 6",
        (u["id"],),
    ).fetchall()
    return render_template("user_dashboard.html", u=u, st=st, days_left=dl,
                           progress=progress, orders=orders, settings=all_settings(),
                           has_game_creds=bool(u["game_username"] and u["game_password"]),
                           bot_state=bot_manager.status(u["id"]),
                           bot_max=int(bot_manager.MAX_RUNNING))


@app.route("/plans")
@login_required
def user_plans():
    plans = get_db().execute(
        "SELECT * FROM plans WHERE is_active = 1 ORDER BY price ASC").fetchall()
    return render_template("user_plans.html", plans=plans)


@app.route("/buy/<int:plan_id>", methods=["GET", "POST"])
@login_required
def buy(plan_id):
    plan = get_db().execute(
        "SELECT * FROM plans WHERE id = ? AND is_active = 1", (plan_id,)).fetchone()
    if not plan:
        abort(404)
    if request.method == "POST":
        receipt = request.form.get("receipt", "").strip()
        if len(receipt) < 4:
            flash("کد پیگیری واریز را وارد کنید (حداقل ۴ کاراکتر).", "error")
        else:
            cur = get_db().execute(
                "INSERT INTO orders (user_id, plan_id, amount, receipt, status, created_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?)",
                (current_user()["id"], plan["id"], plan["price"], receipt, database.now_str()),
            )
            get_db().commit()
            # نوتیفیکیشن تلگرام: اطلاع‌رسانی سفارش جدید به چت مدیر (خطای تلگرام هرگز ثبت سفارش را نمی‌شکند)
            try:
                order = get_db().execute(
                    "SELECT o.*, u.username, p.name AS plan_name FROM orders o "
                    "LEFT JOIN users u ON u.id = o.user_id LEFT JOIN plans p ON p.id = o.plan_id "
                    "WHERE o.id = ?", (cur.lastrowid,)).fetchone()
                telegram_notify.notify_new_order(order, base_url=request.url_root)
            except Exception:
                pass
            flash("سفارش شما ثبت شد. پس از تایید مدیر، اشتراک فعال می‌شود.", "success")
            return redirect(url_for("user_orders"))
    return render_template("user_buy.html", plan=plan, settings=all_settings())


@app.route("/orders")
@login_required
def user_orders():
    orders = get_db().execute(
        "SELECT o.*, p.name AS plan_name FROM orders o LEFT JOIN plans p ON p.id = o.plan_id "
        "WHERE o.user_id = ? ORDER BY o.id DESC",
        (current_user()["id"],),
    ).fetchall()
    return render_template("user_orders.html", orders=orders)


@app.route("/settings", methods=["GET", "POST"])
@login_required
def user_settings():
    u = current_user()
    if request.method == "POST":
        cur = request.form.get("current_password", "")
        new1 = request.form.get("new_password", "")
        new2 = request.form.get("new_password2", "")
        game_username = request.form.get("game_username", "").strip()
        if new1 or new2:
            if not check_password_hash(u["password_hash"], cur):
                flash("رمز عبور فعلی اشتباه است.", "error")
            elif len(new1) < 6:
                flash("رمز عبور جدید باید حداقل ۶ کاراکتر باشد.", "error")
            elif new1 != new2:
                flash("تکرار رمز عبور جدید مطابقت ندارد.", "error")
            else:
                get_db().execute("UPDATE users SET password_hash = ? WHERE id = ?",
                                 (generate_password_hash(new1), u["id"]))
                flash("رمز عبور با موفقیت تغییر کرد.", "success")
        # فرم «تغییر رمز عبور» فیلد game_username ندارد؛ فقط فرم اکانت بازی آن را به‌روزرسانی کند
        if "game_username" in request.form:
            game_password = request.form.get("game_password", "")
            if game_password:
                get_db().execute("UPDATE users SET game_username = ?, game_password = ? WHERE id = ?",
                                 (game_username, game_password, u["id"]))
                flash("اکانت بازی ذخیره شد.", "success")
            else:
                get_db().execute("UPDATE users SET game_username = ? WHERE id = ?",
                                 (game_username, u["id"]))
                flash("تغییرات ذخیره شد.", "success")
        # فرم «نوتیفیکیشن تلگرام»: ثبت شناسه عددی تلگرام کاربر برای دریافت نتیجه سفارش‌ها
        if "telegram_chat_id" in request.form:
            chat_id = request.form.get("telegram_chat_id", "").strip()
            if chat_id and not chat_id.lstrip("-").isdigit():
                flash("شناسه تلگرام باید عددی باشد (مثلاً 123456789).", "error")
            else:
                get_db().execute("UPDATE users SET telegram_chat_id = ? WHERE id = ?",
                                 (chat_id, u["id"]))
                flash("شناسه تلگرام ذخیره شد؛ نتیجه سفارش‌ها به تلگرام شما پیام می‌شود.", "success")
        get_db().commit()
        return redirect(url_for("user_settings"))
    return render_template("user_settings.html", u=u)


# ---------------------------------------------------------------- پنل مدیریت


@app.route("/admin")
@admin_required
def admin_dashboard():
    now = database.now_str()
    week_later = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    q = get_db()
    stats = {
        "users": q.execute("SELECT COUNT(*) c FROM users WHERE is_admin = 0").fetchone()["c"],
        "active": q.execute(
            "SELECT COUNT(*) c FROM users WHERE is_admin = 0 AND status = 'active' "
            "AND expires_at IS NOT NULL AND expires_at >= ?", (now,)).fetchone()["c"],
        "expired": q.execute(
            "SELECT COUNT(*) c FROM users WHERE is_admin = 0 AND expires_at IS NOT NULL "
            "AND expires_at < ?", (now,)).fetchone()["c"],
        "pending": q.execute("SELECT COUNT(*) c FROM orders WHERE status = 'pending'").fetchone()["c"],
        "revenue": q.execute(
            "SELECT COALESCE(SUM(amount), 0) c FROM orders WHERE status = 'paid'").fetchone()["c"],
    }
    recent = q.execute(
        "SELECT o.*, u.username, p.name AS plan_name FROM orders o "
        "LEFT JOIN users u ON u.id = o.user_id LEFT JOIN plans p ON p.id = o.plan_id "
        "ORDER BY o.id DESC LIMIT 8").fetchall()
    expiring = [dict(r) for r in q.execute(
        "SELECT u.*, p.name AS plan_name FROM users u LEFT JOIN plans p ON p.id = u.plan_id "
        "WHERE u.is_admin = 0 AND u.status = 'active' AND u.expires_at IS NOT NULL "
        "AND u.expires_at >= ? AND u.expires_at <= ? ORDER BY u.expires_at LIMIT 8",
        (now, week_later)).fetchall()]
    for row in expiring:
        row["days"] = days_left(row["expires_at"])
    running_uids = bot_manager.running_uids()
    running_rows = []
    if running_uids:
        marks = ",".join("?" for _ in running_uids)
        running_rows = [dict(r) for r in get_db().execute(
            "SELECT id, username FROM users WHERE id IN ({})".format(marks), running_uids).fetchall()]
    return render_template("admin_dashboard.html", stats=stats, recent=recent, expiring=expiring,
                           bots_running=len(running_uids), bots_running_users=running_rows)


# --- مدیریت کاربران


@app.route("/admin/users")
@admin_required
def admin_users():
    users = get_db().execute(
        "SELECT u.*, p.name AS plan_name FROM users u LEFT JOIN plans p ON p.id = u.plan_id "
        "ORDER BY u.is_admin DESC, u.id ASC").fetchall()
    return render_template("admin_users.html", users=users)


@app.route("/admin/users/new", methods=["GET", "POST"])
@admin_required
def admin_user_new():
    plans = get_db().execute("SELECT * FROM plans ORDER BY id").fetchall()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if len(username) < 3:
            flash("نام کاربری باید حداقل ۳ کاراکتر باشد.", "error")
        elif len(password) < 4:
            flash("رمز عبور باید حداقل ۴ کاراکتر باشد.", "error")
        elif get_db().execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            flash("این نام کاربری قبلاً ثبت شده است.", "error")
        else:
            get_db().execute(
                "INSERT INTO users (username, password_hash, plan_id, expires_at, status, note, "
                "game_username, game_password, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (username, generate_password_hash(password),
                 int(request.form["plan_id"]) if request.form.get("plan_id") else None,
                 parse_local_dt(request.form.get("expires_at")),
                 request.form.get("status", "active"),
                 request.form.get("note", "").strip(),
                 request.form.get("game_username", "").strip(),
                 request.form.get("game_password", ""),
                 database.now_str()))
            get_db().commit()
            flash("کاربر جدید ساخته شد.", "success")
            return redirect(url_for("admin_users"))
    return render_template("admin_user_form.html", user=None, plans=plans, is_new=True)


@app.route("/admin/users/<int:uid>/edit", methods=["GET", "POST"])
@admin_required
def admin_user_edit(uid):
    user = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if not user:
        abort(404)
    plans = get_db().execute("SELECT * FROM plans ORDER BY id").fetchall()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        dup = get_db().execute(
            "SELECT 1 FROM users WHERE username = ? AND id != ?", (username, uid)).fetchone()
        if len(username) < 3:
            flash("نام کاربری باید حداقل ۳ کاراکتر باشد.", "error")
        elif dup:
            flash("این نام کاربری قبلاً ثبت شده است.", "error")
        elif password and len(password) < 4:
            flash("رمز عبور باید حداقل ۴ کاراکتر باشد.", "error")
        else:
            expires = parse_local_dt(request.form.get("expires_at"))
            fields = {
                "username": username,
                "plan_id": int(request.form["plan_id"]) if request.form.get("plan_id") else None,
                "expires_at": expires,
                "status": request.form.get("status", "active"),
                "note": request.form.get("note", "").strip(),
                "game_username": request.form.get("game_username", "").strip(),
            }
            if request.form.get("game_password", "").strip():
                fields["game_password"] = request.form.get("game_password")
            sets = ", ".join("{} = ?".format(k) for k in fields)
            params = list(fields.values())
            if password:
                sets += ", password_hash = ?"
                params.append(generate_password_hash(password))
            params.append(uid)
            get_db().execute("UPDATE users SET {} WHERE id = ?".format(sets), params)
            get_db().commit()
            flash("تغییرات کاربر ذخیره شد.", "success")
            return redirect(url_for("admin_users"))
    return render_template("admin_user_form.html", user=user, plans=plans, is_new=False)


@app.route("/admin/users/<int:uid>/toggle", methods=["POST"])
@admin_required
def admin_user_toggle(uid):
    if uid == current_user()["id"]:
        flash("نمی‌توانید حساب خودتان را غیرفعال کنید.", "error")
        return redirect(url_for("admin_users"))
    user = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if user:
        new_status = "disabled" if user["status"] == "active" else "active"
        get_db().execute("UPDATE users SET status = ? WHERE id = ?", (new_status, uid))
        get_db().commit()
        flash("وضعیت کاربر تغییر کرد.", "success")
    return redirect(url_for("admin_users"))


@app.route("/admin/users/<int:uid>/delete", methods=["POST"])
@admin_required
def admin_user_delete(uid):
    if uid == current_user()["id"]:
        flash("نمی‌توانید حساب خودتان را حذف کنید.", "error")
        return redirect(url_for("admin_users"))
    get_db().execute("DELETE FROM orders WHERE user_id = ?", (uid,))
    get_db().execute("DELETE FROM users WHERE id = ?", (uid,))
    get_db().commit()
    flash("کاربر و سفارش‌های او حذف شد.", "success")
    return redirect(url_for("admin_users"))


# --- مدیریت پلن‌ها


@app.route("/admin/plans")
@admin_required
def admin_plans():
    plans = get_db().execute(
        "SELECT p.*, (SELECT COUNT(*) FROM users WHERE plan_id = p.id) AS members "
        "FROM plans p ORDER BY p.id ASC").fetchall()
    return render_template("admin_plans.html", plans=plans)


def _save_plan_from_form(plan_id=None):
    name = request.form.get("name", "").strip()
    try:
        price = int(request.form.get("price", "0") or 0)
    except ValueError:
        price = -1
    try:
        duration = int(request.form.get("duration_days", "0") or 0)
    except ValueError:
        duration = 0
    description = request.form.get("description", "").strip()
    is_active = 1 if request.form.get("is_active") else 0
    if not name:
        flash("نام پلن را وارد کنید.", "error")
        return False
    if price < 0:
        flash("قیمت معتبر نیست.", "error")
        return False
    if duration <= 0:
        flash("مدت اعتبار باید عددی بزرگ‌تر از صفر باشد.", "error")
        return False
    if plan_id is None:
        get_db().execute(
            "INSERT INTO plans (name, price, duration_days, description, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name, price, duration, description, is_active, database.now_str()))
        flash("پلن جدید ساخته شد.", "success")
    else:
        get_db().execute(
            "UPDATE plans SET name = ?, price = ?, duration_days = ?, description = ?, is_active = ? "
            "WHERE id = ?",
            (name, price, duration, description, is_active, plan_id))
        flash("پلن به‌روزرسانی شد.", "success")
    get_db().commit()
    return True


@app.route("/admin/plans/new", methods=["GET", "POST"])
@admin_required
def admin_plan_new():
    if request.method == "POST" and _save_plan_from_form():
        return redirect(url_for("admin_plans"))
    return render_template("admin_plan_form.html", plan=None, is_new=True)


@app.route("/admin/plans/<int:pid>/edit", methods=["GET", "POST"])
@admin_required
def admin_plan_edit(pid):
    plan = get_db().execute("SELECT * FROM plans WHERE id = ?", (pid,)).fetchone()
    if not plan:
        abort(404)
    if request.method == "POST" and _save_plan_from_form(pid):
        return redirect(url_for("admin_plans"))
    return render_template("admin_plan_form.html", plan=plan, is_new=False)


@app.route("/admin/plans/<int:pid>/delete", methods=["POST"])
@admin_required
def admin_plan_delete(pid):
    get_db().execute("UPDATE users SET plan_id = NULL WHERE plan_id = ?", (pid,))
    get_db().execute("DELETE FROM plans WHERE id = ?", (pid,))
    get_db().commit()
    flash("پلن حذف شد (کاربران این پلن بدون پلن شدند).", "success")
    return redirect(url_for("admin_plans"))


# --- مدیریت سفارش‌ها


@app.route("/admin/orders")
@admin_required
def admin_orders():
    status = request.args.get("status", "")
    sql = ("SELECT o.*, u.username, p.name AS plan_name FROM orders o "
           "LEFT JOIN users u ON u.id = o.user_id LEFT JOIN plans p ON p.id = o.plan_id")
    params = []
    if status in ("pending", "paid", "rejected"):
        sql += " WHERE o.status = ?"
        params.append(status)
    sql += " ORDER BY o.id DESC"
    orders = get_db().execute(sql, params).fetchall()
    return render_template("admin_orders.html", orders=orders, status_filter=status)


def _apply_paid_order(order):
    """اعمال سفارش تاییدشده روی اشتراک کاربر (تمدید پشت سر هم)."""
    plan = get_db().execute("SELECT * FROM plans WHERE id = ?", (order["plan_id"],)).fetchone()
    user = get_db().execute("SELECT * FROM users WHERE id = ?", (order["user_id"],)).fetchone()
    if not plan or not user:
        flash("پلن یا کاربر این سفارش دیگر وجود ندارد؛ سفارش را رد کنید.", "error")
        return False
    base = datetime.now()
    current = database.parse_dt(user["expires_at"])
    if current and current > base:
        base = current
    new_exp = (base + timedelta(days=plan["duration_days"])).strftime("%Y-%m-%d %H:%M:%S")
    get_db().execute(
        "UPDATE users SET plan_id = ?, expires_at = ?, status = 'active' WHERE id = ?",
        (plan["id"], new_exp, user["id"]))
    return True


@app.route("/admin/orders/<int:oid>/approve", methods=["POST"])
@admin_required
def admin_order_approve(oid):
    order = get_db().execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
    if not order:
        abort(404)
    if order["status"] != "pending":
        flash("این سفارش قبلاً بررسی شده است.", "error")
        return redirect(request.referrer or url_for("admin_orders"))
    if _apply_paid_order(order):
        get_db().execute(
            "UPDATE orders SET status = 'paid', decided_at = ? WHERE id = ?",
            (database.now_str(), oid))
        get_db().commit()
        # نوتیفیکیشن تلگرام: نتیجه تایید به کاربر (اگر شناسه تلگرام ثبت کرده باشد)
        try:
            row = get_db().execute(
                "SELECT o.*, u.username, u.telegram_chat_id, p.name AS plan_name FROM orders o "
                "LEFT JOIN users u ON u.id = o.user_id LEFT JOIN plans p ON p.id = o.plan_id "
                "WHERE o.id = ?", (oid,)).fetchone()
            new_exp = get_db().execute("SELECT expires_at FROM users WHERE id = ?",
                                       (order["user_id"],)).fetchone()["expires_at"]
            telegram_notify.notify_order_approved(row, new_exp, base_url=request.url_root)
        except Exception:
            pass
        flash("سفارش تایید و اشتراک کاربر فعال/تمدید شد.", "success")
    return redirect(request.referrer or url_for("admin_orders"))


@app.route("/admin/orders/<int:oid>/reject", methods=["POST"])
@admin_required
def admin_order_reject(oid):
    order = get_db().execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
    if not order:
        abort(404)
    if order["status"] != "pending":
        flash("این سفارش قبلاً بررسی شده است.", "error")
        return redirect(request.referrer or url_for("admin_orders"))
    note = request.form.get("note", "").strip()
    get_db().execute(
        "UPDATE orders SET status = 'rejected', admin_note = ?, decided_at = ? WHERE id = ?",
        (note, database.now_str(), oid))
    get_db().commit()
    # نوتیفیکیشن تلگرام: نتیجه رد به کاربر (اگر شناسه تلگرام ثبت کرده باشد)
    try:
        row = get_db().execute(
            "SELECT o.*, u.username, u.telegram_chat_id, p.name AS plan_name FROM orders o "
            "LEFT JOIN users u ON u.id = o.user_id LEFT JOIN plans p ON p.id = o.plan_id "
            "WHERE o.id = ?", (oid,)).fetchone()
        telegram_notify.notify_order_rejected(row, note, base_url=request.url_root)
    except Exception:
        pass
    flash("سفارش رد شد.", "success")
    return redirect(request.referrer or url_for("admin_orders"))


# --- تنظیمات


@app.route("/admin/settings", methods=["GET", "POST"])
@admin_required
def admin_settings():
    if request.method == "POST":
        for key in SETTABLE_KEYS:
            if key in request.form:
                value = request.form.get(key, "").strip()
                get_db().execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value))
        get_db().commit()
        flash("تنظیمات ذخیره شد.", "success")
        return redirect(url_for("admin_settings"))
    return render_template("admin_settings.html", s=all_settings())


# --- نوتیفیکیشن تلگرام: تست اتصال و شناسایی chat_id مدیر


@app.route("/admin/telegram/test", methods=["POST"])
@admin_required
def admin_telegram_test():
    """ارسال پیام آزمایشی به شناسه چت مدیر (فرم یا مقدار ذخیره‌شده)."""
    chat_id = request.form.get("tg_admin_chat_id", "").strip() or get_setting("tg_admin_chat_id", "")
    ok, msg = telegram_notify.send_message(
        chat_id, "پیام آزمایشی پنل فروش ربات — نوتیفیکیشن تلگرام سفارش‌ها فعال است.")
    flash("تلگرام: " + msg, "success" if ok else "error")
    return redirect(url_for("admin_settings"))


@app.route("/admin/telegram/chatid", methods=["POST"])
@admin_required
def admin_telegram_chatid():
    """شناسایی آخرین chat_id که با ربات گفتگو کرده (برای یافتن شناسه مدیر)."""
    ok, info = telegram_notify.last_chat_id()
    if ok:
        flash("آخرین چت فعال با ربات: {} — آن را در فیلد «شناسه چت مدیر» ذخیره کنید.".format(info),
              "success")
    else:
        flash("تلگرام: " + info, "error")
    return redirect(url_for("admin_settings"))


# ---------------------------------------------------------------- اجرای ربات از پنل


@app.route("/bot/start", methods=["POST"])
@login_required
def bot_start():
    """اجرای ربات برای کاربر جاری — فقط با اشتراک فعال."""
    u = current_user()
    if sub_status(u) != "active":
        return jsonify(ok=False,
                       message="اشتراک فعالی ندارید. برای اجرای ربات ابتدا پلن تهیه یا تمدید کنید.")
    ok, msg = bot_manager.start(u["id"], u["game_username"], u["game_password"])
    return jsonify(ok=ok, message=msg)


@app.route("/bot/stop", methods=["POST"])
@login_required
def bot_stop():
    ok, msg = bot_manager.stop(current_user()["id"])
    return jsonify(ok=ok, message=msg)


@app.route("/bot/status")
@login_required
def bot_status():
    u = current_user()
    return jsonify(
        sub_status=sub_status(u),
        has_credentials=bool(u["game_username"] and u["game_password"]),
        max_running=int(bot_manager.MAX_RUNNING),
        **bot_manager.status(u["id"]),
    )


@app.route("/bot/screenshot/latest")
@login_required
def bot_screenshot_latest():
    """آخرین اسکرین‌شات اجرای ربات این کاربر (تفکیک‌شده به‌ازای هر کاربر)."""
    path = bot_manager.latest_screenshot(current_user()["id"])
    if not path:
        return jsonify(ok=False, message="هنوز اسکرین‌شاتی ذخیره نشده است."), 404
    with open(path, "rb") as fh:
        data = fh.read()
    resp = Response(data, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/admin/bots/<int:uid>/stop", methods=["POST"])
@admin_required
def admin_bot_stop(uid):
    """مدیر می‌تواند ربات هر کاربری را متوقف کند."""
    ok, msg = bot_manager.stop(uid)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin_dashboard"))


# ---------------------------------------------------------------- API مجوز ربات


@app.route("/api/license")
def api_license():
    """بررسی اعتبار اشتراک برای ربات:
    GET /api/license?username=USER&password=PASS
    GET /api/license?uid=ID&token=TOKEN   (توکن یک‌بارمصرف اجرای ربات از پنل)
    """
    uid = request.args.get("uid", "").strip()
    token = request.args.get("token", "").strip()
    if uid and token:
        # حالت توکن یک‌بارمصرف: فقط اجرای جاری همان کاربر در پنل معتبر است
        if not uid.isdigit() or not bot_manager.license_check(int(uid), token):
            return jsonify(ok=False, valid=False, error="invalid_token"), 401
        row = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if not row or row["is_admin"]:
            return jsonify(ok=False, valid=False, error="invalid_token"), 401
    else:
        username = request.args.get("username", "").strip()
        password = request.args.get("password", "")
        row = get_db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not row or row["is_admin"] or not check_password_hash(row["password_hash"], password):
            return jsonify(ok=False, valid=False, error="invalid_credentials"), 401
    st = sub_status(row)
    plan = None
    if row["plan_id"]:
        p = get_db().execute("SELECT name FROM plans WHERE id = ?", (row["plan_id"],)).fetchone()
        plan = p["name"] if p else None
    return jsonify(
        ok=True,
        valid=(st == "active"),
        status=st,
        plan=plan,
        game_username=row["game_username"] or None,
        expires_at=row["expires_at"],
        expires_at_jalali=fa_date(row["expires_at"]) if row["expires_at"] else None,
        days_left=days_left(row["expires_at"]) if st == "active" else 0,
    )


if __name__ == "__main__":
    port = int(os.environ.get("PANEL_PORT", "5001"))
    print("* پنل فروش ربات ۳ناشن — http://0.0.0.0:{}".format(port))
    print("* ورود مدیر پیش‌فرض: admin / admin123  (بعد از ورود عوضش کنید)")
    app.run(host="0.0.0.0", port=port, debug=False)
