#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
3Nation Login Bot (3nation.ir)

How it works:
    3nation.ir is a Flutter Web (WASM) application; the whole UI is rendered on <canvas>
    and cannot be operated with DOM selectors. Therefore:
        1. Before the page loads, localStorage is injected (flutter.pref_render_lite = '1')
           to enable the lightweight renderer and avoid low-spec machines getting stuck in the WASM compile stage;
        2. First, click the «روی کامپیوتر بازی کنید» button (the first page is a QR screen);
        3. The position of the login form elements is NOT fixed (the layout shifts when a message/error appears),
           so at every step the element positions are detected from the screenshot:
              - Input field borders (gray when unfocused, gold when focused)
              - Gold buttons (quick start / login to battle)
           and the click is performed, then it is verified that the field was focused and the text was entered.

Usage:
    python3 bot.py                 # auto login per config.json
    python3 bot.py --calibrate     # calibration mode: generates a screenshot + coordinate picker tool
    python3 bot.py --headed        # run with a visible browser (visual observation)
    python3 bot.py --debug         # save more intermediate screenshots
    python3 bot.py --legacy        # old fixed-coordinates mode (only for debugging)

After login the bot detects the «انتخاب جهان» (world selection) screen, clicks one of
the user's worlds (config world_select: first | last | 1-based index, env T3N_WORLD),
waits for the world to load and takes survey screenshots of the city view.

