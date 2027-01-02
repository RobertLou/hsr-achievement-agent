"""
Fast Python Win32 navigation & input controller for Honkai: Star Rail (Step 2).

Replaces high-frequency PowerShell hsr_ctrl.ps1 calls (~1.5s C# compile overhead)
with <20ms native ctypes Win32 input + 60fps GDI BitBlt capture (win_capture.py),
adding:
  1. Default sprint (w+shift) for long moves / walk_until / walk_until_text
  2. Real-time minimap optical-flow stuck detection + automatic obstacle avoidance
  3. Real-time F-prompt RapidOCR keyword filtering (walk_until_text) to ignore
     irrelevant prompts like "旁听" and brake immediately on target NPC/objects
  4. Closed-loop compass heading turn (turn_to:<deg>) and optional end-of-run
     JSON observation (--observe) to halve LLM round-trips.

Safety guardrails (strictly matching hsr_ctrl.ps1):
  - SetProcessDPIAware() for exact 2560x1440 physical pixel coordinates
  - Strict foreground window lock ("崩坏：星穹铁道" / "Honkai: Star Rail") checked
    before every action and continuously inside movement loops
  - Elevated-game admin check (ERR:NOT_ADMIN_FOR_ELEVATED_GAME)
  - Guaranteed key release in try/finally on any error or focus loss.

Usage examples:
  python scripts/nav_ctrl.py preflight
  python scripts/nav_ctrl.py turn_to:90 walk_until_text:调查,5000 --observe
  python scripts/nav_ctrl.py "walk_until_text:*|exclude:旁听,6000" --observe
  python scripts/nav_ctrl.py turn_deg:45 sprint:2000 key:f,80 --observe
  python scripts/nav_ctrl.py walk_until:w+shift,4000 --no-stuck-rescue
"""
import argparse
import ctypes
from ctypes import wintypes
import json
import math
import os
import subprocess
import sys
import time
import cv2
import numpy as np
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
TOOLS_DIR = os.path.join(SCRIPT_DIR, "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import config_loader
import ui_coords

if config_loader.get_backend() == "android_scrcpy" or sys.platform != "win32":
    user32 = None
    kernel32 = None
    FastScreenGrabber = None
    get_foreground_title = None
    get_hsr_client_rect = None
    get_screen_size = None
    is_admin = None
    is_hsr_foreground = None
else:
    from win_capture import (
        FastScreenGrabber,
        get_foreground_title,
        get_hsr_client_rect,
        get_screen_size,
        is_admin,
        is_hsr_foreground,
    )
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
import observe as obs_mod

CAL_PATH = os.path.join(SCRIPT_DIR, "calibration.json")
F_TPL_PATH = os.path.join(SCRIPT_DIR, "f_template.json")

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

KEY_MAP: dict[str, int] = {
    "w": 0x57, "a": 0x41, "s": 0x53, "d": 0x44,
    "e": 0x45, "f": 0x46, "q": 0x51, "r": 0x52,
    "m": 0x4D, "j": 0x4A, "b": 0x42, "c": 0x43,
    "v": 0x56, "z": 0x5A, "t": 0x54, "u": 0x55,
    "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34, "5": 0x35,
    "space": 0x20, "spacebar": 0x20, "esc": 0x1B, "escape": 0x1B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09,
    "shift": 0x10, "lshift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
}
EXTENDED_VKS = {0x25, 0x26, 0x27, 0x28}


class NavError(RuntimeError):
    pass


# --- Process & Safety Helpers ---

def find_starrail_hwnd() -> tuple[int, bool]:
    """Return (hwnd, exists) for StarRail window."""
    found_hwnd = 0

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd, _lparam):
        nonlocal found_hwnd
        if user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            t = buf.value.strip()
            if t in ("崩坏：星穹铁道", "Honkai: Star Rail"):
                found_hwnd = hwnd
                return False
        return True

    user32.EnumWindows(enum_cb, 0)
    return found_hwnd, found_hwnd != 0


def check_starrail_needs_admin() -> tuple[bool, bool]:
    """Return (starrail_running, needs_admin_elevation)."""
    hwnd, running = find_starrail_hwnd()
    if not running:
        return False, False
    if is_admin():
        return True, False
    # Check if we can open the StarRail process with PROCESS_QUERY_LIMITED_INFORMATION
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return True, True
    PROCESS_QUERY_INFORMATION = 0x0400
    hproc = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid.value)
    if not hproc:
        return True, True
    kernel32.CloseHandle(hproc)
    return True, False


def ensure_game_foreground():
    ui_coords.check_kill_switch()
    if not is_hsr_foreground():
        raise NavError(f"ERR:NOT_FOREGROUND:{get_foreground_title()}")


def ensure_can_control():
    ui_coords.check_kill_switch()
    ensure_game_foreground()
    _running, needs_admin = check_starrail_needs_admin()
    if needs_admin:
        raise NavError(
            "ERR:NOT_ADMIN_FOR_ELEVATED_GAME (StarRail.exe is elevated; restart Antigravity / shell as Administrator)"
        )


def load_calibration() -> tuple[float, float]:
    px_per_deg = 26.67
    turn_step_px = 45.0
    if os.path.exists(CAL_PATH):
        try:
            with open(CAL_PATH, "r", encoding="utf-8") as f:
                cal = json.load(f)
            if cal.get("px_per_deg"):
                px_per_deg = float(cal["px_per_deg"])
            if cal.get("turn_step_px"):
                turn_step_px = float(cal["turn_step_px"])
        except Exception:
            pass
    return px_per_deg, turn_step_px


def load_f_template(sw: int, sh: int) -> dict | None:
    if not os.path.exists(F_TPL_PATH):
        return None
    with open(F_TPL_PATH, "r", encoding="utf-8") as f:
        tpl = json.load(f)
    sx = sw / float(tpl["ref_width"])
    sy = sh / float(tpl["ref_height"])
    pts = []
    for x, y, r, g, b in tpl["points"]:
        px = min(sw - 1, max(0, int(round(x * sx))))
        py = min(sh - 1, max(0, int(round(y * sy))))
        pts.append((px, py, int(r), int(g), int(b)))
    bx1, by1, bx2, by2 = tpl["bbox"]
    return {
        "bbox": (
            int(round(bx1 * sx)),
            int(round(by1 * sy)),
            int(round(bx2 * sx)),
            int(round(by2 * sy)),
        ),
        "points": pts,
        "tol": int(tpl.get("color_tol", 32)),
        "threshold": float(tpl.get("threshold", 0.55)),
    }


# --- Low-level Win32 Input Primitives ---

def parse_combo(combo: str) -> list[int]:
    vks = []
    for part in combo.split("+"):
        k = part.strip().lower()
        if not k:
            continue
        if k not in KEY_MAP:
            raise ValueError(f"Unknown key: {part}")
        vks.append(KEY_MAP[k])
    if not vks:
        raise ValueError(f"Empty key combo: {combo}")
    return vks


