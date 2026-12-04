#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
3Nation 登录机器人 - 本地 Web 登录控制台 (UI)

    启动: python ui/app.py   (或项目根目录 ./run.sh)
    访问: http://localhost:5000

功能: 在线填写账号密码、一键启动/停止登录任务、实时查看日志与最新截图。
配置统一保存在项目根目录 config.json, 与命令行方式共用。
"""

import subprocess
import sys
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, render_template, request, Response

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
import bot  # noqa: E402  复用 bot.py 的配置读写

app = Flask(__name__)

state_lock = threading.Lock()
state = {
    "running": False,
    "proc": None,
    "logs": [],
    "started_at": None,
    "finished_at": None,
    "exit_code": None,
}


def _reader(proc):
    """后台线程: 读取机器人子进程输出, 写入日志缓冲。"""
    for line in proc.stdout:
        line = line.rstrip()
        if not line:
            continue
        with state_lock:
            state["logs"].append(line)
            if len(state["logs"]) > 500:
                state["logs"] = state["logs"][-500:]
    code = proc.wait()
    with state_lock:
        state["running"] = False
        state["exit_code"] = code
        state["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        state["logs"].append(f"== 任务结束, 返回码 {code} ==")


@app.route("/")
def index():
    cfg = bot.load_config()
    has_password = bool(cfg.get("password"))
    cfg["password"] = ""  # 不回显密码
    cfg["has_password"] = has_password
    return render_template("index.html", cfg=cfg)


@app.route("/save", methods=["POST"])
def save():
    cfg = bot.load_config()
    data = request.get_json(force=True)
    for key in ("game_url", "username"):
        if key in data:
            cfg[key] = (data[key] or "").strip()
    pw = data.get("password", "")
    if pw:  # 留空表示不修改已保存的密码
        cfg["password"] = pw
    vp = data.get("viewport") or {}
    try:
        if vp.get("width") and vp.get("height"):
            cfg["viewport"] = {"width": int(vp["width"]), "height": int(vp["height"])}
    except (TypeError, ValueError):
        pass
    cfg["headless"] = bool(data.get("headless", True))
    bot.save_config(cfg)
    return jsonify(ok=True, message="配置已保存到 config.json")


@app.route("/start", methods=["POST"])
def start():
    with state_lock:
        if state["running"]:
            return jsonify(ok=False, message="已有任务在运行, 请先停止")
        cfg = bot.load_config()
        if not cfg.get("username") or not cfg.get("password"):
            return jsonify(ok=False, message="请先填写用户名和密码并保存")
        proc = subprocess.Popen(
            [sys.executable, str(BASE_DIR / "bot.py")],
            cwd=str(BASE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        state.update(
            running=True,
            proc=proc,
            logs=[],
            started_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            finished_at=None,
            exit_code=None,
        )
        threading.Thread(target=_reader, args=(proc,), daemon=True).start()
    return jsonify(ok=True, message="登录任务已启动")


@app.route("/stop", methods=["POST"])
def stop():
    with state_lock:
        proc = state.get("proc")
        if proc and state["running"]:
            proc.terminate()
            return jsonify(ok=True, message="已发送停止信号")
    return jsonify(ok=False, message="当前没有运行中的任务")


@app.route("/status")
def status():
    with state_lock:
        return jsonify(
            running=state["running"],
            started_at=state["started_at"],
            finished_at=state["finished_at"],
            exit_code=state["exit_code"],
            logs=state["logs"],
        )


@app.route("/screenshot/latest")
def screenshot_latest():
    d = BASE_DIR / "screenshots"
    if d.exists():
        files = sorted(d.glob("*.png"), key=lambda f: f.stat().st_mtime)
        if files:
            return Response(files[-1].read_bytes(), mimetype="image/png")
    return Response("no screenshot yet", status=404)


if __name__ == "__main__":
    print("登录控制台地址: http://localhost:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