Exit codes:  0 = login (and world entry) successful    2 = login/world-entry failed    3 = invalid subscription    4 = numpy/Pillow missing
"""

import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

try:
    import numpy as np
    from PIL import Image
    HAS_CV = True
except ImportError:
    HAS_CV = False

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
# Screenshot directory: can be redirected via the T3N_SHOT_DIR environment variable (per-user screenshot isolation in the multi-user panel)
SCREENSHOT_DIR = Path(os.environ.get("T3N_SHOT_DIR", str(BASE_DIR / "screenshots")))

# Normal screenshot timeout (ms). If Playwright's screenshot hangs (e.g. document.fonts.ready
# never resolving on Flutter pages — a known cause of "bot stops right after the login step"),
# we fall back to a raw CDP capture that bypasses the font wait entirely.
SHOT_TIMEOUT_MS = 15000

DEFAULT_CONFIG = {
    "game_url": "https://3nation.ir/play/",
    "username": "",
    "password": "",
    "headless": True,
    "viewport": {"width": 1280, "height": 800},
    "page_timeout_seconds": 360,
    "flutter_wait_seconds": 25,
    "after_login_wait_seconds": 20,
    "typing_delay_ms": 55,
    # World selection (انتخاب جهان) screen after login:
    "auto_enter_world": True,        # after login, automatically click into one of your worlds
    "world_select": "first",         # first | last | 1-based index ("2" = your 2nd world)
    "world_load_wait_seconds": 120,  # max wait for the game world to load after the click
    "in_game_survey_seconds": 90,    # stay in the game N seconds taking survey screenshots (0 = exit right away)
    # Subscription license verification endpoint (sales panel). Leave empty = skip verification (purely local use).
    # Bots launched by the panel receive it automatically via environment variables; for manual runs fill in
    # http://127.0.0.1:5001/api/license together with T3N_LICENSE_USER / T3N_LICENSE_PASSWORD.
    "license_url": "",
    # Element auto-detection from screenshot (recommended). If false, fixed coordinates are used.
    "detect_elements": True,
    # The position of the «روی کامپیوتر بازی کنید» button on the first (QR) page — the first page layout is fixed
    "entry_button": {"x": 640, "y": 700},
    # Legacy fixed coordinates — only used in detect_elements=false mode
    "click_positions": {
        "username_field": {"x": 640, "y": 500},
        "password_field": {"x": 640, "y": 560},
        "login_button": {"x": 640, "y": 638}
    }
}


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            cfg.update(user)
            # merge per-key (if config.json is old and lacks new keys, keep the defaults)
            for key in ("click_positions", "entry_button"):
                if isinstance(user.get(key), dict):
                    merged = dict(DEFAULT_CONFIG[key])
                    merged.update(user[key])
                    cfg[key] = merged
        except Exception as e:
            print(f"Warning: config.json parsing failed ({e}), using default config")
    # Environment variables take priority, so no password is stored on disk on the server
    cfg["username"] = os.environ.get("T3N_USERNAME", cfg.get("username", ""))
    cfg["password"] = os.environ.get("T3N_PASSWORD", cfg.get("password", ""))
    cfg["license_url"] = os.environ.get("T3N_LICENSE_URL", cfg.get("license_url", ""))
    # world selection overrides (useful for per-user settings from the panel)
    wsel = os.environ.get("T3N_WORLD", "").strip().lower()
    if wsel:
        cfg["world_select"] = wsel
    aew = os.environ.get("T3N_AUTO_ENTER_WORLD", "").strip().lower()
    if aew:
        cfg["auto_enter_world"] = aew not in ("0", "false", "no", "off")
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _cdp_shot(page) -> bytes:
    """Raw Chromium screenshot via CDP — bypasses Playwright's document.fonts.ready wait,
    which can hang forever on Flutter web pages when a font request stalls."""
    client = page.context.new_cdp_session(page)
    try:
        res = client.send("Page.captureScreenshot", {"format": "png"})
        return base64.b64decode(res["data"])
    finally:
        try:
            client.detach()
        except Exception:
            pass


def _raw_shot(page) -> bytes:
    """Screenshot bytes with a hard timeout + CDP fallback (hang-proof)."""
    try:
        return page.screenshot(timeout=SHOT_TIMEOUT_MS)
    except Exception as e:
        log(f"Warning: normal screenshot failed ({e.__class__.__name__}), using CDP fallback ...")
        return _cdp_shot(page)


def shot(page, name: str) -> Path:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOT_DIR / f"{name}.png"
    path.write_bytes(_raw_shot(page))
    log(f"Screenshot saved: screenshots/{name}.png")
    return path


def grab(page):
    """Screenshot as a numpy array (for element detection)."""
    data = _raw_shot(page)
    return np.array(Image.open(io.BytesIO(data)).convert("RGB")).astype(int)


# ---------------------------------------------------------------- element detection

def _gold_buttons(img, cx: int):
    """y-center of wide gold buttons (quick start / login to battle)."""
    col = img[280:720, cx - 170: cx + 170]
    r, g, b = col[:, :, 0], col[:, :, 1], col[:, :, 2]
    gold = (r > 170) & (g > 120) & (b < 130) & (r > b + 70)
    counts = gold.sum(axis=1)
    rows = [y for y, c in enumerate(counts) if c >= 250]
    runs = []
    for y in rows:
        if runs and y - runs[-1][1] <= 4:
            runs[-1][1] = y
        else:
            runs.append([y, y])
    return [280 + (a + b) // 2 for a, b in runs if (b - a) >= 30]


def detect_form(img, cx: int):
    """Detects the two input fields + buttons from the screenshot.

    Returns (username_rect, password_rect, button_ys) or (None, None, button_ys).
    Field borders are gray when unfocused and turn gold when focused.
    """
    btns = _gold_buttons(img, cx)
    strip = img[300:700, cx - 170: cx + 160]
    r, g, b = strip[:, :, 0], strip[:, :, 1], strip[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    gray = (
        (np.abs(r - 35) <= 13) & (np.abs(g - 38) <= 13) & (np.abs(b - 44) <= 13)
        & ((mx - mn) <= 12)
    )
    goldthin = (r > 170) & (g > 120) & (b < 130) & (r > b + 70)
    border = gray | goldthin
    counts = border.sum(axis=1)
    rows = [y for y, c in enumerate(counts) if c >= 280]
    lines = []
    for y in rows:
        if lines and y - lines[-1][1] <= 3:
            lines[-1][1] = y
        else:
            lines.append([y, y])
    # only thin lines (<=4px) — buttons/underlines are taller
    ys = [300 + (a + b) // 2 for a, b in lines if (b - a) <= 4]
    if len(ys) < 4:
        return None, None, btns
    u0, u1, p0, p1 = ys[0], ys[1], ys[2], ys[3]
    ok = (
        25 <= (u1 - u0) <= 70
        and 25 <= (p1 - p0) <= 70
        and 4 <= (p0 - u1) <= 30
        and abs((u1 - u0) - (p1 - p0)) <= 15
    )
    if not ok:
        log(f"Form geometry did not match (lines={ys})")
        return None, None, btns
    return (u0, u1), (p0, p1), btns


def field_text_px(img, rect, cx: int) -> int:
    """Number of light pixels inside the field (placeholder text or typed text)."""
    strip = img[rect[0] + 3: rect[1] - 3, cx - 140: cx + 135]
    r, g, b = strip[:, :, 0], strip[:, :, 1], strip[:, :, 2]
    lo = np.minimum(np.minimum(r, g), b)
    hi = np.maximum(np.maximum(r, g), b)
    return int(((lo > 100) & ((hi - lo) < 45)).sum())


def field_focused(img, rect, cx: int) -> bool:
    """When focused, the field border turns gold."""
    for row in (rect[0], rect[0] + 1, rect[0] - 1):
        if row < 0 or row >= img.shape[0]:
            continue
        strip = img[row, cx - 170: cx + 160]
        r, g, b = strip[:, 0], strip[:, 1], strip[:, 2]
        gold = (r > 170) & (g > 120) & (b < 130) & (r > b + 70)
        if int(gold.sum()) >= 200:
            return True
    return False


def has_error(img, cx: int) -> bool:
    """The «اطلاعات ورود اشتباه است» message is salmon-red."""
    col = img[280:720, cx - 170: cx + 170]
    r, g, b = col[:, :, 0], col[:, :, 1], col[:, :, 2]
    red = (r > 170) & (g < 150) & (b > 80) & (r > g + 40)
    return int(red.sum()) >= 30


def form_present(img, cx: int) -> bool:
    u, p, _ = detect_form(img, cx)
    return u is not None and p is not None


# ---------------------------------------------------------------- world selection

def _warm_lines(img, x0: int, x1: int, y0: int, y1: int, min_count: int):
    """y centers of thin horizontal gold lines (>= min_count warm px wide) inside a band."""
    band = img[y0:y1, x0:x1]
    r, g, b = band[:, :, 0], band[:, :, 1], band[:, :, 2]
    gold = (r > 120) & (r > b + 35) & (g > r - 60) & (g < r + 10)
    counts = gold.sum(axis=1)
    runs = []
    for y, c in enumerate(counts):
        if c >= min_count:
            if runs and y - runs[-1][1] <= 3:
                runs[-1][1] = y
            else:
                runs.append([y, y])
    return [y0 + (a + bb) // 2 for a, bb in runs if (bb - a) <= 4]


def detect_world_cards(img):
    """Detects the user's world cards on the «انتخاب جهان» screen.

    Each card in the «جهان‌های شما» section is framed by two wide thin gold
    lines ~40-90px apart (measured on a real 1280x800 screenshot:
    card1 y=95..167, card2 y=178..249; border ~370px wide at x=430..855).
    Returns the list of card y-centers (empty if this is not the world screen).
    """
    ys = _warm_lines(img, 430, 855, 80, 280, 300)
    centers = []
    i = 0
    while i + 1 < len(ys):
        if 40 <= ys[i + 1] - ys[i] <= 90:
            centers.append((ys[i] + ys[i + 1]) // 2)
            i += 2
        else:
            i += 1
    return centers


def pick_world_index(centers, sel: str) -> int:
    """Maps world_select ('first' | 'last' | '2') to a 0-based index."""
    sel = (sel or "first").strip().lower()
    if sel.isdigit():
        return max(1, min(int(sel), len(centers))) - 1
    if sel == "last":
        return len(centers) - 1
    return 0


def screen_diff(a, b) -> float:
    """Mean absolute pixel difference between two screenshots (downsampled)."""
    return float(np.abs(a[::4, ::4] - b[::4, ::4]).mean())


# ---------------------------------------------------------------- typing

def click_and_type(page, label: str, rect, text: str, cx: int, debug: bool = False) -> bool:
    """Click until the field focuses (gold border), type exactly once, verify, clear + retype if needed."""
    center = (rect[0] + rect[1]) // 2
    before = field_text_px(grab(page), rect, cx)
    focused = False
    for i, x in enumerate((cx, cx - 80, cx + 60), start=1):
        log(f"Clicking the {label} field ({x},{center}) — attempt {i}")
        page.mouse.click(x, center)
        time.sleep(0.9)
        img = grab(page)
        if field_focused(img, rect, cx):
            focused = True
            log(f"The {label} field was focused.")
            break
        log(f"The {label} field was not focused yet — retrying.")
    if not focused:
        return False
    page.keyboard.type(text, delay=55)
    time.sleep(0.8)
    img = grab(page)
    after = field_text_px(img, rect, cx)
    log(f"The {label} field: pixel count before={before} after={after}")
    if abs(after - before) >= 20:
        if debug:
            shot(page, f"debug_{label}_typed")
        return True
    # verification is ambiguous → clear the field completely and retype exactly once (prevents double typing)
    log(f"Verifying {label} input is unclear — clearing with Backspace and retyping.")
    for _ in range(40):
        page.keyboard.press("Backspace")
    time.sleep(0.4)
    page.keyboard.type(text, delay=55)
    time.sleep(0.8)
    if debug:
        shot(page, f"debug_{label}_retyped")
    return True


# ---------------------------------------------------------------- browser

def open_game_page(browser, cfg: dict):
    """Creates the context and opens the game page (with render_lite injection)."""
    context = browser.new_context(viewport=cfg["viewport"])
    # must be written before the page scripts run, otherwise Flutter already started with the default renderer
    context.add_init_script(
        "try { localStorage.setItem('flutter.pref_render_lite', '1'); } catch (e) {}"
    )
    page = context.new_page()
    log(f"Opening {cfg['game_url']} (viewport {cfg['viewport']['width']}x{cfg['viewport']['height']})")
    page.goto(
        cfg["game_url"],
        wait_until="domcontentloaded",
        timeout=cfg["page_timeout_seconds"] * 1000,
    )
    # wait for the Flutter canvas
    page.wait_for_selector("canvas", timeout=cfg["page_timeout_seconds"] * 1000)
    log("Flutter canvas appeared, waiting for the UI to render...")
    time.sleep(cfg["flutter_wait_seconds"])
    return context, page


def _require_playwright() -> bool:
    if not HAS_PLAYWRIGHT:
        print("Error: playwright is not installed. Run ./install.sh or pip install -r requirements.txt first")
        return False
    return True


def _require_cv() -> bool:
    if not HAS_CV:
        print("Error: numpy/Pillow are not installed. Run: pip install -r requirements.txt first")
        return False
    return True


def check_license(cfg: dict):
    """Verifies the subscription with the sales panel (/api/license) before launch. Returns (passed, description).

    Two methods (bots launched by the panel automatically use the first one):
        1. One-time token: T3N_LICENSE_UID + T3N_LICENSE_TOKEN (auto-generated by the panel's start())
        2. Panel account:   T3N_LICENSE_USER + T3N_LICENSE_PASSWORD (falls back to the game account by default)
    If T3N_LICENSE_URL is not configured, verification is skipped and local use is not affected.
    """
    url = (cfg.get("license_url") or "").strip().rstrip("/")
    if not url:
        return True, "License service not configured (T3N_LICENSE_URL), skipping subscription verification"
    uid = os.environ.get("T3N_LICENSE_UID", "").strip()
    token = os.environ.get("T3N_LICENSE_TOKEN", "").strip()
    if uid and token:
        params = {"uid": uid, "token": token}
    else:
        params = {
            "username": os.environ.get("T3N_LICENSE_USER", cfg["username"]),
            "password": os.environ.get("T3N_LICENSE_PASSWORD", cfg["password"]),
        }
    try:
        req = urllib.request.Request(
            url + "?" + urllib.parse.urlencode(params),
            headers={"User-Agent": "3nation-bot/1.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return False, "Could not connect to the license service {}: {}".format(url, e.__class__.__name__)
    if data.get("ok") and data.get("valid"):
        plan = data.get("plan") or "-"
        days = data.get("days_left")
        return True, "Subscription verified: {} ({} days remaining)".format(plan, days if days is not None else "?")
    reason_map = {
        "invalid_credentials": "The license service username or password is wrong",
        "invalid_token": "The bot execution token is invalid (please restart from the panel)",
        "expired": "The subscription has expired, please renew in the panel and try again",
        "none": "No active subscription, please purchase/renew a plan in the panel first",
        "disabled": "The account has been disabled by the admin",
    }
    reason = reason_map.get(data.get("error")) or reason_map.get(data.get("status")) \
        or "Invalid subscription (status={})".format(data.get("status") or data.get("error") or "unknown")
    return False, reason


# ---------------------------------------------------------------- login flow

def _open_login_form(page, cfg: dict, debug: bool):
    """Clicks «روی کامپیوتر بازی کنید» and waits for the login form. Returns True/False."""
    cx = cfg["viewport"]["width"] // 2
    entry = cfg["entry_button"]
    ex, ey = entry["x"], entry["y"]
    for attempt in (1, 2):
        log(f"Clicking the «روی کامپیوتر بازی کنید» button ({ex},{ey}) — attempt {attempt}")
        page.mouse.click(ex, ey)
        # wait up to ~14s for the form
        for _ in range(7):
            time.sleep(2)
            if form_present(grab(page), cx):
                shot(page, "02_form")
                log("Login form detected.")
                return True
        if debug:
            shot(page, f"debug_no_form_a{attempt}")
    return False


def _legacy_login(page, cfg: dict, debug: bool) -> tuple:
    """Old fixed-coordinate mode (only for debugging/calibration)."""
    pos = cfg["click_positions"]
    if not _open_login_form(page, cfg, debug):
        return False, "not_detected"
    def click_key(key, wait=1.2):
        p = pos[key]
        log(f"Click {key} -> ({p['x']}, {p['y']})")
        page.mouse.click(p["x"], p["y"])
        time.sleep(wait)
    click_key("username_field")
    page.keyboard.type(cfg["username"], delay=cfg["typing_delay_ms"])
    click_key("password_field")
    page.keyboard.type(cfg["password"], delay=cfg["typing_delay_ms"])
    click_key("login_button", wait=0.8)
    page.keyboard.press("Enter")
    log("Login submitted, waiting to enter the game...")
    time.sleep(cfg["after_login_wait_seconds"])
    shot(page, "06_after_login")
    return True, "legacy_done"


def run_login(cfg: dict, debug: bool = False) -> tuple:
    """Executes the login flow. Returns (successful, result_code)."""
    if not _require_playwright():
        return False, "no_playwright"
    cx = cfg["viewport"]["width"] // 2
    detect = bool(cfg.get("detect_elements", True))
    if detect and not _require_cv():
        return False, "no_cv"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=cfg["headless"])
        try:
            context, page = open_game_page(browser, cfg)
            shot(page, "01_loaded")

            if not detect:
                return _legacy_login(page, cfg, debug)

            # 1) entry page → login form
            if not _open_login_form(page, cfg, debug):
                shot(page, "90_fail_no_form")
                return False, "not_detected"

            # 2) username
            img = grab(page)
            user_rect, pass_rect, btns = detect_form(img, cx)
            if not (user_rect and pass_rect and btns):
                shot(page, "90_fail_detect")
                return False, "not_detected"
            if not click_and_type(page, "username", user_rect, cfg["username"], cx, debug):
                shot(page, "91_fail_username")
                return False, "type_failed"

            # 3) password (detect again — layout may have shifted)
            img = grab(page)
            user_rect2, pass_rect2, btns2 = detect_form(img, cx)
            if not (user_rect2 and pass_rect2 and btns2):
                shot(page, "92_fail_redetect")
                return False, "not_detected"
            if not click_and_type(page, "password", pass_rect2, cfg["password"], cx, debug):
                shot(page, "93_fail_password")
                return False, "type_failed"
            if debug:
                shot(page, "04_password_typed")

            # 4) submit (last gold button = «ورود به نبرد»)
            img = grab(page)
            _, _, btns3 = detect_form(img, cx)
            if not btns3:
                shot(page, "94_fail_no_button")
                return False, "not_detected"
            btn_y = btns3[-1]
            log(f"Clicking the «ورود به نبرد» button ({cx},{btn_y})")
            page.mouse.click(cx, btn_y)
            time.sleep(2.5)
            img = grab(page)
            if form_present(img, cx):
                log("The form is still open — pressing Enter as a backup.")
                page.keyboard.press("Enter")
                time.sleep(3)
                img = grab(page)
            shot(page, "05_submitted")

            if form_present(img, cx):
                if has_error(img, cx):
                    log("Error message shown: username or password is incorrect.")
                    return False, "wrong_credentials"
                shot(page, "95_fail_stuck")
                return False, "stuck"

            # 5) wait for the world-selection screen (انتخاب جهان)
            log("Login submitted! Waiting for the world selection screen...")
            pre_select = img
            cards = []
            total = int(cfg["after_login_wait_seconds"])
            deadline = time.time() + max(5, total)
            while True:
                time.sleep(3)
                img = grab(page)
                cards = detect_world_cards(img)
                if cards or time.time() >= deadline:
                    break
            if not cards:
                shot(page, "06_after_login")
                log("The «انتخاب جهان» screen was not detected — the game may have entered a world directly.")
                time.sleep(15)
                shot(page, "09_in_game")
                return True, "success_no_world_screen"
            shot(page, "05_world_select")
            log(f"The «انتخاب جهان» screen detected — {len(cards)} of your worlds found.")

            if not cfg.get("auto_enter_world", True):
                return True, "success"

            # 6) click the configured world
            idx = pick_world_index(cards, str(cfg.get("world_select", "first")))
            cy = cards[idx]
            log(f"Clicking your world #{idx + 1} ({cx},{cy})")
            page.mouse.click(cx, cy)
            time.sleep(2.5)
            shot(page, "07_world_selected")

            # 7) wait for the game world to load
            log("World selected; waiting for the game to load...")
            total = int(cfg["world_load_wait_seconds"])
            entered = False
            waited = 0
            while waited < total:
                step = min(15, total - waited)
                time.sleep(step)
                waited += step
                img = grab(page)
                if not detect_world_cards(img) and screen_diff(img, pre_select) > 6:
                    entered = True
                    break
            if not entered:
                shot(page, "93_world_load_timeout")
                return False, "world_load_failed"
            log(f"The game world has loaded (~{waited}s).")

            # 8) survey screenshots of the city view (input for the upgrade automation)
            survey = int(cfg.get("in_game_survey_seconds", 90))
            shot(page, "09_in_game")
            prev = 0
            for m in (45, 90):
                if m <= survey:
                    time.sleep(m - prev)
                    prev = m
                    shot(page, f"10_in_game_{m}s")
            return True, "world_entered"
        finally:
            browser.close()


def calibrate(cfg: dict) -> None:
    """Calibration mode: takes a page screenshot and generates the coordinate picker tool page."""
    if not _require_playwright():
        return
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, page = open_game_page(browser, cfg)
            shot(page, "calibrate_entry")
            page.mouse.click(cfg["entry_button"]["x"], cfg["entry_button"]["y"])
            time.sleep(6)
            shot(page, "calibrate_form")
        finally:
            browser.close()

    tool = SCREENSHOT_DIR / "calibrator.html"
    tool.write_text(CALIBRATOR_HTML, encoding="utf-8")
    log(f"Coordinate picker tool generated: {tool}")
    log("Open this file in a browser, load screenshots/calibrate_form.png, click each element's position,")
    log("and enter the displayed coordinates into config.json (entry_button / click_positions), then save.")


CALIBRATOR_HTML = """<!doctype html>
<html lang="fa"><head><meta charset="utf-8">
<title>3Nation Coordinate Picker Tool</title>
<style>
 body{background:#111;color:#eee;font-family:sans-serif;margin:0;padding:16px}
 #img{max-width:100%;cursor:crosshair;border:1px solid #444}
 #out{position:fixed;right:16px;bottom:16px;background:#000c;padding:12px 16px;
      border-radius:8px;font-family:monospace;white-space:pre}
</style></head><body>
<h2>Click anywhere on the image to get coordinates (relative to the top-left of the screenshot, i.e., viewport coordinates)</h2>
<p>Order: «روی کامپیوتر بازی کنید» button → username field → password field → login button, then copy the coordinates into config.json</p>
<input type="file" accept="image/*"><br><br>
<img id="img"><div id="out">No image selected yet</div>
<script>
 const img=document.getElementById('img'),out=document.getElementById('out'),inp=document.querySelector('input');
 inp.onchange=e=>{const f=e.target.files[0];if(f)img.src=URL.createObjectURL(f);};
 img.onload=()=>out.textContent='Image size: '+img.naturalWidth+' x '+img.naturalHeight;
 img.onclick=e=>{
   const r=img.getBoundingClientRect();
   const x=Math.round((e.clientX-r.left)*img.naturalWidth/r.width);
   const y=Math.round((e.clientY-r.top)*img.naturalHeight/r.height);
   out.textContent='Click coordinates: x='+x+', y='+y+'\\nImage size: '+img.naturalWidth+' x '+img.naturalHeight;
   if(navigator.clipboard)navigator.clipboard.writeText('{"x": '+x+', "y": '+y+'}');
 };
</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description="3Nation Login Bot")
    parser.add_argument("--calibrate", action="store_true", help="generates a screenshot and coordinate picker")
    parser.add_argument("--headed", action="store_true", help="run the browser with a visible window")
    parser.add_argument("--debug", action="store_true", help="save more intermediate screenshots")
    parser.add_argument("--legacy", action="store_true", help="old fixed-coordinate mode")
    args = parser.parse_args()

    cfg = load_config()
    if args.headed:
        cfg["headless"] = False
    if args.legacy:
        cfg["detect_elements"] = False

    if args.calibrate:
        calibrate(cfg)
        return

    if not cfg["username"] or not cfg["password"]:
        print("Error: username/password not configured. Edit config.json, or set the T3N_USERNAME / T3N_PASSWORD environment variables")
        sys.exit(1)

    # verify the subscription before launch (sales panel / license service) — reject on failure (exit code 3)
    lic_ok, lic_msg = check_license(cfg)
    log(lic_msg)
    if not lic_ok:
        sys.exit(3)

    ok, detail = run_login(cfg, debug=args.debug)
    result_map = {
        "success": "Login successful!",
        "world_entered": "Login and world entry successful!",
        "success_no_world_screen": "Login successful — but the world selection screen was not found (probably entered a world directly; see screenshots).",
        "wrong_credentials": "Login failed — game username or password is incorrect.",
        "not_detected": "Login failed — the login form was not found (see screenshots/90_fail_no_form.png).",
        "type_failed": "Login failed — the input field could not be focused/filled (see screenshots).",
        "stuck": "Login failed — the form remained open after submit (see screenshots/95_fail_stuck.png).",
        "world_load_failed": "The world was clicked but the game did not finish loading (see screenshots/93_world_load_timeout.png).",
    }
    log("Result: " + result_map.get(detail, detail))
    sys.exit(0 if ok else 2)


if __name__ == "__main__":
    main()
