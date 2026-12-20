"""
Visual radar & optional auto-sweeper for Honkai: Star Rail 4.7 minigame achievement:
  "全明星阵容解锁" (4045703 — touch every scrolling credit name in 瞬息欢愉 Jump时刻).

Key visual invariant verified across 3 Bilibili videos:
- The scrolling credits background is monochrome (black/white comic style).
- Untouched credit names have bright white text + dark outline (low HSV saturation).
- Touched credit names immediately ignite into vibrant neon purple/pink/cyan pills (high HSV saturation).
- The player has infinite mid-air jumps (Space = infinity), enabling free 2D hover flight.

Modes:
  --mode offline --image <path> --out <path>   : Offline detection test & visualization
  --mode radar                                 : Live read-only OpenCV radar window (NO Admin needed!)
  --mode auto                                  : Live closed-loop sweeper (Requires Admin + HSR foreground)
"""
import argparse
import ctypes
import json
import os
import sys
import time
import cv2
import numpy as np

TOOLS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from win_capture import FastScreenGrabber, get_screen_size, is_admin, is_hsr_foreground

KEYEVENTF_KEYUP = 0x0002
VK_MAP = {"a": 0x41, "d": 0x44, "space": 0x20, "shift": 0x10}


def send_key(name: str, down: bool):
    vk = VK_MAP[name]
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0) & 0xFF
    flags = 0 if down else KEYEVENTF_KEYUP
    ctypes.windll.user32.keybd_event(vk, scan, flags, 0)


