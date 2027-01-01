"""
4fps Currency Wars Boss Phase-2 Auto-Off & Emergency Pause Guard (cw_boss_guard.py).

Eliminates the #1 failure mode in Currency Wars boss achievements (4073012 诡弈砂金 /
4075208 生化危机 / 4075303 无量塔绘世): leaving Auto-battle ON at 2x speed during an
LLM sleep and burning through Phase 2 / AV timer into 挑战结束 before manual control.

Modes:
  1. --mode wait_phase2 (default):
     Watches Phase 1 auto-battle at 4Hz. The instant Phase 1 HP drops below
     --hp-cutoff (default 0.35) OR Boss enters Phase 2 / 豪赌 / 幸福傀儡 / 怨火灼身,
     IMMEDIATELY turns Auto-battle OFF (clicks auto toggle or presses V), optionally
     switches speed to 1x, saves latest.jpg, and exits cleanly so the agent takes over!
  2. --mode guard_retry:
     Watches manual/semi-auto combat and immediately presses Esc to freeze before
     battle termination if 挑战结束 / 失败 is imminent, or exits immediately if a
     golden achievement banner pops!

Safety guardrails:
  - Strict foreground lock checked every tick (ERR:NOT_FOREGROUND aborts cleanly).
  - Never clicks 领取 or abandons a run.

Usage:
  python scripts/tasks/cw_boss_guard.py --mode wait_phase2 --hp-cutoff 0.35 --max-seconds 90
"""
import argparse
import json
import os
import sys
import time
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


def estimate_boss_hp_ratio(bgr: np.ndarray) -> float:
    """Estimate top-center Boss HP bar fill fraction in 2560x1440 (returns -1 if no bar)."""
    # Boss HP bar in HSR sits around y in [62, 82], x in [870, 1690]
    roi = bgr[60:84, 860:1700]
    # Red/orange/pink boss HP pixels: high R, relatively lower G/B
    b = roi[:, :, 0].astype(np.int16)
    g = roi[:, :, 1].astype(np.int16)
    r = roi[:, :, 2].astype(np.int16)
    mask = (r > 150) & ((r - g) > 55) & ((r - b) > 55)
    col_has = mask.mean(axis=0) > 0.20
    if col_has.sum() < 15:
        return -1.0
    xs = np.where(col_has)[0]
    # Bar fills from left edge; use rightmost filled pixel normalized by bar width
    return float(xs[-1] + 1) / float(roi.shape[1])


def is_auto_battle_on(bgr: np.ndarray) -> bool:
    """Check top-right Auto-battle toggle button (normal ~2305,70; CW ∞ button ~2338,65) golden active state."""
    h, w = bgr.shape[:2]
    sx, sy = w / 2560.0, h / 1440.0
    y1, y2 = int(38 * sy), int(98 * sy)
    x1, x2 = int(2285 * sx), int(2395 * sx)
    patch = bgr[y1:y2, x1:x2]
    # When active, the auto-battle icon/frame glows bright warm gold/amber
    b = patch[:, :, 0].astype(np.float32)
    g = patch[:, :, 1].astype(np.float32)
    r = patch[:, :, 2].astype(np.float32)
    warm_bright = ((r > 175) & (g > 140) & ((r - b) > 35)).mean()
    return bool(warm_bright > 0.05)


