#!/usr/bin/env bash
# 3Nation 登录机器人 - Ubuntu 一键安装脚本
set -e
cd "$(dirname "$0")"

echo "==> [1/5] 安装系统依赖"
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip

echo "==> [2/5] 创建 Python 虚拟环境 .venv"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip

echo "==> [3/5] 安装 Python 依赖 (flask / playwright)"
pip install -r requirements.txt

echo "==> [4/5] 安装 Chromium (Playwright)"
python -m playwright install --with-deps chromium

echo "==> [5/5] 生成配置文件"
if [ ! -f config.json ]; then
  cp config.example.json config.json
  echo "    已生成 config.json, 请填入账号密码"
fi

chmod +x run.sh bot.py 2>/dev/null || true

echo
echo "安装完成!"
echo "  启动控制台:  ./run.sh     然后浏览器打开 http://localhost:5000"
echo "  命令行运行:  source .venv/bin/activate && python bot.py"
echo "  坐标校准:    python bot.py --calibrate"
