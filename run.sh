#!/usr/bin/env bash
# 启动本地 Web 登录控制台 (http://localhost:5000)
cd "$(dirname "$0")"
[ -d .venv ] || { echo "请先运行 ./install.sh"; exit 1; }
source .venv/bin/activate
exec python ui/app.py
