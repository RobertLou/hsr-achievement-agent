"""Turn-based freeze-step controller for 2D JUMP / underwater platforming stages in HSR.

Solves the fatal problem where LLM vision/thinking latency (5-10s) causes the
2D character to sink into spikes or get hit by patrolling enemies between steps:
  1. Optionally unpause (`Esc`) to resume physics (pass --resume after first step).
  2. Execute millisecond-accurate key hold/tap sequence (e.g. "d+space:80,d:450,space:80").
  3. Immediately capture & save the annotated 2560x1440 grid screenshot to
     `cache/observe/latest.jpg` BEFORE pausing (so the pause modal never blocks view!).
  4. Immediately press `Esc` (~15ms after capture) to freeze gravity & all enemies
     until the agent finishes inspecting `latest.jpg` and sends the next step!

Usage:
  # First step (game currently unpaused):
  python scripts/tools/jump2d_step.py --no-resume "space:70,wait:90,space:70,d:450"
  # Subsequent steps (game currently paused by previous step):
  python scripts/tools/jump2d_step.py --resume "d+space:80,d:500,d+space:80,d:400"
  # Just capture & pause without moving:
  python scripts/tools/jump2d_step.py --no-resume ""
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_SCRIPTS = os.path.dirname(SCRIPT_DIR)
ROOT_DIR = os.path.dirname(ROOT_SCRIPTS)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
if ROOT_SCRIPTS not in sys.path:
    sys.path.insert(0, ROOT_SCRIPTS)

from PIL import Image
import nav_ctrl
import observe as obs_mod
from win_capture import FastScreenGrabber


def parse_actions(spec: str) -> list[tuple[str, str, int]]:
    """Parse action tokens into (op, key, ms).

    Supported tokens:
      - 'd:500'        -> ('hold', 'd', 500)
      - 'space'        -> ('hold', 'space', 70)
      - 'wait:200'     -> ('wait', '', 200)
      - 'down:d'       -> ('down', 'd', 0)   # hold key continuously until 'up:d' or end
      - 'up:d'         -> ('up', 'd', 0)     # release previously held key
    """
    out: list[tuple[str, str, int]] = []
    for raw in spec.split(","):
        tok = raw.strip()
        if not tok:
            continue
        if ":" in tok:
            k, arg = tok.split(":", 1)
            kl, al = k.strip().lower(), arg.strip().lower()
            if kl in ("down", "up"):
                out.append((kl, al, 0))
            elif kl in ("wait", "sleep"):
                out.append(("wait", "", int(al)))
            else:
                out.append(("hold", kl, int(al)))
        else:
            out.append(("hold", tok.lower(), 70))
    return out


def save_grid_frame(bgr, out_path: str, hq: bool = False):
    rgb = bgr[:, :, ::-1]
    im = Image.fromarray(rgb)
    # Draw coordinate grid like observe.py UI mode so agent gets exact 2560x1440 coords
    try:
        im_grid = obs_mod.draw_ui_grid(im)
    except Exception:
        im_grid = im
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    if hq:
        im_grid.resize((1920, 1080)).save(out_path, quality=82)
    else:
        im_grid.resize((1280, 720)).save(out_path, quality=68)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("actions", nargs="?", default="", help="Comma-separated key:ms pairs, e.g. 'd+space:80,d:500'")
    ap.add_argument("--resume", action="store_true", help="Press Esc first to unpause before running actions")
    ap.add_argument("--resume-click", type=str, default=None, help="Click x,y (e.g. '1655,760') instead of Esc to unpause")
    ap.add_argument("--no-resume", action="store_true", help="Do NOT press Esc before running actions")
    ap.add_argument("--no-pause", action="store_true", help="Do NOT press Esc after capturing screenshot")
    ap.add_argument("--resume-wait-ms", type=int, default=850, help="Wait ms after unpausing")
    ap.add_argument("--hq", action="store_true")
    args = ap.parse_args()

    nav_ctrl.ensure_can_control()
    acts = parse_actions(args.actions)
    out_path = os.path.join(ROOT_DIR, "cache", "observe", "latest.jpg")

    t0 = time.time()
    did_resume = False
    if args.resume_click and not args.no_resume:
        rx, ry = (int(v.strip()) for v in args.resume_click.split(",", 1))
        nav_ctrl.click_at(rx, ry, btn="left", hold_ms=65)
        time.sleep(args.resume_wait_ms / 1000.0)
        did_resume = True
    elif args.resume and not args.no_resume:
        nav_ctrl.key_hold("esc", 70)
        time.sleep(args.resume_wait_ms / 1000.0)
        did_resume = True

    held_vks: list[list[int]] = []
    try:
        for op, k, ms in acts:
            nav_ctrl.ensure_game_foreground()
            if op == "wait":
                time.sleep(max(0, ms) / 1000.0)
            elif op == "down":
                vks = nav_ctrl.parse_combo(k)
                nav_ctrl.press_keys(vks)
                held_vks.append(vks)
            elif op == "up":
                vks = nav_ctrl.parse_combo(k)
                nav_ctrl.release_keys(vks)
                held_vks = [h for h in held_vks if h != vks]
            else:
                nav_ctrl.key_hold(k, ms)
    finally:
        for vks in reversed(held_vks):
            try:
                nav_ctrl.release_keys(vks)
            except Exception:
                pass

    # Capture IMMEDIATELY while live gameplay is visible (zero pause overlay)
    with FastScreenGrabber() as grabber:
        bgr = grabber.grab()

    # Freeze physics & enemies IMMEDIATELY after capture!
    paused_after = False
    if not args.no_pause:
        nav_ctrl.ensure_game_foreground()
        nav_ctrl.key_hold("esc", 70)
        paused_after = True

    save_grid_frame(bgr, out_path, hq=args.hq)
    print(
        json.dumps(
            {
                "ok": True,
                "resumed": did_resume,
                "actions": len(acts),
                "paused_after": paused_after,
                "elapsed_ms": int((time.time() - t0) * 1000),
                "screenshot": out_path,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
