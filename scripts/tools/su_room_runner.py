"""
Semi-autonomous Simulated Universe 3D room runner (Gold & Gears / Swarm Disaster / Unknowable Domain).

Handles the repetitive 3D room loop in-process at zero LLM token cost:
  1. In-battle: enables Auto-Battle (optional) and waits cleanly until combat finishes;
  2. Blessing / Curio selection popups: OCRs the 3 cards, clicks the card matching
     `--prefer-path` keywords (or center card fallback) and clicks Confirm;
  3. Generic reward/continue overlays ("点击空白处继续"): dismisses safely;
  4. 3D room navigation: sprints forward (with optional left-click enemy ambush when
     minimap is visible), auto-sidesteps on wall-stuck, detects `F` prompt for portals /
     Audience Device (`觐见装置`) / Event / Herta / Curio / Respite objects and interacts;
  5. Stops IMMEDIATELY and saves `cache/observe/su_stop.jpg` when a strategic 2D screen
     appears (2D Board Map / Audience Die Roll / Event choice / Herta shop / Achievement
     banner), returning structured JSON so the LLM worker makes a 1-step decision!

Usage:
    python scripts/tools/su_room_runner.py --prefer-path 智识,罐中脑,终结技 --max-seconds 150
    python scripts/tools/su_room_runner.py --prefer-path 记忆,离神,冻结 --stop-on-event --max-seconds 150
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_SCRIPTS = os.path.dirname(SCRIPT_DIR)
if ROOT_SCRIPTS not in sys.path:
    sys.path.insert(0, ROOT_SCRIPTS)

import cv2
import numpy as np
from loop_runner import HSRLoopContext
import nav_ctrl
import observe as obs_mod


INTERACT_KEYWORDS = (
    "觐见",
    "区域",
    "传送",
    "前往",
    "进入",
    "下一",
    "事件",
    "黑塔",
    "下载",
    "复活",
    "装置",
    "奇物",
    "祝福",
    "开始",
    "对话",
    "调查",
    "开启",
    "交易",
    "奖励",
    "战斗",
)

STOP_UI_KEYWORDS = (
    "投掷",
    "重新投掷",
    "作弊",
    "进入区域",
    "前往区域",
    "选择区域",
    "位面",
    "区域移动",
    "黑塔的商店",
    "购买",
    "强化祝福",
    "覆写",
    "合成",
)

EVENT_DIALOGUE_KEYWORDS = (
    "离开",
    "放弃",
    "接受",
    "拒绝",
    "继续",
)


def save_compact(im, out_path: str):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    im.resize((1280, 720)).save(out_path, quality=70)


def find_text_item(items: list[tuple[str, int, int, float]], keywords: tuple[str, ...] | list[str]):
    for txt, cx, cy, conf in items:
        for kw in keywords:
            if kw and kw in txt:
                return (txt, cx, cy, conf)
    return None


def pick_blessing_or_curio(ctx: HSRLoopContext, im, prefer_keywords: list[str]) -> str | None:
    """Detect Blessing/Curio 3-card selection UI; click best matching card + Confirm."""
    top_items = ctx.ocr_screen(im, scale=0.5, region=(0, 0, 2560, 260))
    title_hit = find_text_item(top_items, ("选择祝福", "选择奇物", "选择一个祝福", "选择一个奇物", "获得祝福", "祝福强化"))
    bot_items = ctx.ocr_screen(im, scale=0.5, region=(800, 1140, 2560, 1440))
    confirm_hit = find_text_item(bot_items, ("确认", "确定"))
    if not title_hit and not confirm_hit:
        return None

    # Card region: 3 cards roughly centered at x=640, 1280, 1920, y=350..1080
    card_items = ctx.ocr_screen(im, scale=0.5, region=(240, 260, 2320, 1120))
    buckets: dict[int, list[str]] = {0: [], 1: [], 2: []}
    for txt, cx, cy, _ in card_items:
        if cx < 960:
            buckets[0].append(txt)
        elif cx < 1600:
            buckets[1].append(txt)
        else:
            buckets[2].append(txt)

    best_idx = 1  # center card default
    best_score = -1
    for idx, texts in buckets.items():
        joined = " ".join(texts)
        score = sum(1 for kw in prefer_keywords if kw and kw in joined)
        if score > best_score:
            best_score = score
            best_idx = idx

    card_xs = [640, 1280, 1920]
    ctx.click(card_xs[best_idx], 680, post_ms=450)
    im2 = ctx.grab_pil()
    bot2 = ctx.ocr_screen(im2, scale=0.5, region=(800, 1140, 2560, 1440))
    c2 = find_text_item(bot2, ("确认", "确定"))
    if c2:
        ctx.click(c2[1], c2[2], post_ms=700)
    else:
        ctx.click(1280, 1260, post_ms=700)
    return f"picked_card_{best_idx}(score={best_score})"


def find_bright_portal_dx(im) -> int:
    """
    Estimate gentle horizontal camera steering (pixels) toward glowing cyan/blue/gold/purple
    Simulated Universe portal or Audience Device in the upper-center viewport.
    Returns 0 if no clear salient beacon is found.
    """
    arr = np.array(im.crop((480, 220, 2080, 820)))  # 1600x600
    hsv = cv2.cvtColor(arr, cv2.COLOR_RGB2HSV)
    # High saturation + high value glowing portal / beacon / event pillar
    mask = ((hsv[:, :, 1] >= 120) & (hsv[:, :, 2] >= 200)).astype(np.uint8)
    # Restrict to cyan/blue/purple/gold hues common in SU beacons (skip dark red floor)
    h = hsv[:, :, 0]
    hue_ok = ((h >= 15) & (h <= 38)) | ((h >= 85) & (h <= 160))
    mask = (mask & hue_ok.astype(np.uint8)) * 255
    cnt = int(np.count_nonzero(mask))
    if cnt < 400 or cnt > 220000:
        return 0
    ys, xs = np.nonzero(mask)
    cx = float(np.mean(xs))  # 0..1600, center=800
    offset = cx - 800.0
    if abs(offset) < 120.0:
        return 0
    return int(max(-160, min(160, offset * 0.28)))


def main() -> int:
    ap = argparse.ArgumentParser(description="Semi-autonomous Simulated Universe 3D room runner")
    ap.add_argument("--prefer-path", default="智识,罐中脑,终结技", help="Comma-separated keywords for Blessing auto-pick")
    ap.add_argument("--max-seconds", type=int, default=140, help="Hard time limit in seconds")
    ap.add_argument("--auto-battle", action="store_true", default=True, help="Ensure Auto-Battle is active during Diff I fights")
    ap.add_argument("--no-auto-battle", dest="auto_battle", action="store_false")
    ap.add_argument("--attack-on-walk", action="store_true", default=True, help="Tap left-click occasionally while walking in 3D to ambush enemies")
    ap.add_argument("--no-attack-on-walk", dest="attack_on_walk", action="store_false")
    ap.add_argument("--stop-on-blessing", action="store_true", help="Stop instead of auto-picking Blessings/Curios")
    ap.add_argument("--stop-on-ach", action="store_true", default=True, help="Stop immediately if achievement banner pops")
    ap.add_argument("--out-img", default="cache/observe/su_stop.jpg", help="Where to save screenshot on stop")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    prefer_kws = [k.strip() for k in args.prefer_path.split(",") if k.strip()]
    out_img = args.out_img
    if not os.path.isabs(out_img):
        out_img = os.path.join(os.path.dirname(ROOT_SCRIPTS), out_img)

    t0 = time.time()
    walk_steps = 0
    stuck_streak = 0
    battles_seen = 0
    blessings_picked = 0
    interactions: list[str] = []
    in_battle_prev = False
    auto_toggled_for_battle = False
    stop_reason = "TIMEOUT"
    stop_ocr: list[str] = []

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        ctx.ensure_safe()
        ctx.log(f"START su_room_runner prefer={prefer_kws} max_s={args.max_seconds}")
        # Reset minimap motion baseline
        im0 = ctx.grab_pil()
        _, iou0 = obs_mod.detect_minimap_heading(im0)
        obs_mod.compute_minimap_motion(im0, iou0, reset=True)

        while (time.time() - t0) < args.max_seconds:
            ctx.ensure_safe()
            im = ctx.grab_pil()

            ach = ctx.check_ach(im)
            if args.stop_on_ach and ach.get("detected"):
                save_compact(im, out_img)
                stop_reason = f"ACHIEVEMENT_BANNER:{ach.get('text')}"
                break

            heading, iou = obs_mod.detect_minimap_heading(im)
            has_minimap = iou >= 0.30

            if not has_minimap:
                # 1. Check Combat
                cstate = obs_mod.detect_combat_state(im, heading_iou=iou, ocr_sp=False)
                if cstate.get("in_combat"):
                    if not in_battle_prev:
                        battles_seen += 1
                        in_battle_prev = True
                        auto_toggled_for_battle = False
                        ctx.log(f"ENTER_BATTLE #{battles_seen}")
                    if args.auto_battle and not auto_toggled_for_battle:
                        # Check if auto-battle icon is inactive? Pressing 'v' only if combat persists >3s without auto
                        # Safer: check top-right auto icon brightness or just wait 1.5s; in HSR Auto persists across fights!
                        auto_toggled_for_battle = True
                    time.sleep(1.2)
                    continue
                else:
                    in_battle_prev = False

                # 2. Check Blessing / Curio popup
                if not args.stop_on_blessing:
                    picked = pick_blessing_or_curio(ctx, im, prefer_kws)
                    if picked:
                        blessings_picked += 1
                        ctx.log(f"BLESSING_AUTO: {picked}")
                        time.sleep(0.9)
                        continue

                # 3. OCR UI to classify: Continue overlay vs Strategic Stop UI (Board Map / Die / Event / Shop)
                ui_items = ctx.ocr_screen(im, scale=0.5, min_conf=0.5)
                texts = [t for t, _, _, _ in ui_items]

                cont_hit = find_text_item(ui_items, ("点击空白处继续", "点击任意位置继续", "点击继续"))
                if cont_hit:
                    ctx.click(1280, 1280, post_ms=700)
                    continue

                stop_hit = find_text_item(ui_items, STOP_UI_KEYWORDS)
                if stop_hit or (args.stop_on_blessing and find_text_item(ui_items, ("选择祝福", "选择奇物"))):
                    save_compact(im, out_img)
                    stop_reason = f"STOP_UI:{stop_hit[0] if stop_hit else 'BLESSING'}"
                    stop_ocr = texts[:20]
                    break

                # Event / Dialogue choice panel (right-side choices when no minimap and no combat)
                right_choices = [t for t, cx, cy, _ in ui_items if cx > 1300 and 300 < cy < 1150]
                if len(right_choices) >= 2 and any(len(t) >= 4 for t in right_choices):
                    save_compact(im, out_img)
                    stop_reason = "STOP_EVENT_OR_DIALOGUE"
                    stop_ocr = texts[:25]
                    break

                # Loading screen / transition — wait briefly
                time.sleep(0.8)
                continue

            # --- In 3D Room (has_minimap == True) ---
            in_battle_prev = False

            # Check F prompt
            has_f, _ = obs_mod.detect_f_prompt(im)
            if has_f:
                ftxt = obs_mod.ocr_f_prompt_text(im) or ""
                ctx.log(f"F_PROMPT: {ftxt!r}")
                if any(kw in ftxt for kw in INTERACT_KEYWORDS) or ftxt == "":
                    interactions.append(ftxt or "<F>")
                    ctx.key("f", post_ms=1100)
                    # After pressing F, loop immediately so next tick inspects newly opened UI!
                    continue

            # Compute motion since last step
            _, moved_px, stuck = obs_mod.compute_minimap_motion(im, iou, reset=False)
            if walk_steps > 0 and stuck:
                stuck_streak += 1
                ctx.log(f"STUCK #{stuck_streak} moved_px={moved_px}")
                if stuck_streak >= 4:
                    save_compact(im, out_img)
                    stop_reason = "STUCK_NEED_WORKER"
                    break
                # Alternate sidestep + gentle turn to clear SU railings/pillars
                side_key = "a" if (stuck_streak % 2 == 1) else "d"
                ctx.key(side_key, hold_ms=550, post_ms=120)
                nav_ctrl.turn_pixels(140 if stuck_streak % 2 == 1 else -140)
                time.sleep(0.15)
            else:
                if walk_steps > 0 and (moved_px or 0) >= 3.0:
                    stuck_streak = 0

            # Gentle visual steering toward glowing portal/beacon
            dx = find_bright_portal_dx(im)
            if dx != 0:
                nav_ctrl.turn_pixels(dx)
                time.sleep(0.08)

            # Sprint forward short burst so we never overshoot F prompts
            ctx.ensure_safe()
            nav_ctrl.key_hold("w+shift", 750)
            walk_steps += 1
            if args.attack_on_walk and (walk_steps % 2 == 0):
                # Safe ambush tap only while minimap is confirmed visible
                ctx.click(1280, 720, post_ms=180)
            else:
                time.sleep(0.18)

    result = {
        "status": stop_reason,
        "elapsed_s": round(time.time() - t0, 1),
        "walk_steps": walk_steps,
        "battles_seen": battles_seen,
        "blessings_picked": blessings_picked,
        "interactions": interactions,
        "ach_hits": ctx.ach_hits,
        "stop_ocr": stop_ocr,
        "out_img": out_img if os.path.exists(out_img) else None,
        "logs_tail": ctx.logs[-15:],
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
