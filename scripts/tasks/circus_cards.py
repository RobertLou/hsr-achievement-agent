"""Automation helper for Point Star Ship 4-lever Circus Card Stage (4045719 别眨眼，会错过奇迹).

Phases:
  --phase normal-to-secret :
      Play/win Normal Mode (standing at Lever 4), then jump right over the purple cube
      to reach and pull the secret green lever to trigger Super Hard Mode.
  --phase super-hard :
      In Super Hard Mode, stand at one bottom lever and pull it each round until
      achievement banner (4045719) or Queen card win is detected.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import numpy as np
from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(SCRIPT_DIR)
ROOT_DIR = os.path.dirname(SCRIPTS_DIR)
for p in (SCRIPTS_DIR, os.path.join(SCRIPTS_DIR, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import nav_ctrl
import observe as obs_mod
from win_capture import FastScreenGrabber, is_hsr_foreground

# Card bounding boxes in zoomed-in card view (2560x1440)
ZOOM_CARDS = [
    (500, 420, 680, 730),
    (825, 420, 1005, 730),
    (1150, 420, 1330, 730),
    (1475, 420, 1655, 730),
]

# Card bounding boxes in unzoomed / Super Hard view (Frame #11/#12 of guide)
# In Super Hard Mode, cards sit higher/wider; we also scan a broad upper-middle band.
SH_BOTTOM_CARDS = [
    (420, 310, 560, 590),
    (690, 310, 830, 590),
    (960, 310, 1100, 590),
    (1225, 310, 1375, 590),
]


def must_fg():
    if not is_hsr_foreground():
        raise RuntimeError("ERR:NOT_FOREGROUND")


def grab_rgb(grabber: FastScreenGrabber) -> Image.Image:
    bgr = grabber.grab()
    return Image.fromarray(bgr[:, :, ::-1])


def classify_card_box(arr: np.ndarray, box: tuple[int, int, int, int]) -> dict:
    x1, y1, x2, y2 = box
    crop = arr[y1:y2, x1:x2]
    r = crop[:, :, 0].astype(np.int16)
    g = crop[:, :, 1].astype(np.int16)
    b = crop[:, :, 2].astype(np.int16)

    total = float(crop.shape[0] * crop.shape[1])
    blue_back = float(np.sum((b > 150) & (r < 90))) / total
    red_px = float(np.sum((r > 130) & (g < 65) & (b < 85))) / total
    white_pink = float(np.sum((r > 195) & (g > 165) & (b > 165))) / total

    # Rim (outer 14px) red border ratio: Queen card has a solid dark-red border
    rim = np.zeros((crop.shape[0], crop.shape[1]), dtype=bool)
    rim[:14, :] = True
    rim[-14:, :] = True
    rim[:, :14] = True
    rim[:, -14:] = True
    rim_red = float(np.sum(rim & (r > 125) & (g < 65) & (b < 80))) / float(np.sum(rim))
    rim_blue = float(np.sum(rim & (b > 145) & (r < 95))) / float(np.sum(rim))

    is_queen = (rim_red > 0.35) and (rim_blue < 0.08) and (blue_back < 0.08) and (white_pink > 0.20)
    is_revealed = blue_back < 0.12
    return {
        "is_queen": bool(is_queen),
        "is_revealed": bool(is_revealed),
        "rim_red": round(rim_red, 3),
        "rim_blue": round(rim_blue, 3),
        "blue_back": round(blue_back, 3),
        "white_pink": round(white_pink, 3),
    }


def save_latest(im: Image.Image, f_has: bool, f_ratio: float, f_text: str | None = None):
    out_path = obs_mod.DEFAULT_OUT
    obs_mod.build_composite(im, -1.0, 0.0, f_has, f_ratio, out_path, hq=False, f_text=f_text)


def detect_2d_f_prompt(im: Image.Image) -> tuple[bool, float]:
    """Detect the 2D JUMP [F] 交互 prompt (dark pill bar at y~715..765)."""
    arr = np.array(im)
    # Also allow standard 3D detector as fallback
    std_has, std_ratio = obs_mod.detect_f_prompt(im)
    if std_has:
        return True, std_ratio
    bar = arr[715:765, 1525:1850]
    txt = arr[715:765, 1540:1700]
    dark_frac = float((bar.max(axis=2) < 60).mean())
    txt_frac = float((txt.min(axis=2) > 190).mean())
    has_2d = (dark_frac >= 0.65) and (txt_frac >= 0.10)
    return bool(has_2d), round(txt_frac, 3)


def wait_for_f(grabber: FastScreenGrabber, timeout_s: float = 15.0, poll_s: float = 0.3) -> tuple[bool, float, Image.Image]:
    deadline = time.time() + timeout_s
    last_im = None
    last_ratio = 0.0
    while time.time() < deadline:
        must_fg()
        im = grab_rgb(grabber)
        has_f, ratio = detect_2d_f_prompt(im)
        last_im, last_ratio = im, ratio
        if has_f:
            return True, ratio, im
        time.sleep(poll_s)
    return False, last_ratio, last_im


def detect_any_queen(im: Image.Image, boxes: list[tuple[int, int, int, int]]) -> list[dict]:
    arr = np.array(im)
    return [classify_card_box(arr, b) for b in boxes]


def run_normal_to_secret(grabber: FastScreenGrabber, max_rounds: int = 12) -> dict:
    log = []
    won_normal = False

    for rnd in range(1, max_rounds + 1):
        must_fg()
        has_f, ratio, im = wait_for_f(grabber, timeout_s=15.0, poll_s=0.3)
        if not has_f:
            # Maybe already in idle or shuffle stalled; check achievement banner & save
            save_latest(im, has_f, ratio)
            log.append({"round": rnd, "event": "timeout_waiting_f"})
            break

        # Press F to submit guess (Lever 4)
        nav_ctrl.key_hold("f", 80)
        cards = None
        ach = None
        for dt in (0.6, 0.5, 0.5, 0.5):
            time.sleep(dt)
            must_fg()
            im_rev = grab_rgb(grabber)
            c_try = detect_any_queen(im_rev, ZOOM_CARDS)
            a_try = obs_mod.detect_achievement_banner(im_rev, auto_save=True, force_ocr=False)
            if a_try and a_try.get("detected"):
                ach = a_try
            if all(c["is_revealed"] for c in c_try):
                cards = c_try
                break
        if cards is None:
            cards = c_try
        log.append({"round": rnd, "card4": cards[3], "all_revealed": all(c["is_revealed"] for c in cards), "ach": ach})

        if cards[3]["is_queen"] or ach:
            won_normal = True
            time.sleep(3.5)
            break

        # Wait for round end / reset
        time.sleep(2.2)
        must_fg()
        im_post = grab_rgb(grabber)
        has_f2, _ = obs_mod.detect_f_prompt(im_post)
        if has_f2:
            # Returned to idle -> pull lever to start next round
            nav_ctrl.key_hold("f", 80)
            time.sleep(1.5)

    # Now jump right over the purple cube onto the grey pillar / right side
    must_fg()
    im_now = grab_rgb(grabber)
    has_f_now, ratio_now = obs_mod.detect_f_prompt(im_now)
    # Jump right over purple cube
    d_vks = nav_ctrl.parse_combo("d")
    nav_ctrl.press_keys(d_vks)
    try:
        nav_ctrl.key_hold("space", 250)
        time.sleep(0.28)
    finally:
        nav_ctrl.release_keys(d_vks)
    time.sleep(0.8)

    must_fg()
    im_land = grab_rgb(grabber)
    has_f_land, ratio_land = obs_mod.detect_f_prompt(im_land)
    f_text = obs_mod.ocr_f_prompt_text(im_land) if has_f_land else None
    save_latest(im_land, has_f_land, ratio_land, f_text=f_text)

    triggered_secret = False
    if has_f_land:
        nav_ctrl.key_hold("f", 80)
        triggered_secret = True
        time.sleep(2.5)
        must_fg()
        im_sh = grab_rgb(grabber)
        f_sh, r_sh = obs_mod.detect_f_prompt(im_sh)
        save_latest(im_sh, f_sh, r_sh)

    return {
        "ok": True,
        "phase": "normal-to-secret",
        "won_normal": won_normal,
        "landed_has_f": has_f_land,
        "landed_f_text": f_text,
        "triggered_secret": triggered_secret,
        "rounds": log,
    }


def run_super_hard(grabber: FastScreenGrabber, max_rounds: int = 24) -> dict:
    log = []
    won = False
    ach_unlocked = None
    direction = "a"  # sweep left across unpulled levers first, reverse to "d" on wall

    for rnd in range(1, max_rounds + 1):
        must_fg()
        im = grab_rgb(grabber)
        has_f, ratio = detect_2d_f_prompt(im)

        # Walk in current sweep direction until an unpulled lever [F] prompt appears
        if not has_f:
            for step_walk in range(36):
                nav_ctrl.key_hold(direction, 120)
                time.sleep(0.18)
                must_fg()
                im = grab_rgb(grabber)
                has_f, ratio = detect_2d_f_prompt(im)
                if has_f:
                    break
            if not has_f:
                direction = "d" if direction == "a" else "a"
                for step_walk in range(44):
                    nav_ctrl.key_hold(direction, 120)
                    time.sleep(0.18)
                    must_fg()
                    im = grab_rgb(grabber)
                    has_f, ratio = detect_2d_f_prompt(im)
                    if has_f:
                        break

        if not has_f:
            ach = obs_mod.detect_achievement_banner(im, auto_save=True, force_ocr=True)
            save_latest(im, has_f, ratio)
            if ach and ach.get("detected"):
                ach_unlocked = ach
                won = True
                break
            log.append({"round": rnd, "event": "timeout_waiting_f"})
            break

        # Pull lever
        nav_ctrl.key_hold("f", 80)

        # Poll for 4.8s to catch card reveal (Queen) & achievement banner
        best_ach = None
        any_queen = False
        win_im = None
        for step_i in range(12):
            time.sleep(0.4)
            must_fg()
            im_r = grab_rgb(grabber)
            ach = obs_mod.detect_achievement_banner(
                im_r, auto_save=True, force_ocr=(step_i in (4, 7, 10, 11))
            )
            if ach and ach.get("detected"):
                best_ach = ach
                win_im = im_r
                break
            sh_res = detect_any_queen(im_r, SH_BOTTOM_CARDS)
            zm_res = detect_any_queen(im_r, ZOOM_CARDS)
            if any(c["is_queen"] for c in sh_res) or any(c["is_queen"] for c in zm_res):
                any_queen = True
                win_im = im_r

        if best_ach or any_queen:
            ach_unlocked = best_ach
            won = True
            save_latest(win_im if win_im is not None else im_r, False, 0.0)
            log.append({"round": rnd, "ach": best_ach, "queen": any_queen, "won": True})
            break

        log.append({"round": rnd, "won": False})
        # Step slightly away in sweep direction so we don't re-check the same spot
        nav_ctrl.key_hold(direction, 120)
        time.sleep(0.3)

    if not won:
        im_end = grab_rgb(grabber)
        has_fe, ratioe = detect_2d_f_prompt(im_end)
        save_latest(im_end, has_fe, ratioe)

    return {
        "ok": True,
        "phase": "super-hard",
        "won": won,
        "achievement_banner": ach_unlocked,
        "attempts": len(log),
        "rounds": log,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["normal-to-secret", "super-hard", "all"], required=True)
    parser.add_argument("--max-rounds", type=int, default=16)
    args = parser.parse_args()

    must_fg()
    grabber = FastScreenGrabber()
    try:
        if args.phase == "normal-to-secret":
            res = run_normal_to_secret(grabber, max_rounds=args.max_rounds)
        elif args.phase == "super-hard":
            res = run_super_hard(grabber, max_rounds=args.max_rounds)
        else:
            r1 = run_normal_to_secret(grabber, max_rounds=12)
            r2 = None
            if r1.get("triggered_secret"):
                r2 = run_super_hard(grabber, max_rounds=args.max_rounds)
            res = {"ok": True, "phase": "all", "normal_to_secret": r1, "super_hard": r2}
        print(json.dumps(res, ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
