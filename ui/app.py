#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
3Nation Login Bot — Local Web Login Console (UI)

    Launch: python ui/app.py   (or ./run.sh from the project root)
    Access: http://localhost:5000

Features: fill in username and password online, one-click start/stop of the login task,
real-time viewing of logs and the latest screenshot.
Settings are uniformly saved in config.json at the project root, shared with the command-line method.
"""

import subprocess
import sys
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, render_template, request, Response

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
import bot  # noqa: E402  reuses bot.py's config read/write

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
    """Background thread: reads the bot subprocess output, writes to the log buffer."""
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
        state["logs"].append(f"== اجرا پایان یافت، کد خروج {code} ==")


@app.route("/")
def index():
    cfg = bot.load_config()
    has_password = bool(cfg.get("password"))
    cfg["password"] = ""  # the password is not echoed back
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
    if pw:  # empty means the saved password is not changed
        cfg["password"] = pw
    vp = data.get("viewport") or {}
    try:
        if vp.get("width") and vp.get("height"):
            cfg["viewport"] = {"width": int(vp["width"]), "height": int(vp["height"])}
    except (TypeError, ValueError):
        pass
    cfg["headless"] = bool(data.get("headless", True))
    bot.save_config(cfg)
    return jsonify(ok=True, message="تنظیمات در config.json ذخیره شد")


@app.route("/start", methods=["POST"])
def start():
    with state_lock:
        if state["running"]:
            return jsonify(ok=False, message="یک اجرا در حال انجام است؛ ابتدا آن را متوقف کنید")
        cfg = bot.load_config()
        if not cfg.get("username") or not cfg.get("password"):
            return jsonify(ok=False, message="ابتدا نام کاربری و رمز عبور را وارد و ذخیره کنید")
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
    return jsonify(ok=True, message="اجرای ورود آغاز شد")


@app.route("/stop", methods=["POST"])
def stop():
    with state_lock:
        proc = state.get("proc")
        if proc and state["running"]:
            proc.terminate()
            return jsonify(ok=True, message="سیگنال توقف ارسال شد")
    return jsonify(ok=False, message="هیچ اجرایی در حال انجام نیست")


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
    print("آدرس کنسول ورود: http://localhost:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
