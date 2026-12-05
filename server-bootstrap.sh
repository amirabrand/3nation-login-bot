#!/usr/bin/env bash
# ============================================================================
# 3Nation Login Bot + Sales Panel — Ubuntu one-shot bootstrap installer
#
#   روش اجرا روی سرور (root):
#     bash <(curl -fsSL https://raw.githubusercontent.com/amirabrand/3nation-login-bot/main/server-bootstrap.sh)
#   یا:
#     git clone https://github.com/amirabrand/3nation-login-bot.git /opt/3nation-bot
#     bash /opt/3nation-bot/server-bootstrap.sh
#
#   Idempotent: safe to re-run. Existing config.json / panel.db are preserved.
# ============================================================================
set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/3nation-bot}"
REPO_URL="https://github.com/amirabrand/3nation-login-bot.git"
PANEL_PORT="${PANEL_PORT:-5001}"
CONSOLE_PORT=5000

c_green='\033[0;32m'; c_yellow='\033[1;33m'; c_red='\033[0;31m'; c_off='\033[0m'
say()  { echo -e "${c_green}==> $*${c_off}"; }
warn() { echo -e "${c_yellow}==> $*${c_off}"; }
die()  { echo -e "${c_red}==> ERROR: $*${c_off}" >&2; exit 1; }

[ "$(id -u)" = "0" ] || die "با root اجرا کنید:  sudo bash server-bootstrap.sh"
command -v apt-get >/dev/null 2>&1 || die "این اسکریپت فقط برای Debian/Ubuntu است"
export DEBIAN_FRONTEND=noninteractive

say "[1/7] نصب بسته‌های سیستمی ..."
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git curl ca-certificates libatomic1

# --- swap برای سرورهای کم‌رم (Chromium بدون swap روی سرورهای 1GB کرش می‌کند) ---
if [ "$(swapon --show 2>/dev/null | wc -l)" -eq 0 ]; then
  say "ساخت swap 2GB ..."
  if [ ! -f /swapfile ]; then
    fallocate -l 2G /swapfile 2>/dev/null \
      || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
    swapon /swapfile || true
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
fi

say "[2/7] دریافت کد پروژه در $INSTALL_DIR ..."
if [ -d "$INSTALL_DIR/.git" ]; then
  git -C "$INSTALL_DIR" fetch --depth 1 origin main || warn "fetch از GitHub ناموفق بود؛ کد فعلی حفظ می‌شود"
  git -C "$INSTALL_DIR" reset --hard origin/main || true
else
  rm -rf "$INSTALL_DIR"
  cloned=0
  for url in "$REPO_URL" \
             "https://gh-proxy.com/$REPO_URL" \
             "https://ghproxy.net/$REPO_URL"; do
    if git clone --depth 1 "$url" "$INSTALL_DIR"; then cloned=1; break; fi
    warn "clone ناموفق: $url"
  done
  [ "$cloned" = "1" ] || die "دریافت از GitHub ناموفق بود؛ مخزن را دستی دانلود و در $INSTALL_DIR آپلود کنید، سپس اسکریپت را دوباره اجرا کنید"
fi

cd "$INSTALL_DIR"

say "[3/7] ساخت محیط مجازی و نصب وابستگی‌های Python ..."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --upgrade pip >/dev/null 2>&1 || true
if ! .venv/bin/pip install -r requirements.txt; then
  warn "نصب از PyPI ناموفق بود؛ تلاش با میرور ..."
  .venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
fi

say "[4/7] نصب Chromium برای Playwright (چند دقیقه طول می‌کشد) ..."
# libatomic1 تضمین می‌کند که درایور node ی playwright روی ایمیج‌های مینیمال اجرا شود
ldconfig -p 2>/dev/null | grep -q libatomic || apt-get install -y libatomic1
if ! .venv/bin/python -m playwright install --with-deps chromium; then
  warn "نصب معمولی ناموفق؛ تلاش با میرور npmmirror ..."
  PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright \
    .venv/bin/python -m playwright install chromium || \
    die "نصب Chromium ناموفق بود؛ دستور «.venv/bin/python -m playwright install --with-deps chromium» را دستی امتحان کنید"
  .venv/bin/python -m playwright install-deps chromium || true
fi

say "[5/7] ساخت فایل تنظیمات ..."
[ -f config.json ] || cp config.example.json config.json

say "[6/7] ساخت و راه‌اندازی سرویس‌های systemd ..."
cat > /etc/systemd/system/3nation-panel.service <<UNIT
[Unit]
Description=3Nation Sales Panel (port ${PANEL_PORT})
After=network.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=PANEL_PORT=${PANEL_PORT}
ExecStart=${INSTALL_DIR}/.venv/bin/python panel/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

# کنسول ادمین عمداً فقط روی localhost گوش می‌دهد (بدون احراز هویت)
cat > /etc/systemd/system/3nation-console.service <<UNIT
[Unit]
Description=3Nation Login Console (localhost only, port ${CONSOLE_PORT})
After=network.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/python ui/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable 3nation-panel 3nation-console >/dev/null
systemctl restart 3nation-panel 3nation-console

say "[7/7] بررسی فایروال ..."
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow "${PANEL_PORT}/tcp" >/dev/null || true
  warn "پورت ${PANEL_PORT} در ufw باز شد؛ کنسول ${CONSOLE_PORT} فقط localhost است (تونل SSH: ssh -L 5000:127.0.0.1:5000 root@SERVER)"
fi

sleep 3
code_panel=$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PANEL_PORT}/" || true)
code_console=$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${CONSOLE_PORT}/" || true)
PUBLIC_IP=$(curl -s -m 5 https://ifconfig.me 2>/dev/null || curl -s -m 5 https://ipinfo.io/ip 2>/dev/null || echo "SERVER_IP")

echo
say "نصب کامل شد!"
echo
echo -e "    ${c_green}پنل فروش:   http://${PUBLIC_IP}:${PANEL_PORT}/${c_off}"
echo -e "    ورود مدیر:  admin / admin123  (بلافاصله بعد از ورود، رمز را عوض کنید)"
echo -e "    کنسول ادمین (لوکال):  http://127.0.0.1:${CONSOLE_PORT}/"
echo
echo -e "    HTTP panel  : $code_panel"
echo -e "    HTTP console: $code_console"
echo
echo "    سرویس‌ها:   systemctl status 3nation-panel 3nation-console"
echo "    لاگ زنده:   journalctl -u 3nation-panel -f"
echo
echo "    گام‌های بعدی:"
echo "      1) وارد پنل شوید و رمز مدیر را عوض کنید"
echo "      2) در «تنظیمات» توکن ربات تلگرام و آیدی چت پشتیبانی را وارد کنید (برای نوتیفیکیشن سفارش‌ها)"
echo "      3) کاربران از پنل کاربری خودشان، اجرای ربات را با دکمه «اجرای ربات» شروع می‌کنند"
