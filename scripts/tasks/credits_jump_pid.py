"""
v6 Real-Time Visual-Servoing Unlit-Name Chaser for 4045703 「全明星阵容解锁」
(二相乐园 · 瞬息欢愉 · 最后的JUMP时刻 3-minute B&W credits scroll).

Architecture (strictly compliant: pure GDI BitBlt screen capture + local DBNet/OpenCV + Win32 input):
  - Background Radar Thread (~2.5 Hz): runs RapidOCR DBNet text-detection ONLY
    (use_det=True, use_cls=False, use_rec=False, ~400ms on 640x276 crop) across
    x in [80, 2480], y in [60, 1080], then filters boxes by HSV Saturation:
      * Unlit credit names = monochrome B&W (mean_S < 50 and p90_S < 115)
      * Already-touched names = bright blue/pink/cyan neon glow (S > 115) -> ignored!
  - Main Control Thread (30 Hz):
      * Tracks our pixel hero's bright emerald-green glow (px, py) in <1.5ms via OpenCV.
      * Predicts live scroll-compensated target coordinates (tx = cx - 190 * age_s, ty = cy).
      * Selects leftmost urgent column (tx <= min_x + 360) and nearest vertical |ty - py|
        so stacked 4-row columns are cleared in one smooth pass without zigzagging!
      * Drives A/D + Shift dash + HSR-safe 155ms Space taps directly onto every unlit name!
      * Saves a 6-col audit contact sheet (cache/observe/credits_audit.jpg) + detects
        the golden achievement banner cleanly.

Usage:
  python scripts/tasks/credits_jump_pid.py --enter-frame --duration-s 255
"""
import argparse
import json
import os
import sys
import threading
import time
import cv2
import numpy as np
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TASK_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TASK_DIR)
TOOLS_DIR = os.path.join(SCRIPTS_DIR, "tools")
for p in (SCRIPTS_DIR, TOOLS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import nav_ctrl
import observe as obs_mod
from win_capture import FastScreenGrabber, is_hsr_foreground
from rapidocr_onnxruntime import RapidOCR

VK_A = nav_ctrl.KEY_MAP["a"]
VK_D = nav_ctrl.KEY_MAP["d"]
VK_SPACE = nav_ctrl.KEY_MAP["space"]
VK_SHIFT = nav_ctrl.KEY_MAP["shift"]

# Crop region for DBNet unlit-name radar in 2560x1440 coordinates
# Start at x=260 to completely eliminate far-left exit-edge / UI bait!
CROP_X1, CROP_Y1 = 260, 60
CROP_X2, CROP_Y2 = 2440, 1020
DET_W, DET_H = 640, 272
SCALE_X = (CROP_X2 - CROP_X1) / float(DET_W)
SCALE_Y = (CROP_Y2 - CROP_Y1) / float(DET_H)


def detect_hero_xy(bgr: np.ndarray) -> tuple[int, int] | None:
    """Locate the pixel hero's bright emerald-green glow/scarf on B&W credits background."""
    small = cv2.resize(bgr, (640, 360), interpolation=cv2.INTER_NEAREST)
    roi = small[15:310, 15:625]  # y in [60, 1240], x in [60, 2500]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (52, 115, 130), (86, 255, 255))
    ys, xs = np.where(mask > 0)
    if len(xs) < 6:
        return None
    cx = int(np.median(xs) + 15) * 4
    cy = int(np.median(ys) + 15) * 4
    return cx, cy


def release_all():
    try:
        nav_ctrl.release_keys([VK_A, VK_D, VK_SPACE, VK_SHIFT])
    except Exception:
        pass


def save_audit_sheet(frames: list[tuple[float, Image.Image]], out_path: str):
    if not frames:
        return
    tw, th = 320, 180
    cols = 6
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), (15, 15, 15))
    for idx, (_ts, thumb) in enumerate(frames):
        r, c = divmod(idx, cols)
        sheet.paste(thumb, (c * tw, r * th))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    sheet.save(out_path, "JPEG", quality=68)


