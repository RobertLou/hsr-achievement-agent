"""
High-FPS ROI recorder & slow-motion frame stepper for fast visual minigames
(e.g., Honkai: Star Rail 4.7 "别眨眼，会错过奇迹" card-shuffle challenge).

Works WITHOUT Administrator privileges (read-only screen capture via GDI BitBlt).

Usage:
  # Record the 4-card ROI (default preset=cards) for 10 seconds at ~60fps,
  # export 0.2x slow-motion MP4, and optionally open frame-by-frame viewer:
  python scripts/tools/slowmo_recorder.py --preset cards --duration 10 --delay 2 --view

  # Fullscreen half-res capture:
  python scripts/tools/slowmo_recorder.py --preset full --duration 8 --scale 0.5

  # Replay an existing recording frame-by-frame (A/D or Left/Right step, Space play/pause, Q quit):
  python scripts/tools/slowmo_recorder.py --replay cache/minigames/cards_slowmo.mp4
"""
import argparse
import os
import sys
import time
import cv2
import numpy as np

from win_capture import FastScreenGrabber, get_screen_size

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(os.path.dirname(SCRIPT_DIR))
DEFAULT_OUT_DIR = os.path.join(ROOT_DIR, "cache", "minigames")


def preset_region(preset: str, sw: int, sh: int) -> tuple[int, int, int, int]:
    if preset == "cards":
        # Covers the 4 floating cards + top of stage in "别眨眼，会错过奇迹"
        return (int(sw * 0.20), int(sh * 0.12), int(sw * 0.60), int(sh * 0.48))
    if preset == "full":
        return (0, 0, sw, sh)
    parts = [int(v.strip()) for v in preset.split(",")]
    if len(parts) != 4:
        raise ValueError("Custom --preset must be x,y,w,h")
    return tuple(parts)


def record_clip(region: tuple[int, int, int, int], duration: float, target_fps: float, scale: float, out_path: str, slow_factor: float):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    frames: list[tuple[float, np.ndarray]] = []
    interval = 1.0 / max(1.0, target_fps)

    with FastScreenGrabber(region) as grabber:
        t0 = time.perf_counter()
        next_t = t0
        while True:
            now = time.perf_counter()
            elapsed = now - t0
            if elapsed >= duration:
                break
            if now < next_t:
                time.sleep(max(0.0, next_t - now - 0.001))
            frame = grabber.grab()
            if scale != 1.0:
                frame = cv2.resize(frame, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            frames.append((time.perf_counter() - t0, frame))
            next_t += interval

    if not frames:
        raise RuntimeError("No frames captured")

    actual_fps = len(frames) / max(0.001, frames[-1][0])
    out_fps = max(4.0, actual_fps * slow_factor)
    h, w = frames[0][1].shape[:2]
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(out_path, fourcc, out_fps, (w, h))
    for idx, (ts, frame) in enumerate(frames):
        annotated = frame.copy()
        label = f"F{idx:03d}  t={ts:05.2f}s  ({actual_fps:.1f}fps -> {slow_factor:.2f}x)"
        cv2.rectangle(annotated, (6, 6), (430, 34), (0, 0, 0), -1)
        cv2.putText(annotated, label, (12, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (0, 255, 255), 2, cv2.LINE_AA)
        writer.write(annotated)
    writer.release()

    print(f"SAVED: {out_path} | frames={len(frames)} | capture_fps={actual_fps:.1f} | playback_fps={out_fps:.1f} ({slow_factor:.2f}x)")
    return out_path


def replay_viewer(video_path: str):
    cap = cv2.VideoCapture(video_path)
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    cap.release()
    if not frames:
        print(f"Cannot read frames from {video_path}", file=sys.stderr)
        return

    idx = 0
    playing = False
    win = "SlowMo Frame Stepper [A/D: -/+1 | J/L: -/+5 | Space: Play | Q: Quit]"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    while True:
        vis = frames[idx].copy()
        h, w = vis.shape[:2]
        bar_w = int((idx + 1) / len(frames) * w)
        cv2.rectangle(vis, (0, h - 8), (bar_w, h), (0, 220, 255), -1)
        cv2.imshow(win, vis)
        key = cv2.waitKey(45 if playing else 0) & 0xFF
        if key in (ord("q"), 27):
            break
        elif key == ord(" "):
            playing = not playing
        elif key in (ord("d"), 83):
            playing = False
            idx = min(len(frames) - 1, idx + 1)
        elif key in (ord("a"), 81):
            playing = False
            idx = max(0, idx - 1)
        elif key == ord("l"):
            playing = False
            idx = min(len(frames) - 1, idx + 5)
        elif key == ord("j"):
            playing = False
            idx = max(0, idx - 5)
        elif playing:
            idx = (idx + 1) % len(frames)
    cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preset", default="cards", help="'cards', 'full', or 'x,y,w,h'")
    parser.add_argument("--duration", type=float, default=10.0, help="Recording duration in seconds")
    parser.add_argument("--delay", type=float, default=2.0, help="Countdown delay before recording")
    parser.add_argument("--fps", type=float, default=60.0, help="Target capture FPS")
    parser.add_argument("--slow", type=float, default=0.2, help="Slow-motion factor (0.2 = 5x slower)")
    parser.add_argument("--scale", type=float, default=0.75, help="Output frame scale factor")
    parser.add_argument("--out", default="", help="Output MP4 path")
    parser.add_argument("--view", action="store_true", help="Open interactive frame stepper after recording")
    parser.add_argument("--replay", default="", help="Replay existing MP4 instead of recording")
    args = parser.parse_args()

    if args.replay:
        replay_viewer(args.replay)
        return

    sw, sh = get_screen_size()
    region = preset_region(args.preset, sw, sh)
    out_path = args.out or os.path.join(DEFAULT_OUT_DIR, f"{args.preset}_{int(time.time())}_slowmo.mp4")

    if args.delay > 0:
        print(f"Starting capture of region={region} in {args.delay:.1f}s...")
        time.sleep(args.delay)

    saved = record_clip(region, args.duration, args.fps, args.scale, out_path, args.slow)
    if args.view:
        replay_viewer(saved)


if __name__ == "__main__":
    main()