def press_keys(vks: list[int]):
    for vk in vks:
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        user32.keybd_event(vk, scan, flags, 0)


def release_keys(vks: list[int]):
    for vk in reversed(vks):
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        user32.keybd_event(vk, scan, flags, 0)


def key_hold(combo: str, hold_ms: int = 80):
    vks = parse_combo(combo)
    press_keys(vks)
    try:
        time.sleep(max(0, hold_ms) / 1000.0)
    finally:
        release_keys(vks)


def hold_pulse_key(
    hold_combo: str,
    pulse_combo: str,
    count: int = 6,
    interval_ms: int = 480,
    pulse_ms: int = 100,
    lead_ms: int = 120,
) -> dict:
    """Hold hold_combo continuously while pulsing pulse_combo without releasing hold_combo.

    Designed for 2D platformer mechanics like infinite `<<<` wall-kick climbing where
    releasing the directional key between tokens breaks wall contact.
    """
    hold_vks = parse_combo(hold_combo)
    pulse_vks = parse_combo(pulse_combo)
    pulses_done = 0
    press_keys(hold_vks)
    try:
        if lead_ms > 0:
            time.sleep(lead_ms / 1000.0)
        for i in range(max(1, count)):
            ensure_game_foreground()
            press_keys(pulse_vks)
            try:
                time.sleep(max(20, pulse_ms) / 1000.0)
            finally:
                release_keys(pulse_vks)
            pulses_done += 1
            if i + 1 < count and interval_ms > 0:
                time.sleep(interval_ms / 1000.0)
    finally:
        release_keys(pulse_vks)
        release_keys(hold_vks)
    return {
        "hold": hold_combo,
        "pulse": pulse_combo,
        "pulses": pulses_done,
        "interval_ms": interval_ms,
        "pulse_ms": pulse_ms,
        "lead_ms": lead_ms,
    }


def click_at(x: int, y: int, btn: str = "left", hold_ms: int = 60, ref_coords: bool = True):
    ui_coords.check_kill_switch()
    if ref_coords:
        ix, iy = ui_coords.ref_to_screen(x, y)
    else:
        ix, iy = int(x), int(y)
    # Use SetCursorPos + 1px relative wiggle + SetCursorPos:
    # avoids Windows DPI/multi-monitor MOUSEEVENTF_ABSOLUTE distortion on x>1900
    # while still firing Unity UI pointer-enter/hover events reliably.
    user32.SetCursorPos(ix, iy)
    time.sleep(0.03)
    user32.mouse_event(MOUSEEVENTF_MOVE, 1, 0, 0, 0)
    time.sleep(0.03)
    user32.SetCursorPos(ix, iy)
    time.sleep(0.10)
    down = MOUSEEVENTF_RIGHTDOWN if btn == "right" else MOUSEEVENTF_LEFTDOWN
    up = MOUSEEVENTF_RIGHTUP if btn == "right" else MOUSEEVENTF_LEFTUP
    user32.mouse_event(down, 0, 0, 0, 0)
    try:
        time.sleep(max(0, hold_ms) / 1000.0)
    finally:
        user32.mouse_event(up, 0, 0, 0, 0)


def move_to(x: int, y: int, ref_coords: bool = True):
    ui_coords.check_kill_switch()
    if ref_coords:
        ix, iy = ui_coords.ref_to_screen(x, y)
    else:
        ix, iy = int(x), int(y)
    user32.SetCursorPos(ix, iy)


def turn_pixels(dx: int, dy: int = 0, steps: int | None = None, turn_step_px: float = 45.0):
    if steps is None or steps < 1:
        steps = max(1, int(math.ceil(max(abs(dx), abs(dy)) / max(1.0, turn_step_px))))
    acc_x = 0
    acc_y = 0
    for i in range(1, steps + 1):
        tx = int(round(dx * i / steps))
        ty = int(round(dy * i / steps))
        sx = tx - acc_x
        sy = ty - acc_y
        if sx != 0 or sy != 0:
            user32.mouse_event(MOUSEEVENTF_MOVE, sx, sy, 0, 0)
        acc_x, acc_y = tx, ty
        time.sleep(0.015)


def drag_mouse(x1: int, y1: int, x2: int, y2: int, dur_ms: int = 500, ref_coords: bool = True):
    ui_coords.check_kill_switch()
    if ref_coords:
        rect = ui_coords.get_game_rect()
        ix1, iy1 = ui_coords.ref_to_screen(x1, y1, rect)
        ix2, iy2 = ui_coords.ref_to_screen(x2, y2, rect)
    else:
        ix1, iy1, ix2, iy2 = int(x1), int(y1), int(x2), int(y2)
    user32.SetCursorPos(ix1, iy1)
    time.sleep(0.03)
    user32.mouse_event(MOUSEEVENTF_MOVE, 1, 0, 0, 0)
    time.sleep(0.03)
    user32.SetCursorPos(ix1, iy1)
    time.sleep(0.10)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    try:
        if ix1 == ix2 and iy1 == iy2:
            time.sleep(max(0.05, dur_ms / 1000.0))
        else:
            time.sleep(0.08)
            steps = max(20, dur_ms // 16)
            sleep_s = max(0.012, (dur_ms / 1000.0) / steps)
            prev_x, prev_y = ix1, iy1
            for i in range(1, steps + 1):
                ui_coords.check_kill_switch(check_corner=False)
                x = int(round(ix1 + (ix2 - ix1) * i / steps))
                y = int(round(iy1 + (iy2 - iy1) * i / steps))
                dx, dy = x - prev_x, y - prev_y
                if dx != 0 or dy != 0:
                    user32.mouse_event(MOUSEEVENTF_MOVE, dx, dy, 0, 0)
                user32.SetCursorPos(x, y)
                prev_x, prev_y = x, y
                time.sleep(sleep_s)
            user32.SetCursorPos(ix2, iy2)
            time.sleep(0.12)
    finally:
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def scroll_wheel(delta: int):
    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(delta), 0)


# --- Vision Helpers (Fast BGR ROI Processing) ---

_RING_WIN_160: np.ndarray | None = None
_OCR_ENGINE = None


def _get_ring_window_160() -> np.ndarray:
    global _RING_WIN_160
    if _RING_WIN_160 is None:
        yy, xx = np.ogrid[:160, :160]
        r = np.sqrt((xx - 80.0) ** 2 + (yy - 80.0) ** 2)
        win_in = np.clip((r - 18.0) / 10.0, 0.0, 1.0)
        win_out = np.clip((68.0 - r) / 12.0, 0.0, 1.0)
        _RING_WIN_160 = (
            0.5 * (1.0 - np.cos(np.pi * win_in)) * 0.5 * (1.0 - np.cos(np.pi * win_out))
        ).astype(np.float32)
    return _RING_WIN_160


