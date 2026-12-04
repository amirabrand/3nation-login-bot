#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
3Nation 登录机器人 (3nation.ir)

原理:
    3nation.ir 是 Flutter Web (WASM) 应用, 整个界面渲染在 <canvas> 上,
    无法用 DOM 选择器操作, 因此采用:
        1. 页面加载前注入 localStorage (flutter.pref_render_lite = '1')
           启用轻量级渲染器, 避免低配机器在 WASM 编译阶段卡死;
        2. 按固定视口尺寸截图 + 鼠标坐标 点击输入框/按钮;
        3. 用键盘输入账号密码并回车提交。

用法:
    python3 bot.py                 # 按 config.json 自动登录
    python3 bot.py --calibrate     # 校准模式: 生成截图 + 坐标拾取工具
    python3 bot.py --headed        # 有头模式运行 (可视化观察)
    python3 bot.py --debug         # 保存更多过程截图
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
# 截图目录: 可用环境变量 T3N_SHOT_DIR 重定向 (多用户面板按用户隔离截图)
SCREENSHOT_DIR = Path(os.environ.get("T3N_SHOT_DIR", str(BASE_DIR / "screenshots")))

DEFAULT_CONFIG = {
    "game_url": "https://3nation.ir/play/",
    "username": "",
    "password": "",
    "headless": True,
    "viewport": {"width": 1280, "height": 800},
    "page_timeout_seconds": 360,
    "flutter_wait_seconds": 25,
    "after_login_wait_seconds": 20,
    "typing_delay_ms": 60,
    # 各控件在页面上的点击坐标 (视口内像素)。
    # 默认值为估计值, 请用 --calibrate 校准后填入真实坐标。
    "click_positions": {
        "username_field": {"x": 640, "y": 400},
        "password_field": {"x": 640, "y": 470},
        "login_button": {"x": 640, "y": 545}
    }
}


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"警告: config.json 解析失败 ({e}), 使用默认配置")
    # 环境变量优先, 方便服务器上不落盘存密码
    cfg["username"] = os.environ.get("T3N_USERNAME", cfg.get("username", ""))
    cfg["password"] = os.environ.get("T3N_PASSWORD", cfg.get("password", ""))
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def shot(page, name: str) -> Path:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOT_DIR / f"{name}.png"
    page.screenshot(path=str(path))
    log(f"已保存截图 screenshots/{name}.png")
    return path


def click(page, pos: dict, key: str, wait: float = 1.2) -> None:
    p = pos[key]
    log(f"点击 {key} -> ({p['x']}, {p['y']})")
    page.mouse.click(p["x"], p["y"])
    time.sleep(wait)


def type_text(page, text: str, delay: int) -> None:
    page.keyboard.type(text, delay=delay)
    time.sleep(0.5)


def open_game_page(browser, cfg: dict):
    """创建上下文并打开游戏页面 (含 render_lite 注入)。"""
    context = browser.new_context(viewport=cfg["viewport"])
    # 必须在页面脚本执行前写入, 否则 Flutter 已按默认渲染器启动
    context.add_init_script(
        "try { localStorage.setItem('flutter.pref_render_lite', '1'); } catch (e) {}"
    )
    page = context.new_page()
    log(f"打开 {cfg['game_url']} (视口 {cfg['viewport']['width']}x{cfg['viewport']['height']})")
    page.goto(
        cfg["game_url"],
        wait_until="domcontentloaded",
        timeout=cfg["page_timeout_seconds"] * 1000,
    )
    # 等待 Flutter canvas 出现
    page.wait_for_selector("canvas", timeout=cfg["page_timeout_seconds"] * 1000)
    log("Flutter canvas 已出现, 等待界面渲染...")
    time.sleep(cfg["flutter_wait_seconds"])
    return context, page


def _require_playwright() -> bool:
    if not HAS_PLAYWRIGHT:
        print("错误: 未安装 playwright。请先运行 ./install.sh 或 pip install -r requirements.txt")
        return False
    return True