class UnlitNameRadar:
    """Background DBNet detector thread locating unlit monochrome credit names."""

    def __init__(self):
        self.ocr = RapidOCR()
        # Warm up ONNX session before entering credits
        dummy = np.zeros((DET_H, DET_W, 3), dtype=np.uint8)
        self.ocr(dummy, use_det=True, use_cls=False, use_rec=False)
        self._lock = threading.Lock()
        self._latest_bgr: np.ndarray | None = None
        self._latest_ts: float = 0.0
        self._targets: list[tuple[float, float, float]] = []  # (cx, cy, capture_ts)
        self._scans = 0
        self._total_boxes = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=1.5)

    def submit_frame(self, bgr: np.ndarray, ts: float):
        with self._lock:
            self._latest_bgr = bgr
            self._latest_ts = ts

    def get_targets(self) -> tuple[list[tuple[float, float, float]], int, int]:
        with self._lock:
            return list(self._targets), self._scans, self._total_boxes

    def _loop(self):
        last_seen_ts = 0.0
        while not self._stop.is_set():
            with self._lock:
                bgr = self._latest_bgr
                ts = self._latest_ts
            if bgr is None or ts <= last_seen_ts:
                time.sleep(0.02)
                continue
            last_seen_ts = ts

            crop = cv2.resize(bgr[CROP_Y1:CROP_Y2, CROP_X1:CROP_X2], (DET_W, DET_H), interpolation=cv2.INTER_AREA)
            try:
                boxes, _ = self.ocr(crop, use_det=True, use_cls=False, use_rec=False)
            except Exception:
                boxes = None

            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            found: list[tuple[float, float, float]] = []
            for item in (boxes or []):
                poly = item[0] if isinstance(item, (list, tuple)) and len(item) > 0 and isinstance(item[0], (list, np.ndarray)) else item
                xs = [p[0] for p in poly]
                ys = [p[1] for p in poly]
                bx1, bx2 = max(0, int(min(xs))), min(DET_W - 1, int(max(xs)))
                by1, by2 = max(0, int(min(ys))), min(DET_H - 1, int(max(ys)))
                if bx2 <= bx1 + 2 or by2 <= by1 + 2:
                    continue
                # Filter out giant speech-bubble blocks or tiny HUD icons
                bw_full = (bx2 - bx1) * SCALE_X
                bh_full = (by2 - by1) * SCALE_Y
                if bh_full > 135 or bw_full < 35:
                    continue
                patch_s = hsv[by1:by2 + 1, bx1:bx2 + 1, 1]
                mean_s = float(patch_s.mean())
                # Only skip genuinely neon-lit capsules (solid bright blue/pink mean_S >= 78);
                # thin rainbow rings crossing unlit names stay below mean_S 78!
                if mean_s < 78.0:
                    cx = CROP_X1 + ((bx1 + bx2) * 0.5) * SCALE_X
                    cy = CROP_Y1 + ((by1 + by2) * 0.5) * SCALE_Y
                    # Ignore top-left HUD / UID / far-edge noise
                    if cx < 140 and cy < 180:
                        continue
                    found.append((cx, cy, ts))

            with self._lock:
                self._targets = found
                self._scans += 1
                self._total_boxes += len(found)