def detect_credits(bgr: np.ndarray) -> dict:
    """
    Detect lit (high-saturation neon) vs unlit (bright high-contrast monochrome) credit bands
    inside the active scrolling playfield (excluding top HUD and bottom red sofa bar).
    """
    h, w = bgr.shape[:2]
    y1, y2 = int(h * 0.14), int(h * 0.72)
    x1, x2 = int(w * 0.04), int(w * 0.96)
    roi = bgr[y1:y2, x1:x2]
    rh, rw = roi.shape[:2]

    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)

    # 1. Lit credits: vibrant neon glow (purple/magenta/cyan/pink)
    lit_mask = ((hsv[:, :, 1] > 85) & (hsv[:, :, 2] > 125)).astype(np.uint8) * 255
    k_lit = cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, rw // 40), max(5, rh // 45)))
    lit_dilated = cv2.dilate(lit_mask, k_lit, iterations=2)

    lit_boxes = []
    cnts, _ = cv2.findContours(lit_dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        bx, by, bw, bh = cv2.boundingRect(c)
        if bw >= rw * 0.04 and bh >= rh * 0.03 and bh <= rh * 0.28:
            lit_boxes.append((bx + x1, by + y1, bw, bh))

    # 2. Unlit credit text: pure monochrome (S < 35) high-contrast black-outlined white text.
    # Works equally well over black OR white manga background because every glyph has adjacent
    # bright core (>165) and dark stroke (<75) with huge Sobel gradient magnitude (>210).
    low_sat = (hsv[:, :, 1] < 38).astype(np.uint8)
    k_loc = np.ones((5, 5), np.uint8)
    local_max = cv2.dilate(gray, k_loc)
    local_min = cv2.erode(gray, k_loc)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad_mag = np.hypot(gx, gy)

    text_seed = (
        low_sat
        & (local_max > 165)
        & (local_min < 75)
        & (grad_mag > 210)
    ).astype(np.uint8) * 255
    # Exclude already-lit neon regions and top-left quest HUD
    text_seed[lit_dilated > 0] = 0
    text_seed[: int(rh * 0.16), : int(rw * 0.28)] = 0

    # Group adjacent characters horizontally into credit-name bars without merging rows vertically
    kh_w = max(7, int(round(rw / 52.0)))
    k_h = cv2.getStructuringElement(cv2.MORPH_RECT, (kh_w, 2))
    grouped = cv2.morphologyEx(text_seed, cv2.MORPH_CLOSE, k_h, iterations=1)
    grouped = cv2.morphologyEx(grouped, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8), iterations=1)

    unlit_boxes = []
    cnts_u, _ = cv2.findContours(grouped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts_u:
        bx, by, bw, bh = cv2.boundingRect(c)
        aspect = bw / max(1.0, float(bh))
        if (
            bw >= rw * 0.055
            and bw <= rw * 0.34
            and bh >= rh * 0.04
            and bh <= rh * 0.19
            and aspect >= 1.8
        ):
            patch_seed = text_seed[by:by + bh, bx:bx + bw]
            density = float(np.count_nonzero(patch_seed)) / max(1, bw * bh)
            if density >= 0.22:
                cx = bx + x1 + bw // 2
                cy = by + y1 + bh // 2
                urgent = (cx < int(w * 0.52))
                unlit_boxes.append({
                    "box": [int(bx + x1), int(by + y1), int(bw), int(bh)],
                    "center": [int(cx), int(cy)],
                    "urgent": urgent,
                    "density": round(density, 3),
                })

    # Sort left-to-right (most urgent to scroll off-screen first!)
    unlit_boxes.sort(key=lambda item: item["center"][0])
    return {
        "playfield": [x1, y1, x2 - x1, y2 - y1],
        "lit_count": len(lit_boxes),
        "unlit_count": len(unlit_boxes),
        "lit_boxes": [[int(v) for v in b] for b in lit_boxes],
        "unlit": unlit_boxes,
    }


def draw_overlay(bgr: np.ndarray, det: dict) -> np.ndarray:
    vis = bgr.copy()
    px, py, pw, ph = det["playfield"]
    cv2.rectangle(vis, (px, py), (px + pw, py + ph), (120, 120, 120), 1)

    for bx, by, bw, bh in det["lit_boxes"]:
        cv2.rectangle(vis, (bx, by), (bx + bw, by + bh), (0, 210, 80), 2)

    for idx, item in enumerate(det["unlit"]):
        bx, by, bw, bh = item["box"]
        color = (0, 0, 255) if item["urgent"] else (0, 200, 255)
        thickness = 3 if item["urgent"] else 2
        cv2.rectangle(vis, (bx, by), (bx + bw, by + bh), color, thickness)
        tag = f"URGENT#{idx+1}" if item["urgent"] else f"U#{idx+1}"
        cv2.putText(vis, tag, (bx, max(16, by - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, color, 1, cv2.LINE_AA)

    urgent_n = sum(1 for u in det["unlit"] if u["urgent"])
    hud = f"LIT:{det['lit_count']}  UNLIT:{det['unlit_count']}  URGENT:{urgent_n}"
    cv2.rectangle(vis, (8, 8), (380, 36), (0, 0, 0), -1)
    cv2.putText(vis, hud, (14, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 255) if urgent_n == 0 else (0, 80, 255), 2)
    return vis


def run_radar(scale: float):
    sw, sh = get_screen_size()
    win = "Credits Unlit Radar [RED = Urgent Left-Half Unlit | Q = Quit]"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win, int(sw * scale), int(sh * scale))
    with FastScreenGrabber() as grabber:
        while True:
            frame = grabber.grab()
            small = cv2.resize(frame, (0, 0), fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            det = detect_credits(small)
            vis = draw_overlay(small, det)
            cv2.imshow(win, vis)
            if (cv2.waitKey(30) & 0xFF) in (ord("q"), 27):
                break
    cv2.destroyAllWindows()


def run_auto_sweep(duration_sec: float):
    if not is_admin():
        raise RuntimeError("ERR:NOT_ADMIN — auto mode requires running as Administrator so StarRail accepts input.")
    print("Auto-sweep standing by... waiting for 崩坏：星穹铁道 foreground. Press Ctrl+C to stop.")
    t0 = time.perf_counter()
    held_h = None
    last_space = 0.0
    sweep_phase = 0.0
    try:
        with FastScreenGrabber() as grabber:
            while time.perf_counter() - t0 < duration_sec:
                if not is_hsr_foreground():
                    if held_h:
                        send_key(held_h, False)
                        held_h = None
                    time.sleep(0.25)
                    continue

                frame = grabber.grab()
                small = cv2.resize(frame, (0, 0), fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
                det = detect_credits(small)
                sh, sw = small.shape[:2]

                # Choose target: most urgent unlit credit, else vertical sinusoidal patrol in right-center
                if det["unlit"]:
                    target = det["unlit"][0]
                    tx, ty = target["center"]
                else:
                    sweep_phase += 0.25
                    tx = int(sw * 0.62)
                    ty = int(sh * (0.42 + 0.22 * np.sin(sweep_phase)))

                # Horizontal steering toward right-center or urgent left target
                desired_h = None
                if tx < sw * 0.42:
                    desired_h = "a"
                elif tx > sw * 0.68:
                    desired_h = "d"

                if desired_h != held_h:
                    if held_h:
                        send_key(held_h, False)
                    if desired_h:
                        send_key(desired_h, True)
                    held_h = desired_h

                # Vertical PWM via infinite Space jump (higher target -> faster tap rate)
                norm_y = ty / float(sh)  # 0.15 (top) .. 0.70 (bottom)
                tap_interval = 0.09 if norm_y < 0.35 else (0.17 if norm_y < 0.52 else 0.32)
                now = time.perf_counter()
                if now - last_space >= tap_interval:
                    send_key("space", True)
                    time.sleep(0.04)
                    send_key("space", False)
                    last_space = now

                time.sleep(0.03)
    finally:
        if held_h:
            send_key(held_h, False)
        send_key("space", False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["offline", "radar", "auto"], default="radar")
    parser.add_argument("--image", default="", help="Input image path for --mode offline")
    parser.add_argument("--crop", default="", help="Optional x,y,w,h crop for --mode offline (e.g. storyboard tile)")
    parser.add_argument("--out", default="", help="Annotated output image path for --mode offline")
    parser.add_argument("--scale", type=float, default=0.45, help="Radar preview window scale")
    parser.add_argument("--duration", type=float, default=200.0, help="Max auto-sweep duration (seconds)")
    args = parser.parse_args()

    if args.mode == "offline":
        if not args.image:
            raise SystemExit("--image is required in offline mode")
        img = cv2.imdecode(np.fromfile(args.image, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise SystemExit(f"Failed to load image: {args.image}")
        if args.crop:
            cx, cy, cw, ch = [int(v) for v in args.crop.split(",")]
            img = img[cy:cy + ch, cx:cx + cw]
        det = detect_credits(img)
        if args.out:
            os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
            ext = os.path.splitext(args.out)[1] or ".jpg"
            ok, buf = cv2.imencode(ext, draw_overlay(img, det))
            if ok:
                buf.tofile(args.out)
        print(json.dumps({"lit_count": det["lit_count"], "unlit_count": det["unlit_count"], "urgent": sum(1 for u in det["unlit"] if u["urgent"]), "out": args.out}, ensure_ascii=False))
    elif args.mode == "radar":
        run_radar(args.scale)
    else:
        run_auto_sweep(args.duration)


if __name__ == "__main__":
    main()