def prep_minimap_for_flow(mm_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(mm_bgr, cv2.COLOR_BGR2GRAY)
    if gray.shape != (160, 160):
        gray = cv2.resize(gray, (160, 160), interpolation=cv2.INTER_LINEAR)
    gray_f = gray.astype(np.float32)
    hp = gray_f - cv2.GaussianBlur(gray_f, (0, 0), 5.0)
    return (hp * _get_ring_window_160()).astype(np.float32)


def minimap_has_arrow(mm_bgr: np.ndarray) -> bool:
    """Fast check whether the blue player chevron is visible at the minimap center."""
    h, w = mm_bgr.shape[:2]
    # Center 33x33 around (w/2, h/2), matching observe.py proportions
    cy, cx = h // 2, w // 2
    half = max(8, int(round(w * 22.0 / 320.0)))
    patch = mm_bgr[max(0, cy - half):min(h, cy + half), max(0, cx - half):min(w, cx + half)]
    if patch.size == 0:
        return False
    b = patch[:, :, 0].astype(np.int16)
    g = patch[:, :, 1].astype(np.int16)
    r = patch[:, :, 2].astype(np.int16)
    mask = (b > 190) & (g > 140) & (r < 100) & ((b - r) > 100)
    return int(mask.sum()) >= 20


def check_f_in_roi(roi_bgr: np.ndarray, roi_x0: int, roi_y0: int, f_tpl: dict) -> tuple[bool, float]:
    if not f_tpl:
        return False, 0.0
    h, w = roi_bgr.shape[:2]
    tol = f_tpl["tol"]
    pts = f_tpl["points"]
    hits = 0
    for px, py, ar, ag, ab in pts:
        lx = px - roi_x0
        ly = py - roi_y0
        if 0 <= lx < w and 0 <= ly < h:
            b, g, r = int(roi_bgr[ly, lx, 0]), int(roi_bgr[ly, lx, 1]), int(roi_bgr[ly, lx, 2])
            if abs(r - ar) <= tol and abs(g - ag) <= tol and abs(b - ab) <= tol:
                hits += 1
    ratio = hits / max(1, len(pts))
    return ratio >= f_tpl["threshold"], round(ratio, 3)


def ocr_f_roi_bgr(roi_bgr: np.ndarray) -> str | None:
    """Lazy-init RapidOCR once per process and read text inside the F-prompt ROI (BGR)."""
    global _OCR_ENGINE
    try:
        if _OCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR
            _OCR_ENGINE = RapidOCR()
        rgb = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2RGB)
        res, _ = _OCR_ENGINE(rgb, use_det=True, use_cls=False, use_rec=True)
        if not res:
            return None
        texts = [item[1].strip() for item in res if len(item) >= 3 and float(item[2]) >= 0.45 and item[1].strip()]
        return " | ".join(texts) if texts else None
    except Exception:
        return None


_CLICK_TEXT_HARD_BLOCK = ("一键领取", "领取沉浸", "沉浸奖励")


def parse_click_text_spec(spec: str) -> dict:
    """
    Parse click_text spec:
      "确认移动"
      "确定/确认|region:1600,600,2500,1380|pick:bottom"
      "进入位面|optional"
      "放弃|exclude:挑战|btn:left|ms:60"
    """
    parts = [p.strip() for p in spec.split("|") if p.strip()]
    raw_kw = parts[0] if parts else ""
    keywords = [k.strip() for k in raw_kw.split("/") if k.strip()]
    if not keywords:
        raise NavError(f"ERR:EMPTY_CLICK_TEXT_QUERY:{spec}")

    region = None
    excludes: list[str] = []
    pick = "best"
    optional = False
    btn = "left"
    hold_ms = 60

    for p in parts[1:]:
        pl = p.lower()
        if pl.startswith("region:"):
            coords = [int(v.strip()) for v in p.split(":", 1)[1].split(",")]
            if len(coords) != 4:
                raise NavError(f"ERR:INVALID_REGION:{p}")
            region = tuple(coords)
        elif pl.startswith("exclude:"):
            excludes.extend([e.strip() for e in p.split(":", 1)[1].split("/") if e.strip()])
        elif pl.startswith("pick:"):
            pick = p.split(":", 1)[1].strip().lower() or "best"
        elif pl == "optional":
            optional = True
        elif pl.startswith("btn:"):
            btn = p.split(":", 1)[1].strip().lower() or "left"
        elif pl.startswith("ms:"):
            hold_ms = int(p.split(":", 1)[1].strip())

    return {
        "keywords": keywords,
        "region": region,
        "excludes": excludes,
        "pick": pick,
        "optional": optional,
        "btn": btn,
        "hold_ms": hold_ms,
    }


def click_text_on_screen(spec: str) -> dict:
    """Locate button text via local RapidOCR and click its exact center (resolution & window aware)."""
    cfg = parse_click_text_spec(spec)
    keywords: list[str] = cfg["keywords"]
    region = cfg["region"]
    excludes: list[str] = cfg["excludes"]
    pick: str = cfg["pick"]

    gx, gy, gw, gh = ui_coords.get_game_rect()
    ox, oy = 0, 0
    if region is not None:
        rx1, ry1, rx2, ry2 = region
        x1, y1, x2, y2 = ui_coords.ref_box_to_client(rx1, ry1, rx2, ry2, gw, gh)
        ox, oy = x1, y1
        grab_box = (x1, y1, x2 - x1, y2 - y1)
    else:
        grab_box = None

    with FastScreenGrabber(grab_box, client_relative=True) as grabber:
        bgr = grabber.grab()

    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    scale = 1.0 if w <= 1100 else 0.6
    if scale != 1.0:
        nw, nh = max(32, int(round(w * scale))), max(32, int(round(h * scale)))
        arr = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
        sx, sy = w / float(nw), h / float(nh)
    else:
        arr = rgb
        sx, sy = 1.0, 1.0

    ocr = obs_mod._get_ocr()
    res, _ = ocr(arr)

    seen_texts: list[str] = []
    hits: list[tuple[str, int, int, float, int]] = []  # (text, client_cx, client_cy, conf, exact_rank)
    if res:
        for box, txt, conf in res:
            t = txt.strip()
            c = float(conf)
            if not t or c < 0.45:
                continue
            seen_texts.append(t)
            if any(ex in t for ex in excludes):
                continue
            # Centralized hard safety guard (blocks reward claim / gacha / power / salvage)
            blocked, _blk_term = ui_coords.is_blocked_text(t, keywords)
            if blocked:
                continue
            exact = 1 if any(t == kw for kw in keywords) else 0
            if exact or any(kw in t for kw in keywords):
                cx = int(round((sum(p[0] for p in box) / 4.0) * sx)) + ox
                cy = int(round((sum(p[1] for p in box) / 4.0) * sy)) + oy
                hits.append((t, cx, cy, round(c, 3), exact))

    if not hits:
        if cfg["optional"]:
            return {
                "found": False,
                "query": spec,
                "seen_sample": seen_texts[:15],
            }
        raise NavError(f"ERR:TEXT_NOT_FOUND:{spec} seen={seen_texts[:12]}")

    if pick == "first":
        chosen = hits[0]
    elif pick == "last":
        chosen = hits[-1]
    elif pick == "top":
        chosen = min(hits, key=lambda h: (h[2], -h[4], -h[3]))
    elif pick == "bottom":
        chosen = max(hits, key=lambda h: (h[2], h[4], h[3]))
    elif pick == "left":
        chosen = min(hits, key=lambda h: (h[1], -h[4], -h[3]))
    elif pick == "right":
        chosen = max(hits, key=lambda h: (h[1], h[4], h[3]))
    else:
        # "best": exact match first, then bottom-right action button bias, then OCR confidence
        chosen = max(hits, key=lambda h: (h[4], h[2] + h[1] * 0.25, h[3]))

    txt, cx, cy, conf, _ = chosen
    ensure_can_control()
    click_at(gx + cx, gy + cy, cfg["btn"], cfg["hold_ms"], ref_coords=False)
    ref_x, ref_y = ui_coords.client_to_ref(cx, cy, gw, gh)
    return {
        "found": True,
        "query": spec,
        "matched": txt,
        "x": ref_x,
        "y": ref_y,
        "screen_x": gx + cx,
        "screen_y": gy + cy,
        "conf": conf,
        "candidates": len(hits),
    }


