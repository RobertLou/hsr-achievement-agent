"""
3D Cycrane (机巧鸟) Precision Flight Controller with 50ms F-Prompt Auto-Brake.

Designed for 3D flight achievements:
  - 4053417 囚室巡访 (Shackling Prison -1F: fly close to 3 glowing high cells -> [F] 回访)
  - 4043402 隐秘的角落 (Shackling Prison -1F: descend to switch pillar -> [F] 调查 -> fly through hole)
  - 4053517 行于黑暗，侍奉光明 (Skysplitter 1F: climb to upper beam smoke -> [F] 调查 Moze)

Key capability:
  - Polls the 78-point F-prompt template at ~20Hz (50ms) during ANY horizontal or
    vertical flight move (w/a/s/d/up=space/down=ctrl/shift) and IMMEDIATELY releases
    all movement keys within 50ms the instant an [F] prompt appears, preventing
    overshooting glowing prison windows, switch pillars, or Moze's smoke spot!
  - Optionally filters by target OCR text (--target / exclude:) and saves a compact
    observation image (--save-observe) at the end of the sequence.

Usage:
  python scripts/tools/bird_pilot.py climb:1500 fly_until_f:w,4000 --save-observe
  python scripts/tools/bird_pilot.py turn_deg:90 fly_until_f:w+space,5000 --target 回访 --save-observe
  python scripts/tools/bird_pilot.py descend:1200 fly_until_f:w,3000 --save-observe
  python scripts/tools/bird_pilot.py fly:w,1500 --no-brake --save-observe
"""
import argparse
import json
import os
import sys
import time
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TOOLS_DIR)
for p in (SCRIPTS_DIR, TOOLS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import nav_ctrl
import observe as obs_mod
from win_capture import FastScreenGrabber, get_screen_size, is_hsr_foreground

# Cycrane 3D flight vertical controls on PC (verified live 2026-12-21):
#   Right Mouse Button (RMB) = 上升 (Ascend / climb / up)
#   Left Mouse Button  (LMB) = 下降 (Descend / dive / down)
MOUSE_UP_ALIASES = {"up", "climb", "ascend", "rmb"}
MOUSE_DOWN_ALIASES = {"down", "descend", "dive", "lmb"}


def resolve_combo(combo: str) -> tuple[list[int], str | None]:
    """Return (keyboard_vks, mouse_btn) where mouse_btn is 'right' (ascend), 'left' (descend), or None."""
    vks: list[int] = []
    mouse_btn: str | None = None
    for raw in combo.split("+"):
        k = raw.strip().lower()
        if not k:
            continue
        if k in MOUSE_UP_ALIASES:
            mouse_btn = "right"
        elif k in MOUSE_DOWN_ALIASES:
            mouse_btn = "left"
        else:
            if k not in nav_ctrl.KEY_MAP:
                raise ValueError(f"Unknown flight key: {raw}")
            vks.append(nav_ctrl.KEY_MAP[k])
    return vks, mouse_btn


def _press_inputs(vks: list[int], mouse_btn: str | None):
    if vks:
        nav_ctrl.press_keys(vks)
    if mouse_btn == "right":
        nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
    elif mouse_btn == "left":
        nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)


def _release_inputs(vks: list[int], mouse_btn: str | None):
    if mouse_btn == "right":
        nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
    elif mouse_btn == "left":
        nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    if vks:
        nav_ctrl.release_keys(vks)


def fast_f_match(bgr, tpl: dict) -> float:
    if tpl is None:
        return 0.0
    hits = 0
    pts = tpl["points"]
    tol = tpl["tol"]
    for px, py, r, g, b in pts:
        pb, pg, pr = int(bgr[py, px, 0]), int(bgr[py, px, 1]), int(bgr[py, px, 2])
        if abs(pr - r) <= tol and abs(pg - g) <= tol and abs(pb - b) <= tol:
            hits += 1
    return hits / max(1, len(pts))


def fly_with_brake(
    grabber: FastScreenGrabber,
    f_tpl: dict | None,
    combo: str,
    max_ms: int,
    brake_on_f: bool = True,
    target_kw: str | None = None,
    exclude_kws: list[str] | None = None,
) -> dict:
    vks, mouse_btn = resolve_combo(combo)
    t0 = time.perf_counter()
    braked = False
    f_text = None
    max_ratio = 0.0
    excl = [e for e in (exclude_kws or []) if e]

    nav_ctrl.ensure_can_control()
    _press_inputs(vks, mouse_btn)
    try:
        while True:
            if not is_hsr_foreground():
                raise nav_ctrl.NavError("ERR:NOT_FOREGROUND")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if elapsed_ms >= max_ms:
                break

            if brake_on_f and f_tpl is not None:
                bgr = grabber.grab()
                ratio = fast_f_match(bgr, f_tpl)
                if ratio > max_ratio:
                    max_ratio = ratio
                if ratio >= f_tpl["threshold"]:
                    # Instant 50ms brake!
                    _release_inputs(vks, mouse_btn)
                    time.sleep(0.06)
                    if target_kw or excl:
                        im = Image.fromarray(bgr[:, :, ::-1])
                        txt = obs_mod.ocr_f_prompt_text(im) or ""
                        f_text = txt
                        if any(ex in txt for ex in excl):
                            # Excluded prompt — resume flying
                            _press_inputs(vks, mouse_btn)
                            time.sleep(0.18)
                            continue
                        if target_kw and target_kw != "*" and target_kw not in txt:
                            _press_inputs(vks, mouse_btn)
                            time.sleep(0.15)
                            continue
                    braked = True
                    break

            time.sleep(0.045)
    finally:
        _release_inputs(vks, mouse_btn)

    return {
        "op": "fly",
        "combo": combo,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        "braked_on_f": braked,
        "f_text": f_text,
        "max_f_ratio": round(max_ratio, 3),
    }