def run_visual_servo(
    duration_s: float = 255.0,
    enter_frame: bool = False,
    audit_path: str | None = None,
) -> dict:
    nav_ctrl.ensure_can_control()
    radar = UnlitNameRadar()
    radar.start()

    grabber = FastScreenGrabber()
    t0 = time.perf_counter()
    last_space_t = 0.0
    last_shift_t = 0.0
    last_ach_t = 0.0
    last_audit_t = -99.0
    audit_frames: list[tuple[float, Image.Image]] = []
    visited: list[tuple[float, float, float]] = []  # (x, y, ts) recently touched points
    cur_h_key: int | None = None
    hero_pos: tuple[int, int] = (1280, 950)
    frames = 0
    hero_hits = 0
    ach_detected = False
    ach_info = None
    stopped = "DURATION_DONE"

    def set_horiz(key: int | None):
        nonlocal cur_h_key
        if key == cur_h_key:
            return
        if cur_h_key is not None:
            nav_ctrl.release_keys([cur_h_key])
        if key is not None:
            nav_ctrl.press_keys([key])
        cur_h_key = key

    try:
        if enter_frame:
            # Walk right & hop into the floating picture frame at (1480, 480) until the purple
            # Imaginary Tree room transitions to the monochrome B&W credits scroll!
            entered = False
            for attempt in range(2):
                nav_ctrl.press_keys([VK_D])
                try:
                    for step in range(28):
                        if not is_hsr_foreground():
                            raise nav_ctrl.NavError("ERR:NOT_FOREGROUND")
                        # After ~2.0s walking right, start jumping up into the floating frame
                        if step >= 10:
                            nav_ctrl.press_keys([VK_SPACE])
                            time.sleep(0.055)
                            nav_ctrl.release_keys([VK_SPACE])
                            time.sleep(0.145)
                        else:
                            time.sleep(0.20)
                        # Check if purple Imaginary Tree sky vanished (B&W credits started!)
                        bg_chk = cv2.resize(grabber.grab()[80:720, 200:2360], (320, 120))
                        sat_mean = float(cv2.cvtColor(bg_chk, cv2.COLOR_BGR2HSV)[:, :, 1].mean())
                        if sat_mean < 42.0:
                            entered = True
                            print(f"[enter_frame] B&W credits started (sat={sat_mean:.1f}, step={step})!", flush=True)
                            break
                finally:
                    nav_ctrl.release_keys([VK_D])
                if entered:
                    break
                # Fallback if slightly overshot past frame: hop left back toward center
                nav_ctrl.press_keys([VK_A])
                try:
                    for _ in range(10):
                        nav_ctrl.press_keys([VK_SPACE])
                        time.sleep(0.055)
                        nav_ctrl.release_keys([VK_SPACE])
                        time.sleep(0.145)
                finally:
                    nav_ctrl.release_keys([VK_A])
            time.sleep(0.5)
            t0 = time.perf_counter()

        while (time.perf_counter() - t0) < duration_s:
            if not is_hsr_foreground():
                raise nav_ctrl.NavError("ERR:NOT_FOREGROUND")

            now = time.perf_counter()
            bgr = grabber.grab()
            frames += 1

            # Feed background DBNet radar
            radar.submit_frame(bgr, now)

            # Track emerald-green hero at 30Hz
            pos = detect_hero_xy(bgr)
            if pos is not None:
                hero_pos = pos
                hero_hits += 1
            px, py = hero_pos

            # Expire old visited points (>1.6s) and record current hero spot
            visited = [(vx - 190.0 * (now - vt), vy, now) for (vx, vy, vt) in visited if (now - vt) < 1.5]

            # Build scroll-compensated unlit target list
            raw_targets, scans, _tot = radar.get_targets()
            active: list[tuple[float, float]] = []
            for cx, cy, cap_ts in raw_targets:
                age = max(0.0, now - cap_ts)
                if age > 1.8:
                    continue
                tx = cx - 195.0 * age - 30.0  # slight left lead to intercept moving name cleanly
                ty = cy
                if tx < 240 or tx > 2400 or ty < 60 or ty > 1010:
                    continue
                # Never cross the entire screen to chase a nearly-gone edge name if >500px behind us
                if tx < 380 and (px - tx) > 450:
                    continue
                # Tight true-hitbox touch-and-snap (must actually intersect the name capsule!)
                if abs(px - tx) < 72 and abs(py - ty) < 62:
                    visited.append((tx, ty, now))
                    continue
                if any(abs(tx - vx) < 78 and abs(ty - vy) < 66 for (vx, vy, _) in visited):
                    continue
                active.append((tx, ty))

            if active:
                # Choose leftmost reachable column (within 380px of leftmost active target),
                # then pick the vertically closest name so 4-row columns clear in 1 smooth sweep!
                min_x = min(t[0] for t in active)
                col_targets = [t for t in active if t[0] <= min_x + 380.0]
                tx, ty = min(col_targets, key=lambda t: abs(t[1] - py) + 0.22 * (t[0] - min_x))
            else:
                # Idle ready hover near center-right (also catches stationary 艾利欧/阿哈 at ~1490,640)
                phase = (now - t0) % 2.0
                tx = 1520.0
                ty = 260.0 if phase < 1.0 else 760.0

            # Horizontal visual-servoing control
            dx = tx - px
            if dx > 42:
                set_horiz(VK_D)
            elif dx < -42:
                set_horiz(VK_A)
            else:
                set_horiz(None)

            # Use Shift dash aggressively when snapping between columns
            if abs(dx) > 290 and (now - last_shift_t) >= 0.65:
                last_shift_t = now
                nav_ctrl.press_keys([VK_SHIFT])
                time.sleep(0.04)
                nav_ctrl.release_keys([VK_SHIFT])

            # Vertical visual-servoing control (HSR-safe 145ms Space tap cooldown!)
            if py > ty + 30 and (now - last_space_t) >= 0.145:
                last_space_t = now
                nav_ctrl.press_keys([VK_SPACE])
                time.sleep(0.045)
                nav_ctrl.release_keys([VK_SPACE])

            # Periodic achievement check + 8s audit thumbnail
            if now - last_ach_t >= 2.0:
                last_ach_t = now
                im = Image.fromarray(bgr[:, :, ::-1])
                if audit_path and (now - t0 - last_audit_t) >= 8.0 and len(audit_frames) < 36:
                    last_audit_t = now - t0
                    audit_frames.append((last_audit_t, im.resize((320, 180), Image.BILINEAR)))
                ach = obs_mod.detect_achievement_banner(im, save_dir=obs_mod.ACH_CAPTURE_DIR)
                ach_txt = str((ach or {}).get("text") or "")
                if ach and ach.get("detected") and any(k in ach_txt for k in ("全明星", "阵容", "解锁", "达成成就")):
                    ach_detected = True
                    ach_info = ach
                    stopped = "ACHIEVEMENT_DETECTED"
                    print(f"[frame {frames}] ACHIEVEMENT DETECTED: {ach}", flush=True)
                    break

            if frames % 150 == 0:
                print(
                    f"[t={now - t0:5.1f}s] hero=({px:4d},{py:4d}) targets={len(active):2d} aim=({int(tx):4d},{int(ty):4d}) radar_scans={scans}",
                    flush=True,
                )

            time.sleep(0.028)

    except nav_ctrl.NavError as e:
        stopped = f"ABORT:{e}"
    finally:
        set_horiz(None)
        release_all()
        radar.stop()
        grabber.close()
        if audit_path and audit_frames:
            try:
                save_audit_sheet(audit_frames, audit_path)
            except Exception:
                pass

    _, total_scans, total_boxes = radar.get_targets()
    return {
        "ok": stopped in ("ACHIEVEMENT_DETECTED", "DURATION_DONE"),
        "stopped": stopped,
        "frames": frames,
        "hero_hits": hero_hits,
        "radar_scans": total_scans,
        "total_unlit_boxes_seen": total_boxes,
        "elapsed_s": round(time.perf_counter() - t0, 1),
        "achievement_detected": ach_detected,
        "achievement": ach_info,
        "audit_sheet": audit_path if (audit_path and audit_frames) else None,
    }


def main():
    ap = argparse.ArgumentParser(description="v6 Real-Time DBNet Unlit-Name Visual Servoing Chaser for 4045703")
    ap.add_argument("--duration-s", type=float, default=255.0)
    ap.add_argument("--enter-frame", action="store_true", help="Auto-jump into floating frame from Imaginary Tree 2D room")
    ap.add_argument("--audit-sheet", default=os.path.join(os.path.dirname(SCRIPTS_DIR), "cache", "observe", "credits_audit.jpg"))
    args = ap.parse_args()

    res = run_visual_servo(
        duration_s=args.duration_s,
        enter_frame=args.enter_frame,
        audit_path=args.audit_sheet,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