def match_f_text(text: str | None, targets: list[str], excludes: list[str]) -> bool:
    """Return True if OCR text satisfies targets & does not match excludes."""
    if not text:
        return False
    for ex in excludes:
        if ex and ex in text:
            return False
    if not targets or "*" in targets:
        return True
    return any(t in text for t in targets if t)


def parse_text_filter_spec(spec: str, extra_excludes: list[str] | None = None) -> tuple[list[str], list[str]]:
    """
    Parse target/exclude syntax:
      "调查" -> (["调查"], [])
      "黛茜/对话/调查" -> (["黛茜", "对话", "调查"], [])
      "*|exclude:旁听/查看" -> (["*"], ["旁听", "查看"])
      "对话|exclude:旁听" -> (["对话"], ["旁听"])
    """
    targets: list[str] = []
    excludes: list[str] = list(extra_excludes or [])
    parts = spec.split("|")
    if parts:
        raw_t = parts[0].strip()
        if raw_t:
            targets = [t.strip() for t in raw_t.split("/") if t.strip()]
    for p in parts[1:]:
        p = p.strip()
        if p.lower().startswith("exclude:"):
            raw_e = p.split(":", 1)[1]
            excludes.extend([e.strip() for e in raw_e.split("/") if e.strip()])
    return targets, excludes


# --- High-Level Smart Movement Loops ---

