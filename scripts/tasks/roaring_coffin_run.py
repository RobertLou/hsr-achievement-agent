"""Local low-latency combat controller for achievement 4073405 (Roaring Coffin).

Handles clearing any remaining right add, then stalling safely with
non-attack skills (Yukong/Robin E, detected via active card lift OR '辅助' OCR)
and basic attacks (Seele/Hannya Q) while monitoring boss HP (>35% safety cutoff)
and achievement unlock banner.
"""
import json
import os
import sys
import time
import cv2
import numpy as np
from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
TOOLS_DIR = os.path.join(SCRIPT_DIR, "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import nav_ctrl
import observe as obs_mod
from win_capture import FastScreenGrabber


def count_hp_red(im: Image.Image, box: tuple[int, int, int, int]) -> int:
    w, h = im.size
    sx, sy = w / 2560.0, h / 1440.0
    x1, y1, x2, y2 = [int(round(v * (sx if i % 2 == 0 else sy))) for i, v in enumerate(box)]
    patch = np.array(im.crop((x1, y1, x2, y2)), dtype=np.int16)
    if patch.size == 0:
        return 0
    r, g, b = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    mask = (r > 170) & (g < 75) & (b < 75) & ((r - g) > 100)
    return int(mask.sum())


def detect_lifted_slot(im: Image.Image) -> int | None:
    """Detect currently acting slot 1..4 by comparing card HP bar Y lift."""
    w, h = im.size
    sx, sy = w / 2560.0, h / 1440.0
    arr = np.array(im)
    ys = []
    for s in range(4):
        x1 = int((145 + s * 305) * sx)
        x2 = int((405 + s * 305) * sx)
        y1 = int(1220 * sy)
        y2 = int(1335 * sy)
        roi = arr[y1:y2, x1:x2]
        if roi.size == 0:
            ys.append(None)
            continue
        r = roi[:, :, 0].astype(np.int16)
        g = roi[:, :, 1].astype(np.int16)
        b = roi[:, :, 2].astype(np.int16)
        hp_mask = ((g > 135) & ((g - r) > 28)) | ((b > 170) & (g > 165) & (r < 155))
        valid_rows = np.where(hp_mask.sum(axis=1) >= max(8, int(35 * sx)))[0]
        ys.append(float(np.median(valid_rows) + y1) / sy if len(valid_rows) >= 2 else None)
    valid = [(i + 1, y) for i, y in enumerate(ys) if y is not None]
    if len(valid) < 2:
        return None
    rest_y = float(np.percentile([y for _, y in valid], 75))
    min_slot, min_y = min(valid, key=lambda kv: kv[1])
    if rest_y - min_y >= 15.0:
        return min_slot
    return None


def ocr_skill_tag(im: Image.Image) -> str:
    """Read skill button label near bottom-right (e.g. '辅助' vs '单攻')."""
    try:
        ocr = obs_mod._get_ocr()
        w, h = im.size
        sx, sy = w / 2560.0, h / 1440.0
        crop = im.crop((int(2280 * sx), int(1120 * sy), int(2500 * sx), int(1270 * sy)))
        res, _ = ocr(np.array(crop))
        if not res:
            return ""
        return "".join(item[1].strip() for item in res if len(item) >= 2)
    except Exception:
        return ""


def main():
    nav_ctrl.ensure_can_control()
    timeout_s = float(sys.argv[1]) if len(sys.argv) > 1 else 95.0
    t0 = time.time()
    last_action_t = 0.0
    boss_init_red = None
    low_boss_streak = 0
    not_combat_streak = 0
    turn_log = []
    reason = "TIMEOUT"
    ach_info = None

    with FastScreenGrabber() as grabber:
        while time.time() - t0 < timeout_s:
            nav_ctrl.ensure_game_foreground()
            bgr = grabber.grab()
            im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))

            ach = obs_mod.detect_achievement_banner(im, auto_save=True, force_ocr=False)
            if ach.get("detected"):
                ach_info = ach
                reason = "ACHIEVEMENT_DETECTED"
                time.sleep(0.35)
                nav_ctrl.key_hold("esc", 70)
                time.sleep(0.8)
                break

            cs = obs_mod.detect_combat_state(im, heading_iou=0.0, ocr_sp=True)
            if not cs.get("in_combat"):
                not_combat_streak += 1
                if not_combat_streak >= 8:
                    reason = "LEFT_COMBAT"
                    break
                time.sleep(0.25)
                continue
            not_combat_streak = 0

            if cs.get("our_turn") and (time.time() - last_action_t >= 1.35):
                slot = cs.get("active_slot") or detect_lifted_slot(im)
                sp = cs.get("sp_count")
                skill_tag = ocr_skill_tag(im)
                is_support_e = ("辅助" in skill_tag) or ("强化" in skill_tag) or (slot in (1, 4))

                right_red = count_hp_red(im, (2050, 480, 2530, 720))
                right_alive = right_red > 80
                boss_red = count_hp_red(im, (1100, 240, 1950, 480))
                if not right_alive:
                    if boss_init_red is None and boss_red > 150:
                        boss_init_red = boss_red
                    if boss_init_red and boss_red > 0 and boss_red < boss_init_red * 0.35:
                        low_boss_streak += 1
                        if low_boss_streak >= 2:
                            reason = "BOSS_HP_LOW_SAFETY_STOP"
                            nav_ctrl.key_hold("esc", 70)
                            time.sleep(0.8)
                            break
                    else:
                        low_boss_streak = 0

                act = "q_default"
                if right_alive and slot in (2, 3):
                    nav_ctrl.click_at(2350, 730, "left", 60)
                    time.sleep(0.18)
                    if slot == 2 and (sp is None or sp >= 1):
                        nav_ctrl.key_hold("e", 70)
                        time.sleep(0.25)
                        nav_ctrl.key_hold("e", 70)
                        act = "seele_e_right_add"
                    else:
                        nav_ctrl.key_hold("q", 70)
                        act = f"slot{slot}_q_right_add"
                elif is_support_e and (sp is None or sp >= 1):
                    nav_ctrl.key_hold("e", 70)
                    time.sleep(0.25)
                    nav_ctrl.key_hold("e", 70)
                    act = f"slot{slot}_e_safe({skill_tag})"
                else:
                    nav_ctrl.key_hold("q", 70)
                    act = f"slot{slot}_q_safe({skill_tag})"

                turn_log.append({
                    "t": round(time.time() - t0, 1),
                    "slot": slot,
                    "sp": sp,
                    "tag": skill_tag,
                    "right_red": right_red,
                    "boss_red": boss_red,
                    "hp_bars": cs.get("party_hp_bars"),
                    "act": act,
                })
                last_action_t = time.time()

            time.sleep(0.22)

    snap = nav_ctrl.run_end_observe(save_img=True, hq=False, check_combat=True)
    print(json.dumps({
        "reason": reason,
        "elapsed_s": round(time.time() - t0, 1),
        "ach_info": ach_info,
        "boss_init_red": boss_init_red,
        "turns": turn_log[-20:],
        "observe": snap,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