def run_login(cfg: dict, debug: bool = False) -> bool:
    """执行登录流程, 返回 True 表示流程执行完毕 (是否成功请查看最终截图)。"""
    if not _require_playwright():
        return False
    pos = cfg["click_positions"]
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=cfg["headless"])
        try:
            context, page = open_game_page(browser, cfg)
            shot(page, "01_loaded")

            click(page, pos, "username_field")
            type_text(page, cfg["username"], cfg["typing_delay_ms"])
            if debug:
                shot(page, "02_username_typed")

            click(page, pos, "password_field")
            type_text(page, cfg["password"], cfg["typing_delay_ms"])
            if debug:
                shot(page, "03_password_typed")

            # 先点登录按钮, 再补一次回车 (双保险)
            click(page, pos, "login_button", wait=0.8)
            page.keyboard.press("Enter")

            log("已提交登录, 等待进入游戏...")
            time.sleep(cfg["after_login_wait_seconds"])
            shot(page, "04_after_login")
            log("流程结束。请查看 screenshots/04_after_login.png 确认是否进入游戏。")
            return True
        finally:
            browser.close()


def calibrate(cfg: dict) -> None:
    """校准模式: 打开页面截图, 并生成坐标拾取工具页。"""
    if not _require_playwright():
        return
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, page = open_game_page(browser, cfg)
            shot(page, "calibrate")
        finally:
            browser.close()

    tool = SCREENSHOT_DIR / "calibrator.html"
    tool.write_text(CALIBRATOR_HTML, encoding="utf-8")
    log(f"坐标拾取工具已生成: {tool}")
    log("用浏览器打开该文件, 加载 screenshots/calibrate.png, 点击各控件位置,")
    log("把显示的坐标填入 config.json 的 click_positions 后保存。")


CALIBRATOR_HTML = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<title>3Nation 坐标校准工具</title>
<style>
 body{background:#111;color:#eee;font-family:sans-serif;margin:0;padding:16px}
 #img{max-width:100%;cursor:crosshair;border:1px solid #444}
 #out{position:fixed;right:16px;bottom:16px;background:#000c;padding:12px 16px;
      border-radius:8px;font-family:monospace;white-space:pre}
</style></head><body>
<h2>点击图片任意位置即可获得坐标 (相对于截图左上角, 即视口坐标)</h2>
<p>依次点击: 用户名输入框 → 密码输入框 → 登录按钮, 把坐标抄进 config.json</p>
<input type="file" accept="image/*"><br><br>
<img id="img"><div id="out">尚未选择图片</div>
<script>
 const img=document.getElementById('img'),out=document.getElementById('out'),inp=document.querySelector('input');
 inp.onchange=e=>{const f=e.target.files[0];if(f)img.src=URL.createObjectURL(f);};
 img.onload=()=>out.textContent='图片尺寸: '+img.naturalWidth+' x '+img.naturalHeight;
 img.onclick=e=>{
   const r=img.getBoundingClientRect();
   const x=Math.round((e.clientX-r.left)*img.naturalWidth/r.width);
   const y=Math.round((e.clientY-r.top)*img.naturalHeight/r.height);
   out.textContent='点击坐标: x='+x+', y='+y+'\\n图片尺寸: '+img.naturalWidth+' x '+img.naturalHeight;
   if(navigator.clipboard)navigator.clipboard.writeText('{"x": '+x+', "y": '+y+'}');
 };
</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description="3Nation 登录机器人")
    parser.add_argument("--calibrate", action="store_true", help="生成截图和坐标拾取工具")
    parser.add_argument("--headed", action="store_true", help="有头模式运行浏览器")
    parser.add_argument("--debug", action="store_true", help="保存更多过程截图")
    args = parser.parse_args()

    cfg = load_config()
    if args.headed:
        cfg["headless"] = False

    if args.calibrate:
        calibrate(cfg)
        return

    if not cfg["username"] or not cfg["password"]:
        print("错误: 未配置用户名/密码。请编辑 config.json, 或设置环境变量 T3N_USERNAME / T3N_PASSWORD")
        sys.exit(1)

    ok = run_login(cfg, debug=args.debug)
    sys.exit(0 if ok else 2)


if __name__ == "__main__":
    main()