def smart_move_loop(
    combo: str,
    max_ms: int,
    poll_ms: int = 100,
    stop_on_f: bool = False,
    f_targets: list[str] | None = None,
    f_excludes: list[str] | None = None,
    anti_stuck: bool = True,
    max_rescues: int = 4,
    stuck_check_ms: int = 250,
    stuck_px_thresh: float = 1.8,
) -> dict:
    """
    Unified real-time movement loop with:
      - continuous foreground safety check
      - optional F-prompt brake (+ optional RapidOCR keyword filtering)
      - optional minimap optical-flow stuck detection & automatic obstacle avoidance.
    """
    ensure_can_control()
    _gx, _gy, sw, sh = ui_coords.get_game_rect()
    f_tpl = load_f_template(sw, sh) if stop_on_f else None

    # ROI boxes scaled to current game client resolution (FastScreenGrabber applies window offset)
    mm_x1, mm_y1, mm_x2, mm_y2 = ui_coords.ref_box_to_client(28, 42, 348, 362, sw, sh)
    f_x1, f_y1, f_x2, f_y2 = ui_coords.ref_box_to_client(1445, 760, 2130, 900, sw, sh)

    use_ocr = bool(stop_on_f and (f_targets is not None or f_excludes))
    targets = f_targets if f_targets is not None else ["*"]
    excludes = f_excludes or []

    vks = parse_combo(combo)
    rescues = 0
    ignored_prompts: list[str] = []
    matched_text: str | None = None
    stopped_reason = "TIMEOUT"
    total_moved_px = 0.0

    mm_grab = FastScreenGrabber((mm_x1, mm_y1, mm_x2 - mm_x1, mm_y2 - mm_y1)) if anti_stuck else None
    f_grab = FastScreenGrabber((f_x1, f_y1, f_x2 - f_x1, f_y2 - f_y1)) if stop_on_f else None

    try:
        # Immediate pre-check before moving if stopping on F
        if f_grab and f_tpl:
            roi = f_grab.grab()
            has_f, _ratio = check_f_in_roi(roi, f_x1, f_y1, f_tpl)
            if has_f:
                if not use_ocr:
                    return {
                        "stopped": "F_PROMPT",
                        "elapsed_ms": 0,
                        "f_text": None,
                        "rescues": 0,
                        "moved_px": 0.0,
                        "ignored_prompts": [],
                    }
                txt = ocr_f_roi_bgr(roi)
                if match_f_text(txt, targets, excludes):
                    return {
                        "stopped": "F_TEXT_MATCH",
                        "elapsed_ms": 0,
                        "f_text": txt,
                        "rescues": 0,
                        "moved_px": 0.0,
                        "ignored_prompts": [],
                    }
                elif txt and txt not in ignored_prompts:
                    ignored_prompts.append(txt)

        t_start = time.perf_counter()
        paused_s = 0.0
        last_stuck_ts = t_start
        last_ocr_ts = 0.0
        f_was_ignored = False
        prev_mm_flow: np.ndarray | None = None
        stuck_streak = 0
        rescue_dir_idx = 0

        if mm_grab:
            mm0 = mm_grab.grab()
            if minimap_has_arrow(mm0):
                prev_mm_flow = prep_minimap_for_flow(mm0)

        press_keys(vks)
        keys_held = True
        try:
            while True:
                now = time.perf_counter()
                elapsed_ms = int((now - t_start - paused_s) * 1000)
                if elapsed_ms >= max_ms:
                    stopped_reason = "TIMEOUT"
                    break

                time.sleep(min(poll_ms, max(10, max_ms - elapsed_ms)) / 1000.0)
                now = time.perf_counter()

                if not is_hsr_foreground():
                    stopped_reason = f"ERR:NOT_FOREGROUND:{get_foreground_title()}"
                    break
                ui_coords.check_kill_switch()

                # 1. Check F-prompt (and optional OCR filter with zero-overshoot brake)
                f_currently_visible = False
                if f_grab and f_tpl:
                    roi = f_grab.grab()
                    has_f, _ratio = check_f_in_roi(roi, f_x1, f_y1, f_tpl)
                    if has_f:
                        f_currently_visible = True
                        if not use_ocr:
                            stopped_reason = "F_PROMPT"
                            break
                        # Only re-run OCR if this is a fresh F-prompt or >= 0.9s passed since last ignored prompt
                        if (not f_was_ignored) or ((now - last_ocr_ts) >= 0.90):
                            # Brake immediately during OCR so we never overshoot the target NPC
                            t_ocr_start = time.perf_counter()
                            release_keys(vks)
                            keys_held = False
                            txt = ocr_f_roi_bgr(roi)
                            t_ocr_end = time.perf_counter()
                            paused_s += (t_ocr_end - t_ocr_start)
                            last_ocr_ts = t_ocr_end
                            if match_f_text(txt, targets, excludes):
                                matched_text = txt
                                stopped_reason = "F_TEXT_MATCH"
                                break
                            if txt and txt not in ignored_prompts:
                                ignored_prompts.append(txt)
                            f_was_ignored = True
                            if not is_hsr_foreground():
                                stopped_reason = f"ERR:NOT_FOREGROUND:{get_foreground_title()}"
                                break
                            # Resume moving past ignored prompt and refresh minimap flow baseline
                            if mm_grab:
                                mm_res = mm_grab.grab()
                                prev_mm_flow = prep_minimap_for_flow(mm_res) if minimap_has_arrow(mm_res) else None
                            last_stuck_ts = time.perf_counter()
                            press_keys(vks)
                            keys_held = True
                    else:
                        f_was_ignored = False

                # 2. Check minimap optical-flow stuck detection
                if mm_grab and (not f_currently_visible) and ((now - last_stuck_ts) * 1000.0 >= stuck_check_ms):
                    last_stuck_ts = now
                    mm_cur = mm_grab.grab()
                    if minimap_has_arrow(mm_cur):
                        cur_flow = prep_minimap_for_flow(mm_cur)
                        if prev_mm_flow is not None:
                            (dx, dy), resp = cv2.phaseCorrelate(prev_mm_flow, cur_flow)
                            step_moved = math.hypot(dx, dy)
                            if resp >= 0.15:
                                total_moved_px += step_moved
                                if step_moved < stuck_px_thresh:
                                    stuck_streak += 1
                                else:
                                    stuck_streak = 0
                        prev_mm_flow = cur_flow

                        # 2 consecutive low-motion windows (~500ms) -> trigger local obstacle avoidance
                        if stuck_streak >= 2:
                            if rescues >= max_rescues:
                                stopped_reason = "STUCK_EXHAUSTED"
                                break
                            rescues += 1
                            stuck_streak = 0
                            # Release forward keys -> short back -> alternating sidestep -> resume
                            release_keys(vks)
                            keys_held = False
                            if not is_hsr_foreground():
                                stopped_reason = f"ERR:NOT_FOREGROUND:{get_foreground_title()}"
                                break
                            key_hold("s", 220)
                            side_key = "a" if (rescue_dir_idx % 2 == 0) else "d"
                            rescue_dir_idx += 1
                            if not is_hsr_foreground():
                                stopped_reason = f"ERR:NOT_FOREGROUND:{get_foreground_title()}"
                                break
                            key_hold(side_key, 520)
                            if not is_hsr_foreground():
                                stopped_reason = f"ERR:NOT_FOREGROUND:{get_foreground_title()}"
                                break
                            # Refresh reference minimap before resuming forward
                            mm_after = mm_grab.grab()
                            prev_mm_flow = prep_minimap_for_flow(mm_after) if minimap_has_arrow(mm_after) else None
                            last_stuck_ts = time.perf_counter()
                            press_keys(vks)
                            keys_held = True
                    else:
                        # Minimap temporarily hidden (menu/cutscene); reset streak
                        prev_mm_flow = None
                        stuck_streak = 0
        finally:
            if keys_held:
                release_keys(vks)

        elapsed_total = int((time.perf_counter() - t_start) * 1000)
        if stopped_reason.startswith("ERR:"):
            raise NavError(stopped_reason)
        return {
            "stopped": stopped_reason,
            "elapsed_ms": elapsed_total,
            "f_text": matched_text,
            "rescues": rescues,
            "moved_px": round(total_moved_px, 1),
            "ignored_prompts": ignored_prompts,
        }
    finally:
        if mm_grab:
            mm_grab.close()
        if f_grab:
            f_grab.close()


def angle_diff_cw(current_deg: float, target_deg: float) -> float:
    """Shortest signed clockwise angle from current_deg to target_deg in (-180, 180]."""
    return (target_deg - current_deg + 540.0) % 360.0 - 180.0


def _stable_camera_read(grabber, tries: int = 3, tol_deg: float = 15.0) -> tuple:
    """Read the camera view cone until 2 consecutive frames agree within `tol_deg`.

    A single-frame read can jump when the cone is occluded mid-turn (e.g.
    182→31→184), making closed-loop steering circle forever; a frame is only
    trusted when the next frame confirms it.  Returns (camera_deg, snr).
    """

    def _once() -> tuple:
        bgr = grabber.grab()
        im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        return obs_mod.detect_minimap_camera(im)

    try:
        return obs_mod.stable_minimap_camera(_once, tries=tries, tol_deg=tol_deg)
    except Exception:
        return -1.0, 0.0