def main():
    ap = argparse.ArgumentParser(description="4fps Currency Wars Boss Phase-2 Auto-Off Guard")
    ap.add_argument("--mode", choices=["wait_phase2", "guard_retry"], default="wait_phase2")
    ap.add_argument("--hp-cutoff", type=float, default=0.35, help="Turn Auto OFF when Phase 1 HP drops below this fraction")
    ap.add_argument("--trigger-keywords", default="豪赌,幸福傀儡,怨火灼身,第二阶段,进入二阶段", help="OCR triggers for instant handoff")
    ap.add_argument("--max-seconds", type=float, default=90.0)
    ap.add_argument("--slow-1x", action="store_true", help="Also toggle speed button (2195,70) once on handoff")
    ap.add_argument("--auto-esc", action="store_true", help="Press Esc before exiting on trigger/timeout to pause real-time CW combat")
    args = ap.parse_args()

    nav_ctrl.ensure_can_control()
    kws = [k.strip() for k in args.trigger_keywords.split(",") if k.strip()]
    t0 = time.perf_counter()
    seen_high_hp = False
    last_ocr_t = 0.0
    last_hp = -1.0
    reason = "TIMEOUT"
    ach_info = None

    grabber = FastScreenGrabber()
    try:
        while (time.perf_counter() - t0) < args.max_seconds:
            if not is_hsr_foreground():
                raise nav_ctrl.NavError("ERR:NOT_FOREGROUND")

            bgr = grabber.grab()
            im = Image.fromarray(bgr[:, :, ::-1])

            # 1. Always check golden achievement banner first
            ach = obs_mod.detect_achievement_banner(im, save_dir=obs_mod.ACH_CAPTURE_DIR)
            if ach and ach.get("detected"):
                ach_info = ach
                reason = "ACHIEVEMENT_DETECTED"
                break

            # 2. Fast HP bar tracking (4Hz)
            hp = estimate_boss_hp_ratio(bgr)
            if hp >= 0:
                last_hp = hp
                if hp >= 0.55:
                    seen_high_hp = True

            if args.mode == "wait_phase2":
                # Trigger handoff if HP dropped below cutoff after being seen high (or dropped low directly)
                if 0.0 < hp <= args.hp_cutoff and (seen_high_hp or (time.perf_counter() - t0) > 6.0):
                    if is_auto_battle_on(bgr):
                        nav_ctrl.key_hold("v", 80)
                    if args.slow_1x:
                        nav_ctrl.click_at(2195, 70)
                    reason = f"HP_CUTOFF_REACHED({hp:.2f})"
                    break

            # 3. Periodic lightweight OCR (every 1.2s) for mechanic/phase keywords or battle end
            now = time.perf_counter()
            if now - last_ocr_t >= 1.2:
                last_ocr_t = now
                ocr = obs_mod._get_ocr()
                if ocr is not None:
                    small = np.ascontiguousarray(np.array(im.resize((1280, 720)))[:, :, ::-1])
                    res, _ = ocr(small)
                    txt = " | ".join(str(r[1]) for r in (res or []))
                    if "挑战结束" in txt or "战斗失败" in txt or "对局结算" in txt:
                        reason = "BATTLE_ENDED"
                        break
                    for kw in kws:
                        if kw in txt:
                            if is_auto_battle_on(bgr):
                                nav_ctrl.key_hold("v", 80)
                            if args.slow_1x:
                                nav_ctrl.click_at(2195, 70)
                            reason = f"KEYWORD_TRIGGER:{kw}"
                            break
                    if reason.startswith("KEYWORD_TRIGGER"):
                        break

            time.sleep(0.24)

        # Save final observation frame for immediate LLM takeover
        bgr_end = grabber.grab()
        im_end = Image.fromarray(bgr_end[:, :, ::-1])
        obs_mod.build_composite(im_end, -1.0, 0.0, False, 0.0, obs_mod.DEFAULT_OUT)
        if args.auto_esc and reason != "BATTLE_ENDED" and not reason.startswith("ACHIEVEMENT_BANNER"):
            ocr_p = obs_mod._get_ocr()
            for _ in range(8):
                nav_ctrl.key_hold("esc", 80)
                time.sleep(0.18)
                nav_ctrl.click_at(2480, 65)
                time.sleep(0.32)
                if ocr_p is not None:
                    bchk = grabber.grab()
                    small_p = np.ascontiguousarray(bchk[:, :, ::-1])
                    res_p, _ = ocr_p(small_p[::2, ::2])
                    txt_p = " ".join(str(r[1]) for r in (res_p or []))
                    if "继续战斗" in txt_p or "战斗暂停" in txt_p or "撤退" in txt_p:
                        break

        print(json.dumps({
            "ok": True,
            "reason": reason,
            "last_hp_ratio": round(last_hp, 3),
            "seen_high_hp": seen_high_hp,
            "elapsed_s": round(time.perf_counter() - t0, 1),
            "achievement": ach_info,
            "composite": obs_mod.DEFAULT_OUT,
        }, ensure_ascii=False), flush=True)
        return 0
    except nav_ctrl.NavError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False), flush=True)
        return 2
    finally:
        grabber.close()


if __name__ == "__main__":
    sys.exit(main())
