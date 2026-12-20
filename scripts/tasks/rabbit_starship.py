"""
Timeline controller & frame tracer for Honkai: Star Rail minigame
'Star Rail Bunny' (星轨之兔@点星船 - 地狱模式).

Safety:
  - Uses nav_ctrl.ensure_can_control() before starting and checks is_hsr_foreground()
    continuously during sleep/timeline steps.
  - Guarantees all pressed keys and mouse buttons are released in try/finally.
"""
import argparse
import ctypes
import json
import os
import sys
import time
import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_SCRIPTS = os.path.dirname(SCRIPT_DIR)
TOOLS_DIR = os.path.join(PARENT_SCRIPTS, "tools")
ROOT_DIR = os.path.dirname(PARENT_SCRIPTS)
for p in (PARENT_SCRIPTS, TOOLS_DIR, SCRIPT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import nav_ctrl
from win_capture import FastScreenGrabber, is_hsr_foreground, get_foreground_title

user32 = ctypes.windll.user32

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

OUT_DIR = os.path.join(ROOT_DIR, "cache", "observe")
_OCR = None


def get_ocr():
    global _OCR
    if _OCR is None:
        _OCR = RapidOCR()
    return _OCR


class InputGuard:
    """Tracks held keys and mouse buttons and releases them cleanly on exit."""

    def __init__(self):
        self.held_keys: set[str] = set()
        self.held_mouse: set[str] = set()

    def key_down(self, key: str):
        k = key.lower()
        if k not in self.held_keys:
            nav_ctrl.press_keys(nav_ctrl.parse_combo(k))
            self.held_keys.add(k)

    def key_up(self, key: str):
        k = key.lower()
        if k in self.held_keys:
            nav_ctrl.release_keys(nav_ctrl.parse_combo(k))
            self.held_keys.discard(k)

    def mouse_down(self, btn: str = "left"):
        b = btn.lower()
        if b not in self.held_mouse:
            flag = MOUSEEVENTF_RIGHTDOWN if b == "right" else MOUSEEVENTF_LEFTDOWN
            user32.mouse_event(flag, 0, 0, 0, 0)
            self.held_mouse.add(b)

    def mouse_up(self, btn: str = "left"):
        b = btn.lower()
        if b in self.held_mouse:
            flag = MOUSEEVENTF_RIGHTUP if b == "right" else MOUSEEVENTF_LEFTUP
            user32.mouse_event(flag, 0, 0, 0, 0)
            self.held_mouse.discard(b)

    def release_all(self):
        for b in list(self.held_mouse):
            try:
                self.mouse_up(b)
            except Exception:
                pass
        for k in list(self.held_keys):
            try:
                self.key_up(k)
            except Exception:
                pass


def safe_sleep_until(target_t: float):
    while True:
        if not is_hsr_foreground():
            raise nav_ctrl.NavError(f"ERR:NOT_FOREGROUND:{get_foreground_title()}")
        rem = target_t - time.perf_counter()
        if rem <= 0:
            break
        time.sleep(min(0.015, rem))


def build_contact_sheet(frames: list[tuple[float, str, np.ndarray]], cols: int = 4, tile_w: int = 560, tile_h: int = 315) -> np.ndarray:
    if not frames:
        return np.zeros((tile_h, tile_w, 3), dtype=np.uint8)
    rows = (len(frames) + cols - 1) // cols
    sheet = np.zeros((rows * tile_h, cols * tile_w, 3), dtype=np.uint8)
    for idx, (ts, label, bgr) in enumerate(frames):
        r, c = divmod(idx, cols)
        resized = cv2.resize(bgr, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        txt = f"#{idx} {ts:.2f}s {label}"
        cv2.rectangle(resized, (0, 0), (min(tile_w, 12 + len(txt) * 10), 26), (0, 0, 0), -1)
        cv2.putText(resized, txt, (5, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (0, 255, 255), 1, cv2.LINE_AA)
        sheet[r * tile_h:(r + 1) * tile_h, c * tile_w:(c + 1) * tile_w] = resized
    return sheet


def _find_ocr_text(grabber: FastScreenGrabber, keyword: str) -> tuple[int, int] | None:
    bgr = grabber.grab()
    h, w = bgr.shape[:2]
    small = cv2.resize(bgr, (1280, 720))
    res, _ = get_ocr()(small)
    if res:
        for box, txt, _conf in res:
            if keyword in txt.strip():
                cx = int((sum(p[0] for p in box) / 4.0) * (w / 1280.0))
                cy = int((sum(p[1] for p in box) / 4.0) * (h / 720.0))
                return (cx, cy)
    return None


def restart_from_pause(grabber: FastScreenGrabber) -> dict:
    """Ensure pause menu is open, click '重来', and wait for countdown."""
    restart_xy = _find_ocr_text(grabber, "重来")
    if restart_xy is None:
        # Open pause menu first
        nav_ctrl.key_hold("esc", 70)
        safe_sleep_until(time.perf_counter() + 0.55)
        restart_xy = _find_ocr_text(grabber, "重来")
        if restart_xy is None:
            raise RuntimeError("Could not find '重来' even after pressing Esc")

    # Click the square icon centered ~52px above the "重来" label text
    btn_x, btn_y = restart_xy[0], max(100, restart_xy[1] - 52)
    nav_ctrl.click_at(btn_x, btn_y, "left", 60)
    safe_sleep_until(time.perf_counter() + 0.45)

    # Check if a confirmation popup ("确定" / "确认") appeared, or if pause menu is still there
    confirm_xy = _find_ocr_text(grabber, "确认") or _find_ocr_text(grabber, "确定")
    if confirm_xy is not None:
        nav_ctrl.click_at(confirm_xy[0], confirm_xy[1], "left", 60)
        safe_sleep_until(time.perf_counter() + 0.45)
    elif _find_ocr_text(grabber, "已暂停") is not None:
        raise RuntimeError(f"Restart click at ({btn_x},{btn_y}) did not close pause menu")

    # Wait for 3-2-1 countdown to finish
    safe_sleep_until(time.perf_counter() + 4.0)
    return {"restarted": True, "clicked": [btn_x, btn_y], "confirm": confirm_xy}


def wait_for_timer_tick(grabber: FastScreenGrabber, opening_t0: float, guard: InputGuard) -> tuple[float, dict]:
    """Wait for 3-2-1 countdown after stomping green button, hold 'd', and return exact perf_counter when 00:00.00 starts ticking."""
    safe_sleep_until(opening_t0 + 5.38)
    guard.key_down("d")
    safe_sleep_until(opening_t0 + 5.64)
    x1, y1, x2, y2 = 960, 28, 1110, 58
    ref = grabber.grab()[y1:y2, x1:x2]
    deadline = opening_t0 + 5.82
    last_chg = 0
    while True:
        if not is_hsr_foreground():
            raise nav_ctrl.NavError(f"ERR:NOT_FOREGROUND:{get_foreground_title()}")
        now = time.perf_counter()
        if now >= deadline:
            return now, {"synced": False, "elapsed": round(now - opening_t0, 3), "last_chg": last_chg}
        cur = grabber.grab()[y1:y2, x1:x2]
        changed_px = int(np.sum(np.max(np.abs(cur.astype(np.int16) - ref.astype(np.int16)), axis=2) > 20))
        last_chg = changed_px
        if changed_px > 220:
            ref = cur
        elif changed_px >= 10:
            return now, {"synced": True, "elapsed": round(now - opening_t0, 3), "changed_px": changed_px}
        time.sleep(0.006)


def run_timeline(
    events: list[tuple[float, str, str]],
    total_dur: float,
    snap_dt: float = 0.25,
    snap_start: float = 0.0,
    do_restart: bool = True,
    pause_after: bool = True,
    sync_timer: bool = False,
):
    """
    events: list of (t_sec, op, key_or_btn)
      op in {'kd', 'ku', 'tap', 'md', 'mu', 'mclick'}
    If sync_timer=True, runs opening (stomp green button) first, waits for 00:00.00 tick (t_go),
    then executes `events` relative to t_go (with 'd' already held!).
    """
    nav_ctrl.ensure_can_control()
    guard = InputGuard()
    frames: list[tuple[float, str, np.ndarray]] = []
    os.makedirs(OUT_DIR, exist_ok=True)
    restart_info = None

    # Expand tap/mclick into down/up events
    expanded: list[tuple[float, str, str]] = []
    for t_s, op, arg in events:
        if op == "tap":
            expanded.append((t_s, "kd", arg))
            expanded.append((t_s + 0.06, "ku", arg))
        elif op == "mclick":
            expanded.append((t_s, "md", arg))
            expanded.append((t_s + 0.06, "mu", arg))
        else:
            expanded.append((t_s, op, arg))

    # Schedule snapshots
    snap_times = []
    t_cur = snap_start
    while t_cur <= total_dur + 1e-6:
        snap_times.append((t_cur, "snap", ""))
        t_cur += snap_dt

    schedule = sorted(expanded + snap_times, key=lambda x: (x[0], 0 if x[1] != "snap" else 1))

    try:
        with FastScreenGrabber() as grabber:
            if do_restart:
                restart_info = restart_from_pause(grabber)

            sync_info = None
            if sync_timer:
                op_t0 = time.perf_counter()
                guard.key_down("d")
                safe_sleep_until(op_t0 + 0.05)
                guard.key_down("space")
                safe_sleep_until(op_t0 + 0.11)
                guard.key_up("space")
                safe_sleep_until(op_t0 + 0.77)
                guard.key_up("d")
                t0, sync_info = wait_for_timer_tick(grabber, op_t0, guard)
                last_action = "t_go+d"
            else:
                t0 = time.perf_counter()
                last_action = "init"

            for t_s, op, arg in schedule:
                safe_sleep_until(t0 + t_s)
                if op == "kd":
                    guard.key_down(arg)
                    last_action = f"+{arg}"
                elif op == "ku":
                    guard.key_up(arg)
                    last_action = f"-{arg}"
                elif op == "md":
                    guard.mouse_down(arg)
                    last_action = f"+m_{arg}"
                elif op == "mu":
                    guard.mouse_up(arg)
                    last_action = f"-m_{arg}"
                elif op == "snap":
                    frames.append((time.perf_counter() - t0, last_action, grabber.grab()))
                    last_action = ""

            guard.release_all()
            if pause_after:
                for _ in range(4):
                    if _find_ocr_text(grabber, "已暂停") is not None:
                        break
                    nav_ctrl.key_hold("esc", 70)
                    safe_sleep_until(time.perf_counter() + 0.55)
    finally:
        guard.release_all()

    out_path = os.path.join(OUT_DIR, "rabbit_trace.jpg")
    sheet = build_contact_sheet(frames, cols=4, tile_w=560, tile_h=315)
    cv2.imwrite(out_path, sheet, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    print(json.dumps({"ok": True, "restart": restart_info, "sync": sync_info, "frames": len(frames), "trace": out_path}, ensure_ascii=False))


def get_segment_events(seg: str) -> tuple[list[tuple[float, str, str]], float, float, float, bool]:
    if seg == "seg1":
        opening = [
            (0.00, "kd", "d"),
            (0.05, "tap", "space"),
            (0.77, "ku", "d"),
        ]
        return opening, 0.0, 4.50, 0.30, False
    if seg == "seg2":
        # Events relative to t_go (00:00.00 tick, 'd' already held; t_sync≈5.56s verified)
        # Note: 0.39/0.77/1.09 cleared pillar 1 & ghost cleanly (#15); 0.35 clipped pillar 1 (#18).
        # Shifted +0.11s to 0.50/0.88/1.20 for reliable clearance; 2.34/2.48 clears slime & pillar 2.
        events = [
            (0.50, "tap", "space"),
            (0.88, "tap", "space"),
            (1.20, "tap", "space"),
            (2.33, "tap", "space"),
            (2.52, "tap", "space"),
        ]
        return events, 2.20, 6.20, 0.25, True
    raise ValueError(f"Unknown segment: {seg}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seg", default="seg2")
    ap.add_argument("--no-restart", action="store_true")
    ap.add_argument("--no-pause", action="store_true")
    ap.add_argument("--snap-start", type=float, default=None)
    ap.add_argument("--dur", type=float, default=None)
    ap.add_argument("--snap-dt", type=float, default=None)
    args = ap.parse_args()
    events, snap_start, dur, snap_dt, sync_timer = get_segment_events(args.seg)
    if args.snap_start is not None:
        snap_start = args.snap_start
    if args.dur is not None:
        dur = args.dur
    if args.snap_dt is not None:
        snap_dt = args.snap_dt
    run_timeline(
        events,
        dur,
        snap_dt=snap_dt,
        snap_start=snap_start,
        do_restart=not args.no_restart,
        pause_after=not args.no_pause,
        sync_timer=sync_timer,
    )


if __name__ == "__main__":
    main()