def turn_to_heading(target_deg: float, tol_deg: float = 8.0, max_iters: int = 3) -> dict:
    """Closed-loop turn to an exact compass heading.
    Prefers the minimap's 90-deg camera view cone (instantaneous on mouse turn, no W-tap needed,
    immune to wall/railing collisions and anchor icon overlap); falls back to player chevron if cone SNR is low.
    Camera bearing is only trusted when two consecutive frames agree (see `_stable_camera_read`).
    """
    ensure_can_control()
    px_per_deg, turn_step_px = load_calibration()
    last_deg = -1.0
    last_iou = 0.0
    last_cam = -1.0
    last_snr = 0.0
    mode = "camera"
    iters_used = 0
    with FastScreenGrabber() as grabber:
        for i in range(max_iters):
            ensure_game_foreground()
            bgr = grabber.grab()
            im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            deg, iou = obs_mod.detect_minimap_heading(im)
            if iou >= 0.45:
                cam_deg, cam_snr = _stable_camera_read(grabber)
            else:
                cam_deg, cam_snr = -1.0, 0.0
            last_deg, last_iou, last_cam, last_snr = deg, iou, cam_deg, cam_snr
            if deg < 0 or iou < 0.45:
                return {"ok": False, "reason": "MINIMAP_ARROW_NOT_VISIBLE", "heading_deg": deg, "iou": iou, "src": "none"}
            use_cam = (cam_deg >= 0 and cam_snr >= 4.0)
            mode = "camera" if use_cam else "chevron"
            cur_deg = cam_deg if use_cam else deg
            diff = angle_diff_cw(cur_deg, target_deg)
            if abs(diff) <= tol_deg:
                return {
                    "ok": True,
                    "mode": mode,
                    "src": mode,
                    "camera_deg": cam_deg,
                    "camera_snr": cam_snr,
                    "heading_deg": deg,
                    "target_deg": target_deg,
                    "diff_deg": round(diff, 1),
                    "iters": i,
                }
            dx = int(round(diff * px_per_deg))
            turn_pixels(dx, 0, turn_step_px=turn_step_px)
            if use_cam:
                # Camera view cone rotates immediately without pressing W!
                time.sleep(0.16)
            else:
                time.sleep(0.18)
                key_hold("w", 75)
                time.sleep(0.28)
            iters_used = i + 1

        # Final read
        bgr = grabber.grab()
        im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        last_deg, last_iou = obs_mod.detect_minimap_heading(im)
        if last_iou >= 0.45:
            last_cam, last_snr = _stable_camera_read(grabber)
        else:
            last_cam, last_snr = -1.0, 0.0
        use_cam = (last_cam >= 0 and last_snr >= 4.0)
        mode = "camera" if use_cam else "chevron"
        cur_deg = last_cam if use_cam else last_deg
        diff = angle_diff_cw(cur_deg, target_deg) if cur_deg >= 0 else 999.0
        return {
            "ok": abs(diff) <= tol_deg * 1.5,
            "mode": mode,
            "src": mode,
            "camera_deg": last_cam,
            "camera_snr": last_snr,
            "heading_deg": last_deg,
            "target_deg": target_deg,
            "diff_deg": round(diff, 1),
            "iters": iters_used,
            "iou": last_iou,
        }


def run_end_observe(save_img: bool = False, hq: bool = False, check_combat: bool = True) -> dict:
    """Capture a fresh post-action observation reusing observe.py logic in-process."""
    fg = get_foreground_title()
    is_game = is_hsr_foreground()
    with FastScreenGrabber() as grabber:
        bgr = grabber.grab()
    im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    heading_deg, heading_iou = obs_mod.detect_minimap_heading(im)
    camera_deg, camera_snr = obs_mod.detect_minimap_camera(im) if heading_iou >= 0.45 else (-1.0, 0.0)
    has_f, f_ratio = obs_mod.detect_f_prompt(im)
    f_text = obs_mod.ocr_f_prompt_text(im) if has_f else None
    combat_state = None
    if check_combat and heading_iou < 0.45:
        cs = obs_mod.detect_combat_state(im, heading_iou=heading_iou, ocr_sp=True)
        if cs.get("in_combat"):
            combat_state = cs
    ach_banner = obs_mod.detect_achievement_banner(im, auto_save=True, force_ocr=False)
    shift, moved_px, possibly_stuck = obs_mod.compute_minimap_motion(im, heading_iou, reset=False)

    saved_path = None
    composite_kb = None
    if save_img or hq:
        saved_path = obs_mod.DEFAULT_OUT
        composite_kb = obs_mod.build_composite(
            im, heading_deg, heading_iou, has_f, f_ratio, saved_path,
            hq=hq, f_text=f_text, moved_px=moved_px, possibly_stuck=possibly_stuck,
            camera_deg=camera_deg, camera_snr=camera_snr,
        )
    return {
        "foreground": fg,
        "is_game": is_game,
        "heading_deg": heading_deg,
        "heading_cardinal": obs_mod.cardinal_from_deg(heading_deg) if heading_deg >= 0 else None,
        "heading_iou": heading_iou,
        "camera_deg": camera_deg,
        "camera_cardinal": obs_mod.cardinal_from_deg(camera_deg) if camera_deg >= 0 else None,
        "camera_snr": camera_snr,
        "has_f_prompt": has_f,
        "f_match_ratio": f_ratio,
        "f_text": f_text,
        "combat": combat_state,
        "achievement_banner": ach_banner if ach_banner.get("detected") else None,
        "minimap_shift_px": shift,
        "moved_px": moved_px,
        "possibly_stuck": possibly_stuck,
        "composite": saved_path,
        "composite_kb": composite_kb,
    }


