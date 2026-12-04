#!/usr/bin/env bash
# اجرای پنل فروش (پنل مدیریت + پنل کاربری) — پیش‌فرض پورت 5001
cd "$(dirname "$0")" || exit 1

if [ -d .venv ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

export PANEL_PORT="${PANEL_PORT:-5001}"
python3 panel/app.py