def main():
    ap = argparse.ArgumentParser(description="3D Cycrane flight controller with 50ms F-prompt auto-brake")
    ap.add_argument("ops", nargs="+", help="Ops: climb:<ms> (RMB), descend:<ms> (LMB), fly:<combo>,<ms>, fly_until_f:<combo>,<ms>, turn_deg:<deg>, pitch:<dy_px>, key:<k>, sleep:<ms>")
    ap.add_argument("--target", default=None, help="Optional OCR keyword filter for F-brake (e.g. 回访, 调查)")
    ap.add_argument("--exclude", default="", help="Comma-separated OCR keywords to ignore on F-brake")
    ap.add_argument("--no-brake", action="store_true", help="Disable F-prompt auto-brake for fly: ops")
    ap.add_argument("--save-observe", action="store_true", help="Save compact latest.jpg observation after ops")
    args = ap.parse_args()

    nav_ctrl.ensure_can_control()
    sw, sh = get_screen_size()
    f_tpl = nav_ctrl.load_f_template(sw, sh)
    px_per_deg, turn_step_px = nav_ctrl.load_calibration()
    exclude_kws = [x.strip() for x in args.exclude.split(",") if x.strip()]

    events = []
    grabber = FastScreenGrabber()
    try:
        for raw in args.ops:
            if ":" in raw:
                cmd, val = raw.split(":", 1)
            else:
                cmd, val = raw, ""
            cmd = cmd.strip().lower()

            if cmd in ("climb", "ascend", "up"):
                ms = int(val)
                ev = fly_with_brake(grabber, f_tpl, "up", ms, brake_on_f=not args.no_brake, target_kw=args.target, exclude_kws=exclude_kws)
                events.append(ev)
                if ev["braked_on_f"]:
                    break
            elif cmd in ("descend", "dive", "down"):
                ms = int(val)
                ev = fly_with_brake(grabber, f_tpl, "down", ms, brake_on_f=not args.no_brake, target_kw=args.target, exclude_kws=exclude_kws)
                events.append(ev)
                if ev["braked_on_f"]:
                    break
            elif cmd in ("fly", "fly_until_f"):
                parts = val.split(",")
                combo = parts[0].strip()
                ms = int(parts[1]) if len(parts) > 1 else 2500
                brake = True if cmd == "fly_until_f" else (not args.no_brake)
                ev = fly_with_brake(grabber, f_tpl, combo, ms, brake_on_f=brake, target_kw=args.target, exclude_kws=exclude_kws)
                events.append(ev)
                if ev["braked_on_f"]:
                    break
            elif cmd == "turn_deg":
                deg = float(val)
                dx = int(round(deg * px_per_deg))
                nav_ctrl.turn_pixels(dx, 0, turn_step_px=turn_step_px)
                events.append({"op": "turn_deg", "deg": deg, "dx": dx})
            elif cmd == "pitch":
                dy = int(val)
                nav_ctrl.turn_pixels(0, dy, turn_step_px=turn_step_px)
                events.append({"op": "pitch", "dy": dy})
            elif cmd == "key":
                parts = val.split(",")
                k = parts[0].strip()
                ms = int(parts[1]) if len(parts) > 1 else 80
                nav_ctrl.ensure_can_control()
                nav_ctrl.key_hold(k, ms)
                events.append({"op": "key", "key": k, "ms": ms})
            elif cmd == "sleep":
                ms = int(val)
                time.sleep(ms / 1000.0)
                events.append({"op": "sleep", "ms": ms})
            else:
                raise ValueError(f"Unknown bird_pilot op: {raw}")

        # End-of-sequence observation
        bgr = grabber.grab()
        im = Image.fromarray(bgr[:, :, ::-1])
        has_f, ratio = obs_mod.detect_f_prompt(im)
        f_txt = obs_mod.ocr_f_prompt_text(im) if has_f else None
        hdg, iou = obs_mod.detect_minimap_heading(im)
        ach = obs_mod.detect_achievement_banner(im, save_dir=obs_mod.ACH_CAPTURE_DIR)
        out_path = None
        if args.save_observe:
            obs_mod.build_composite(im, hdg, iou, has_f, ratio, obs_mod.DEFAULT_OUT, f_text=f_txt)
            out_path = obs_mod.DEFAULT_OUT

        print(json.dumps({
            "ok": True,
            "events": events,
            "observe": {
                "heading_deg": round(hdg, 1),
                "heading_iou": round(iou, 2),
                "has_f_prompt": has_f,
                "f_match_ratio": round(ratio, 3),
                "f_text": f_txt,
                "achievement_banner": ach,
                "composite": out_path,
            },
        }, ensure_ascii=False), flush=True)
        return 0
    finally:
        grabber.close()


if __name__ == "__main__":
    sys.exit(main())