def main():
    parser = argparse.ArgumentParser(description="Fast Python Win32 navigation controller for HSR (Step 2)")
    parser.add_argument("cmds", nargs="+", help="Sequence of commands (e.g. preflight, turn_deg:45, sprint:2000, walk_until_text:调查,5000)")
    parser.add_argument("--no-sprint", action="store_true", help="Default to 'w' instead of 'w+shift' for walk_until / walk_until_text")
    parser.add_argument("--no-stuck-rescue", action="store_true", help="Disable minimap optical-flow auto-unstick during movement")
    parser.add_argument("--exclude", default="", help="Default slash-separated F-prompt exclude keywords (e.g. 旁听/查看)")
    parser.add_argument("--observe", action="store_true", help="Append observe JSON snapshot after executing commands")
    parser.add_argument("--save-observe", action="store_true", help="Also save compact composite latest.jpg when --observe is set")
    parser.add_argument("--hq", action="store_true", help="Save HQ composite when --save-observe is set")
    args = parser.parse_args()
    if config_loader.get_backend() == "android_scrcpy":
        from backends import nav_android

        sys.exit(nav_android.dispatch(args))

    px_per_deg, turn_step_px = load_calibration()
    default_move_key = "w" if args.no_sprint else "w+shift"
    anti_stuck = not args.no_stuck_rescue
    default_excludes = [e.strip() for e in args.exclude.split("/") if e.strip()]

    events = []
    try:
        for raw_cmd in args.cmds:
            if ":" in raw_cmd:
                op, arg = raw_cmd.split(":", 1)
            else:
                op, arg = raw_cmd, ""
            op = op.strip().lower()

            if op not in ("sleep", "fg", "preflight", "focus", "launch"):
                ensure_can_control()

            if op == "fg":
                events.append({"op": "fg", "foreground": get_foreground_title()})

            elif op == "preflight":
                sr_running, needs_admin = check_starrail_needs_admin()
                sw, sh = get_screen_size()
                gx, gy, gw, gh = ui_coords.get_game_rect()
                ok_16_9, aspect = ui_coords.check_aspect_16_9(gw, gh)
                game_exe = config_loader.get_game_exe_path()
                events.append({
                    "op": "preflight",
                    "is_admin": is_admin(),
                    "starrail_running": sr_running,
                    "starrail_needs_admin": needs_admin,
                    "game_exe_configured": bool(game_exe and os.path.exists(game_exe)),
                    "foreground": get_foreground_title(),
                    "is_game_foreground": is_hsr_foreground(),
                    "screen_size": f"{sw}x{sh}",
                    "game_client_rect": [gx, gy, gw, gh],
                    "game_aspect_ratio": aspect,
                    "is_16_9": ok_16_9,
                    "kill_switch": "F12 or top-left corner (0,0)",
                    "px_per_deg": px_per_deg,
                    "default_move_key": default_move_key,
                    "anti_stuck": anti_stuck,
                })

            elif op == "launch":
                sr_running, _ = check_starrail_needs_admin()
                if sr_running:
                    events.append({"op": "launch", "already_running": True})
                else:
                    game_exe = config_loader.get_game_exe_path()
                    if not game_exe or not os.path.exists(game_exe):
                        raise NavError("ERR:GAME_EXE_NOT_CONFIGURED (set game_exe_path in config.local.json or HSR_GAME_EXE)")
                    os.startfile(game_exe)
                    events.append({"op": "launch", "launched": True})

            elif op == "focus":
                hwnd, running = find_starrail_hwnd()
                if not running:
                    raise NavError("ERR:STARRAIL_WINDOW_NOT_FOUND")
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                time.sleep(0.3)
                events.append({"op": "focus", "foreground": get_foreground_title(), "is_game": is_hsr_foreground()})

            elif op in ("sleep", "wait"):
                ms = int(arg) if arg else 100
                time.sleep(max(0, ms) / 1000.0)
                events.append({"op": "sleep", "ms": ms})

            elif op == "key":
                a = arg.split(",")
                k = a[0].strip()
                ms = int(a[1]) if len(a) > 1 and a[1].strip() else 80
                key_hold(k, ms)
                events.append({"op": "key", "key": k, "ms": ms})

            elif op == "hold_pulse":
                # Format: hold_pulse:<hold_key>,<pulse_key>[,count][,interval_ms][,pulse_ms][,lead_ms]
                a = arg.split(",")
                if len(a) < 2:
                    raise NavError("hold_pulse requires at least <hold_key>,<pulse_key>")
                hk = a[0].strip()
                pk = a[1].strip()
                cnt = int(a[2]) if len(a) > 2 and a[2].strip() else 6
                iv_ms = int(a[3]) if len(a) > 3 and a[3].strip() else 480
                p_ms = int(a[4]) if len(a) > 4 and a[4].strip() else 100
                l_ms = int(a[5]) if len(a) > 5 and a[5].strip() else 120
                res = hold_pulse_key(hk, pk, count=cnt, interval_ms=iv_ms, pulse_ms=p_ms, lead_ms=l_ms)
                events.append({"op": "hold_pulse", **res})

            elif op == "skill":
                gap = int(arg) if arg and arg.strip() else 240
                key_hold("e", 70)
                time.sleep(max(50, gap) / 1000.0)
                key_hold("e", 70)
                events.append({"op": "skill", "gap_ms": gap})

            elif op in ("click", "click_at"):
                a = arg.split(",")
                x, y = int(a[0]), int(a[1])
                btn = a[2].strip().lower() if len(a) > 2 and a[2].strip() else "left"
                ms = int(a[3]) if len(a) > 3 and a[3].strip() else 60
                click_at(x, y, btn, ms)
                events.append({"op": "click", "x": x, "y": y, "btn": btn, "ms": ms})

            elif op == "abs_click":
                a = arg.split(",")
                x, y = int(a[0]), int(a[1])
                btn = a[2].strip().lower() if len(a) > 2 and a[2].strip() else "left"
                ms = int(a[3]) if len(a) > 3 and a[3].strip() else 80
                sx_px, sy_px = ui_coords.ref_to_screen(x, y)
                sw, sh = get_screen_size()
                abs_x = int(round(sx_px * 65535.0 / max(1, sw - 1)))
                abs_y = int(round(sy_px * 65535.0 / max(1, sh - 1)))
                user32.SetCursorPos(sx_px, sy_px)
                user32.mouse_event(MOUSEEVENTF_MOVE | 0x8000, abs_x, abs_y, 0, 0)
                time.sleep(0.10)
                down = MOUSEEVENTF_RIGHTDOWN if btn == "right" else MOUSEEVENTF_LEFTDOWN
                up = MOUSEEVENTF_RIGHTUP if btn == "right" else MOUSEEVENTF_LEFTUP
                user32.mouse_event(down | 0x8000, abs_x, abs_y, 0, 0)
                time.sleep(max(0, ms) / 1000.0)
                user32.mouse_event(up | 0x8000, abs_x, abs_y, 0, 0)
                events.append({"op": "abs_click", "x": x, "y": y, "screen_x": sx_px, "screen_y": sy_px, "btn": btn, "ms": ms})

            elif op == "drag":
                a = arg.split(",")
                x1, y1, x2, y2 = int(a[0]), int(a[1]), int(a[2]), int(a[3])
                ms = int(a[4]) if len(a) > 4 and a[4].strip() else 450
                drag_mouse(x1, y1, x2, y2, ms)
                events.append({"op": "drag", "from": [x1, y1], "to": [x2, y2], "ms": ms})

            elif op == "alt_click":
                a = arg.split(",")
                x, y = int(a[0]), int(a[1])
                btn = a[2].strip().lower() if len(a) > 2 and a[2].strip() else "left"
                ms = int(a[3]) if len(a) > 3 and a[3].strip() else 60
                alt_vks = parse_combo("alt")
                press_keys(alt_vks)
                try:
                    time.sleep(0.14)
                    click_at(x, y, btn, ms)
                    time.sleep(0.08)
                finally:
                    release_keys(alt_vks)
                events.append({"op": "alt_click", "x": x, "y": y, "btn": btn, "ms": ms})

            elif op == "click_img":
                # Convert compact latest.jpg (1046x450, right panel x>=246, scale 3.2x) coords to 2560x1440
                a = arg.split(",")
                ix, iy = float(a[0]), float(a[1])
                if ix < 246:
                    raise NavError(f"click_img x={ix} is inside minimap panel (<246); pass right-panel x")
                x = int(round((ix - 246.0) * 3.2))
                y = int(round(iy * 3.2))
                btn = a[2].strip().lower() if len(a) > 2 and a[2].strip() else "left"
                ms = int(a[3]) if len(a) > 3 and a[3].strip() else 60
                click_at(x, y, btn, ms)
                events.append({"op": "click_img", "img": [ix, iy], "x": x, "y": y, "btn": btn, "ms": ms})

            elif op == "click_text":
                # RapidOCR text-based click: click_text:<kw1/kw2>[|region:x1,y1,x2,y2][|exclude:w1/w2][|pick:best|bottom|top|left|right|first|last][|optional]
                res = click_text_on_screen(arg)
                events.append({"op": "click_text", **res})

            elif op == "move":
                a = arg.split(",")
                move_to(int(a[0]), int(a[1]))
                events.append({"op": "move", "x": int(a[0]), "y": int(a[1])})

            elif op == "turn":
                a = arg.split(",")
                dx = int(a[0])
                dy = int(a[1]) if len(a) > 1 and a[1].strip() else 0
                st = int(a[2]) if len(a) > 2 and a[2].strip() else None
                turn_pixels(dx, dy, steps=st, turn_step_px=turn_step_px)
                events.append({"op": "turn", "dx": dx, "dy": dy})

            elif op == "turn_deg":
                a = arg.split(",")
                deg = float(a[0])
                dy = int(a[1]) if len(a) > 1 and a[1].strip() else 0
                dx = int(round(deg * px_per_deg))
                turn_pixels(dx, dy, turn_step_px=turn_step_px)
                events.append({"op": "turn_deg", "deg": deg, "dx": dx, "dy": dy})

            elif op == "turn_to":
                a = arg.split(",")
                target_deg = float(a[0]) % 360.0
                tol = float(a[1]) if len(a) > 1 and a[1].strip() else 8.0
                res = turn_to_heading(target_deg, tol_deg=tol)
                events.append({"op": "turn_to", **res})

            elif op == "sprint":
                a = arg.split(",")
                ms = int(a[0]) if a and a[0].strip() else 1500
                k = a[1].strip() if len(a) > 1 and a[1].strip() else "w+shift"
                res = smart_move_loop(k, max_ms=ms, stop_on_f=False, anti_stuck=anti_stuck)
                events.append({"op": "sprint", "key": k, **res})

            elif op == "walk":
                a = arg.split(",")
                ms = int(a[0]) if a and a[0].strip() else 1000
                k = a[1].strip() if len(a) > 1 and a[1].strip() else "w"
                res = smart_move_loop(k, max_ms=ms, stop_on_f=False, anti_stuck=anti_stuck)
                events.append({"op": "walk", "key": k, **res})

            elif op == "walk_until":
                a = arg.split(",")
                k = a[0].strip() if a and a[0].strip() else default_move_key
                if k == "sprint":
                    k = "w+shift"
                max_ms = int(a[1]) if len(a) > 1 and a[1].strip() else 4500
                poll_ms = int(a[2]) if len(a) > 2 and a[2].strip() else 100
                res = smart_move_loop(
                    k, max_ms=max_ms, poll_ms=poll_ms,
                    stop_on_f=True,
                    f_targets=["*"] if default_excludes else None,
                    f_excludes=default_excludes,
                    anti_stuck=anti_stuck,
                )
                events.append({"op": "walk_until", "key": k, **res})

            elif op == "walk_until_text":
                # Format: walk_until_text:<targets>[|exclude:<excludes>][,maxMs][,key]
                a = arg.split(",")
                spec = a[0].strip() if a else "*"
                max_ms = int(a[1]) if len(a) > 1 and a[1].strip() else 6000
                k = a[2].strip() if len(a) > 2 and a[2].strip() else default_move_key
                if k == "sprint":
                    k = "w+shift"
                targets, excludes = parse_text_filter_spec(spec, default_excludes)
                res = smart_move_loop(
                    k, max_ms=max_ms, poll_ms=100,
                    stop_on_f=True,
                    f_targets=targets,
                    f_excludes=excludes,
                    anti_stuck=anti_stuck,
                )
                events.append({"op": "walk_until_text", "key": k, "targets": targets, "excludes": excludes, **res})

            elif op == "slow_until_text":
                # Zero-sprint-inertia F-prompt seeker: pure 'w' + 70ms poll + optional auto-press F
                # Format: slow_until_text:<targets>[,maxMs][,press_f]
                a = arg.split(",")
                spec = a[0].strip() if a else "*"
                max_ms = int(a[1]) if len(a) > 1 and a[1].strip() else 4500
                auto_f = len(a) > 2 and a[2].strip().lower() in ("f", "press_f", "1", "true")
                targets, excludes = parse_text_filter_spec(spec, default_excludes)
                res = smart_move_loop(
                    "w", max_ms=max_ms, poll_ms=70,
                    stop_on_f=True,
                    f_targets=targets,
                    f_excludes=excludes,
                    anti_stuck=anti_stuck,
                )
                pressed_f = False
                if auto_f and res.get("stopped") in ("F_PROMPT", "F_MATCH", "F_TEXT_MATCH"):
                    time.sleep(0.08)
                    key_hold("f", 60)
                    pressed_f = True
                events.append({
                    "op": "slow_until_text", "key": "w", "targets": targets,
                    "excludes": excludes, "pressed_f": pressed_f, **res,
                })

            elif op == "open_achievements":
                key_hold("esc", 60)
                time.sleep(0.75)
                ensure_game_foreground()
                click_at(2308, 668, "left", 60)
                time.sleep(0.9)
                events.append({"op": "open_achievements", "ok": True})

            elif op == "skip":
                click_at(1940, 82, "left", 60)
                time.sleep(0.9)
                ensure_game_foreground()
                click_at(1560, 895, "left", 60)
                time.sleep(1.5)
                events.append({"op": "skip", "ok": True})

            elif op == "teleport_btn":
                click_at(2200, 1295, "left", 60)
                time.sleep(3.5)
                events.append({"op": "teleport_btn", "ok": True})

            elif op == "scroll":
                a = arg.split(",")
                delta = int(a[0])
                if len(a) >= 3 and a[1].strip() and a[2].strip():
                    sx, sy = ui_coords.ref_to_screen(int(a[1]), int(a[2]))
                    sw, sh = get_screen_size()
                    abs_x = int(round(sx * 65535.0 / max(1, sw - 1)))
                    abs_y = int(round(sy * 65535.0 / max(1, sh - 1)))
                    user32.SetCursorPos(sx, sy)
                    user32.mouse_event(MOUSEEVENTF_MOVE | 0x8000, abs_x, abs_y, 0, 0)
                    time.sleep(0.06)
                scroll_wheel(delta)
                events.append({"op": "scroll", "delta": delta})

            else:
                raise NavError(f"Unknown op: {op}")

        out: dict = {"ok": True, "events": events}
        if args.observe or args.save_observe:
            out["observe"] = run_end_observe(save_img=args.save_observe, hq=args.hq)
        print(json.dumps(out, ensure_ascii=False))
    except Exception as e:
        out = {"ok": False, "error": str(e), "events": events}
        print(json.dumps(out, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
