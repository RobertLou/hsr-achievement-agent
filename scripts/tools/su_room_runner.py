"""
Semi-autonomous Simulated Universe 3D room runner (Gold & Gears / Swarm Disaster / Unknowable Domain).

Handles the repetitive 3D room loop in-process at zero LLM token cost:
  1. In-battle: ensures Auto-Battle is active (optional) and waits cleanly until combat finishes;
  2. Blessing / Curio 3-card selection popups: verifies title via OCR, clicks the card matching
     `--prefer-path` keywords (or center card fallback) and clicks Confirm;
  3. Plane preview (`进入位面`), reward/continue overlays ("点击空白处继续"), and pure narration
     screens (no right-side choice buttons): auto-advances cleanly;
  4. 3D room navigation: uses 16Hz F-prompt braking (`nav_ctrl.smart_move_loop`) so it NEVER
     overshoots Audience Device (`觐见装置`) / Portals (`进入下一个位面`) / Events / `开始挑战`,
     dual-check stuck detection (minimap motion + 3D viewport frame diff) to prevent false
     card-wall spins in low-texture Xianzhou/ocean rooms, and optional `--no-stuck-rescue`;
  5. Hard-coded safety redlines: NEVER interacts with `沉浸` / `沉浸奖励` (strict 0 stamina) and
     NEVER clicks achievement rewards (`一键领取` / `领取奖励`);
  6. Stops IMMEDIATELY on strategic 2D screens (Board Map / Audience Die Roll / Event choices /
     Herta Shop / Achievement banner), saving compact `cache/observe/su_stop.jpg` and returning
     structured `ui_summary` JSON (cosmic fragments, countdown, exact button coords) so the LLM
     worker makes a 1-step decision via `nav_ctrl.py click_text:...`.

Usage:
    python scripts/tools/su_room_runner.py --prefer-path 欢愉,追加攻击,分裂银币 --no-stuck-rescue --max-seconds 150
    python scripts/tools/su_room_runner.py --prefer-path 智识,罐中脑,终结技 --use-technique --max-seconds 150
"""
from __future__ import annotations

import argparse
import json
import os
import re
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
    "进入下一个位面",
    "下一个位面",
    "进入下一",
    "开始挑战",
    "区域",
    "传送",
    "前往",
    "进入",
    "下一",
    "事件",
    "画作",
    "装置",
    "奇物",
    "祝福",
    "开始",
    "对话",
    "调查",
    "开启",
    "交易",
    "战斗",
    "交互",
    "探索",
    "战利品",
    "离开",
    "退出并结算",
)

# Hard safety redlines: NEVER interact with stamina immersion rewards or achievement claim UI
HARD_NEVER_INTERACT = (
    "沉浸",
    "沉浸奖励",
    "领取沉浸",
    "一键领取",
    "领取奖励",
    "开拓力",
)

DEFAULT_EXCLUDE_INTERACT = (
    "下载",
    "复活",
)

BLESSING_TITLE_KEYWORDS = (
    "选择祝福",
    "选择奇物",
    "选择一个祝福",
    "选择一个奇物",
    "获得祝福",
    "祝福强化",
    "选择命途回响",
    "命途回响",
    "选择回响构音",
    "选择回响交错",
    "强化祝福",
    "选择权杖",
    "选择组件",
    "选择一个权杖",
    "选择一个组件",
    "获得权杖",
    "获得组件",
)

STOP_UI_KEYWORDS = (
    "投掷",
    "重新投掷",
    "作弊",
    "确认移动",
    "确认效果",
    "选择生效目标",
    "进入区域",
    "前往区域",
    "选择区域",
    "区域移动",
    "黑塔的商店",
    "购买",
    "覆写",
    "合成",
    "退出并结算",
    "探索结算",
    "结算",
    "放弃",
)

BUTTON_TRACK_KEYWORDS = (
    "投掷",
    "重新投掷",
    "作弊",
    "确认移动",
    "确认效果",
    "确认目标",
    "确认",
    "确定",
    "放弃",
    "离开",
    "进入位面",
    "进入区域",
    "前往区域",
    "退出并结算",
    "购买",
    "返回",
    "跳过",
    "接受",
    "拒绝",
    "挑战",
)


def save_compact(im, out_path: str):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    im.resize((1280, 720)).save(out_path, quality=65)


def find_text_item(items: list[tuple[str, int, int, float]], keywords: tuple[str, ...] | list[str]):
    for txt, cx, cy, conf in items:
        if any(blk in txt for blk in HARD_NEVER_INTERACT):
            continue
        for kw in keywords:
            if kw and kw in txt:
                return (txt, cx, cy, conf)
    return None


def compute_viewport_gray(im) -> np.ndarray:
    """Downsampled center 3D viewport grayscale for dual-check stuck verification."""
    w, h = im.size
    crop = im.crop((int(w * 0.25), int(h * 0.22), int(w * 0.75), int(h * 0.75)))
    arr = np.array(crop.resize((160, 90)).convert("L"), dtype=np.float32)
    return arr


def extract_ui_summary(ui_items: list[tuple[str, int, int, float]]) -> dict:
    """Extract cosmic fragments, countdown, and actionable button coords for 1-step LLM decisions."""
    cosmic_fragments = None
    countdown = None
    buttons: list[dict] = []

    # 1. Cosmic fragments typically appear top-right (x >= 1850, y <= 140) as an integer
    frag_candidates: list[tuple[int, int]] = []
    for txt, cx, cy, _ in ui_items:
        if cx >= 1800 and cy <= 150:
            nums = re.findall(r"\d+", txt.replace(",", ""))
            for n in nums:
                val = int(n)
                if 0 <= val <= 999999:
                    frag_candidates.append((cx, val))
    if frag_candidates:
        # Rightmost top-right counter is cosmic fragments
        frag_candidates.sort(key=lambda x: x[0], reverse=True)
        cosmic_fragments = frag_candidates[0][1]

    # 2. Countdown typically appears top-left (x <= 650, y <= 260) or right next to "倒计时"
    cd_anchor = find_text_item(ui_items, ("倒计时",))
    if cd_anchor:
        m = re.search(r"(-?\d+)", cd_anchor[0])
        if m:
            countdown = int(m.group(1))
        else:
            # Look for nearest integer within 220px
            best_d = 9999
            for txt, cx, cy, _ in ui_items:
                if re.fullmatch(r"-?\d+", txt.strip()):
                    d = abs(cx - cd_anchor[1]) + abs(cy - cd_anchor[2])
                    if d < best_d and d <= 260:
                        best_d = d
                        countdown = int(txt.strip())

    # 3. Actionable buttons & right-side dialogue options (excluding hard safety redlines)
    seen_btn: set[tuple[str, int, int]] = set()
    for txt, cx, cy, _ in ui_items:
        if any(blk in txt for blk in HARD_NEVER_INTERACT):
            continue
        is_known_btn = any(kw in txt for kw in BUTTON_TRACK_KEYWORDS)
        is_right_option = (cx >= 1350 and 300 <= cy <= 1180 and len(txt) >= 2)
        if is_known_btn or is_right_option:
            key = (txt, cx // 10, cy // 10)
            if key not in seen_btn:
                seen_btn.add(key)
                buttons.append({"text": txt, "x": cx, "y": cy})

    return {
        "cosmic_fragments": cosmic_fragments,
        "countdown": countdown,
        "buttons": buttons[:20],
    }


def pick_blessing_or_curio(
    ctx: HSRLoopContext,
    im,
    prefer_keywords: list[str],
    ui_items: list[tuple[str, int, int, float]] | None = None,
) -> str | None:
    """Detect Blessing/Curio/Scepter/Component 3-card selection UI; click best card + Confirm."""
    if ui_items is not None:
        top_items = [it for it in ui_items if it[2] <= 320]
    else:
        top_items = ctx.ocr_screen(im, scale=0.65, region=(0, 0, 2560, 320))
    title_hit = find_text_item(top_items, BLESSING_TITLE_KEYWORDS)
    if not title_hit:
        return None
    # Do NOT auto-spend fragments inside Herta's Blessing Enhancement shop or UD Workbench
    check_pool = ui_items if ui_items is not None else top_items
    if ("强化" in title_hit[0] and find_text_item(top_items, ("宇宙碎片", "消耗"))) or find_text_item(
        check_pool, ("覆写", "合成", "改装", "造物调试台")
    ):
        return None

    # Card region: 3-card layout centers at x=640, 1280, 1920; 2-card layout centers at x=960, 1600 (gap at x=1280!)
    if ui_items is not None:
        card_items = [it for it in ui_items if 240 <= it[1] <= 2320 and 260 <= it[2] <= 1120]
    else:
        card_items = ctx.ocr_screen(im, scale=0.5, region=(240, 260, 2320, 1120))

    has_center_card = any(1140 <= it[1] <= 1420 for it in card_items)
    if not has_center_card and len(card_items) >= 2:
        # 2-card layout (e.g. UD 选择组件 / G&G 选择回响构音)
        buckets2: dict[int, list[tuple[str, int]]] = {0: [], 1: []}
        for txt, cx, cy, _ in card_items:
            buckets2[0 if cx < 1280 else 1].append((txt, cx))
        best_idx = 0
        best_score = -999
        for idx, pairs in buckets2.items():
            joined = " ".join(p[0] for p in pairs)
            score = sum(1 for kw in prefer_keywords if kw and kw in joined)
            if "奇物" in title_hit[0] and ("普通八卦" in joined or "八卦" in joined):
                score -= 100
            if score > best_score and pairs:
                best_score = score
                best_idx = idx
        xs = [p[1] for p in buckets2[best_idx]]
        click_x = int(sorted(xs)[len(xs) // 2]) if xs else (960 if best_idx == 0 else 1600)
        picked_label = " ".join(p[0] for p in buckets2[best_idx])[:36]
    else:
        buckets: dict[int, list[tuple[str, int]]] = {0: [], 1: [], 2: []}
        for txt, cx, cy, _ in card_items:
            if cx < 960:
                buckets[0].append((txt, cx))
            elif cx < 1600:
                buckets[1].append((txt, cx))
            else:
                buckets[2].append((txt, cx))
        best_idx = 1  # center card default
        best_score = -999
        for idx, pairs in buckets.items():
            joined = " ".join(p[0] for p in pairs)
            score = sum(1 for kw in prefer_keywords if kw and kw in joined)
            if "奇物" in title_hit[0] and ("普通八卦" in joined or "八卦" in joined):
                score -= 100
            if score > best_score:
                best_score = score
                best_idx = idx
        card_xs = [640, 1280, 1920]
        xs = [p[1] for p in buckets[best_idx]]
        click_x = int(sorted(xs)[len(xs) // 2]) if xs else card_xs[best_idx]
        picked_label = " ".join(p[0] for p in buckets[best_idx])[:36]

    ctx.click(click_x, 620, post_ms=450)
    im2 = ctx.grab_pil()
    bot2 = ctx.ocr_screen(im2, scale=0.5, region=(800, 1140, 2560, 1440))
    c2 = find_text_item(bot2, ("确认", "确定"))
    if c2:
        ctx.click(c2[1], c2[2], post_ms=700)
    elif ("权杖" in title_hit[0]) or ("组件" in title_hit[0]):
        ctx.click(2278, 1296, post_ms=700)
    else:
        ctx.click(1280, 1260, post_ms=700)
    return f"picked_card_{best_idx}(title={title_hit[0]},x={click_x},score={best_score},label={picked_label})"


def find_bright_portal_dx(im) -> int:
    """
    Estimate gentle horizontal camera steering (pixels) toward glowing cyan/blue/gold/purple
    Simulated Universe portal or Audience Device in the upper-center viewport.
    Returns 0 if no clear salient beacon is found.
    """
    arr = np.array(im.crop((560, 220, 2000, 800)))  # 1440x580
    hsv = cv2.cvtColor(arr, cv2.COLOR_RGB2HSV)
    mask = ((hsv[:, :, 1] >= 125) & (hsv[:, :, 2] >= 205)).astype(np.uint8)
    h = hsv[:, :, 0]
    hue_ok = ((h >= 15) & (h <= 38)) | ((h >= 85) & (h <= 160))
    mask = (mask & hue_ok.astype(np.uint8)) * 255
    cnt = int(np.count_nonzero(mask))
    if cnt < 450 or cnt > 200000:
        return 0
    ys, xs = np.nonzero(mask)
    cx = float(np.mean(xs))  # 0..1440, center=720
    offset = cx - 720.0
    if abs(offset) < 130.0:
        return 0
    return int(max(-110, min(110, offset * 0.24)))


def main() -> int:
    ap = argparse.ArgumentParser(description="Semi-autonomous Simulated Universe 3D room runner (v2)")
    ap.add_argument("--prefer-path", default="智识,罐中脑,终结技", help="Comma-separated keywords for Blessing/Curio auto-pick")
    ap.add_argument("--max-seconds", type=int, default=140, help="Hard time limit in seconds")
    ap.add_argument("--max-walk-steps", type=int, default=18, help="Max 3D walk bursts without battle/interaction before stopping cleanly (~16s)")
    ap.add_argument("--auto-battle", action="store_true", default=True, help="Ensure Auto-Battle is active during Diff I fights")
    ap.add_argument("--no-auto-battle", dest="auto_battle", action="store_false")
    ap.add_argument("--attack-on-walk", action="store_true", default=True, help="Tap left-click occasionally while walking in 3D to ambush enemies")
    ap.add_argument("--no-attack-on-walk", dest="attack_on_walk", action="store_false")
    ap.add_argument("--use-technique", action="store_true", help="Press 'e' (Technique) instead of left-click while walking (e.g. Acheron insta-kill)")
    ap.add_argument("--no-stuck-rescue", action="store_true", help="Disable automatic sidestep/turn rescue in low-texture SU rooms")
    ap.add_argument("--no-steer", action="store_true", help="Disable gentle horizontal camera steering toward glowing portals")
    ap.add_argument("--interact-herta", action="store_true", help="Allow interacting with [F] 黑塔 (default skips Herta for 0-spend runs)")
    ap.add_argument("--stop-on-blessing", action="store_true", help="Stop instead of auto-picking Blessings/Curios")
    ap.add_argument("--stop-on-ach", action="store_true", default=True, help="Stop immediately if achievement banner pops")
    ap.add_argument("--out-img", default="cache/observe/su_stop.jpg", help="Where to save screenshot on stop")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    except Exception:
        pass

    prefer_kws = [k.strip() for k in args.prefer_path.split(",") if k.strip()]
    exclude_kws = list(HARD_NEVER_INTERACT) + list(DEFAULT_EXCLUDE_INTERACT)
    if not args.interact_herta:
        exclude_kws.extend(["黑塔", "螺丝咕姆"])

    out_img = args.out_img
    if not os.path.isabs(out_img):
        out_img = os.path.join(os.path.dirname(ROOT_SCRIPTS), out_img)

    t0 = time.time()
    walk_steps = 0
    walk_since_progress = 0
    stuck_streak = 0
    battles_seen = 0
    blessings_picked = 0
    plane_entries = 0
    dialogue_advances = 0
    pure_ui_ticks = 0
    interactions: list[str] = []
    in_battle_prev = False
    last_combat_ts = 0.0
    our_turn_since: float | None = None
    auto_v_toggled = False
    prev_vp_gray: np.ndarray | None = None
    stop_reason = "TIMEOUT"
    stop_ocr: list[str] = []
    ui_summary: dict = {}

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        ctx.ensure_safe()
        ctx.log(
            f"START su_room_runner_v2 prefer={prefer_kws} max_s={args.max_seconds} "
            f"no_stuck_rescue={args.no_stuck_rescue} use_tech={args.use_technique}"
        )
        im0 = ctx.grab_pil()
        _, iou0 = obs_mod.detect_minimap_heading(im0)
        obs_mod.compute_minimap_motion(im0, iou0, reset=True)
        prev_vp_gray = compute_viewport_gray(im0)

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
                # 0. Fast guard against false-positive combat when UD scepter drawer hides minimap
                has_f_now, _ = obs_mod.detect_f_prompt(im)
                # 1. Check Combat (verify real combat when party_hp_bars < 4 or F-prompt visible)
                cstate = obs_mod.detect_combat_state(im, heading_iou=iou, ocr_sp=False)
                is_real_combat = bool(cstate.get("in_combat")) and (not has_f_now)
                if is_real_combat and (int(cstate.get("party_hp_bars", 0)) < 4 or not cstate.get("auto_battle")):
                    # Bright neon/portals in UD rooms can false-trigger combat; real combat NEVER shows room HUD top-left
                    tl_items = ctx.ocr_screen(im, scale=0.5, region=(0, 0, 900, 320), min_conf=0.45)
                    if any(("区域-" in t or "区域·" in t or "第一位面" in t or "第二位面" in t or "第三位面" in t or "第四位面" in t) for t, _, _, _ in tl_items):
                        is_real_combat = False
                        has_minimap = True
                if has_f_now:
                    has_minimap = True

                if (not has_minimap) and is_real_combat:
                    pure_ui_ticks = 0
                    dialogue_advances = 0
                    last_combat_ts = time.time()
                    if not in_battle_prev:
                        battles_seen += 1
                        walk_since_progress = 0
                        in_battle_prev = True
                        our_turn_since = None
                        auto_v_toggled = False
                        ctx.log(f"ENTER_BATTLE #{battles_seen}")
                    if args.auto_battle:
                        if cstate.get("our_turn") and not cstate.get("auto_battle"):
                            if our_turn_since is None:
                                our_turn_since = time.time()
                            elif (time.time() - our_turn_since) >= 4.5:
                                ctx.log("AUTO_BATTLE_GUARD: pressing 'v'")
                                ctx.key("v", post_ms=400)
                                our_turn_since = time.time() + 4.0
                        else:
                            our_turn_since = None
                    time.sleep(1.0)
                    continue
                elif not has_minimap:
                    in_battle_prev = False
                    our_turn_since = None

            if not has_minimap:
                # 2. Full-screen OCR first (reliable for both classic SU and UD 3-card titles + UI)
                ui_items = ctx.ocr_screen(im, scale=0.5, min_conf=0.48)
                texts = [t for t, _, _, _ in ui_items]

                # 2a. Check Blessing / Curio / Scepter / Component 3-card popup using full-screen ui_items
                if not args.stop_on_blessing:
                    picked = pick_blessing_or_curio(ctx, im, prefer_kws, ui_items=ui_items)
                    if picked:
                        blessings_picked += 1
                        pure_ui_ticks = 0
                        dialogue_advances = 0
                        ctx.log(f"BLESSING_AUTO: {picked}")
                        time.sleep(0.8)
                        continue

                # 3a. Auto-click `进入位面` on Plane 2 / Plane 3 preview screen
                plane_hit = find_text_item(ui_items, ("进入位面",))
                if plane_hit:
                    plane_entries += 1
                    pure_ui_ticks = 0
                    dialogue_advances = 0
                    ctx.log(f"AUTO_ENTER_PLANE: click ({plane_hit[1]}, {plane_hit[2]})")
                    ctx.click(plane_hit[1], plane_hit[2], post_ms=1600)
                    continue

                # 3b. Auto-dismiss generic reward/continue overlays ("点击空白处继续", sequential Curio/Scepter popups)
                cont_hit = find_text_item(ui_items, ("点击空白处继续", "点击空白处关闭", "点击任意位置继续", "点击继续", "权杖详情", "组件详情"))
                if cont_hit:
                    pure_ui_ticks = 0
                    ctx.click(1280, 1280, post_ms=650)
                    continue

                # 3c. Strategic 2D UI -> STOP immediately with compact screenshot + structured ui_summary
                stop_hit = find_text_item(ui_items, STOP_UI_KEYWORDS)
                if stop_hit or (args.stop_on_blessing and find_text_item(ui_items, BLESSING_TITLE_KEYWORDS)):
                    save_compact(im, out_img)
                    stop_reason = f"STOP_UI:{stop_hit[0] if stop_hit else 'BLESSING'}"
                    stop_ocr = texts[:25]
                    ui_summary = extract_ui_summary(ui_items)
                    break

                # 3d. 3D room HUD visible despite low minimap IoU (fade-in / aggro cone / red border)
                if any(("状态效果" in t or "区域-" in t or "区域·" in t) for t in texts):
                    has_minimap = True
                else:
                    # 3e. Event / Dialogue choice panel (skip during 10s post-combat Ult animation grace window)
                    if (time.time() - last_combat_ts) < 10.0:
                        time.sleep(0.8)
                        continue
                    right_confirm = find_text_item(
                        [it for it in ui_items if it[1] >= 1500 and 260 <= it[2] <= 1220],
                        ("确定", "确认", "离开", "接受", "拒绝", "放弃"),
                    )
                    right_choices = [t for t, cx, cy, _ in ui_items if cx > 1350 and 300 < cy < 1150 and len(t) >= 3]
                    if right_confirm or len(right_choices) >= 2:
                        save_compact(im, out_img)
                        stop_reason = "STOP_EVENT_OR_DIALOGUE"
                        stop_ocr = texts[:25]
                        ui_summary = extract_ui_summary(ui_items)
                        break

                    # 3f. Pure narration / dialogue without right-side options -> auto-advance safely
                    if texts:
                        pure_ui_ticks += 1
                        if pure_ui_ticks >= 2 and dialogue_advances < 8:
                            dialogue_advances += 1
                            pure_ui_ticks = 0
                            ctx.log(f"AUTO_DIALOGUE_ADVANCE #{dialogue_advances}: {texts[:4]}")
                            ctx.click(1280, 720, post_ms=650)
                            continue
                        elif dialogue_advances >= 8:
                            save_compact(im, out_img)
                            stop_reason = "STOP_UNKNOWN_UI"
                            stop_ocr = texts[:25]
                            ui_summary = extract_ui_summary(ui_items)
                            break

                    # Loading screen / transition — wait briefly
                    time.sleep(0.7)
                    continue

            # --- In 3D Room (has_minimap == True) ---
            in_battle_prev = False
            our_turn_since = None
            pure_ui_ticks = 0
            dialogue_advances = 0

            # 1. Immediate pre-move F-prompt check
            has_f, _ = obs_mod.detect_f_prompt(im)
            if has_f:
                ftxt = obs_mod.ocr_f_prompt_text(im) or ""
                ctx.log(f"F_PROMPT: {ftxt!r}")
                if any(ex in ftxt for ex in exclude_kws):
                    ctx.log(f"SKIP_F_PROMPT: {ftxt!r}")
                elif any(kw in ftxt for kw in INTERACT_KEYWORDS) or ftxt == "":
                    interactions.append(ftxt or "<F>")
                    walk_since_progress = 0
                    ctx.key("f", post_ms=1100)
                    continue

            # 2. Dual-check stuck detection: minimap motion + 3D viewport parallax diff
            _, moved_px, mm_stuck = obs_mod.compute_minimap_motion(im, iou, reset=False)
            cur_vp_gray = compute_viewport_gray(im)
            vdiff = float(np.mean(np.abs(cur_vp_gray - prev_vp_gray))) if prev_vp_gray is not None else 99.0
            prev_vp_gray = cur_vp_gray

            truly_stuck = bool(walk_steps > 0 and mm_stuck and vdiff < 7.5)
            if truly_stuck:
                stuck_streak += 1
                ctx.log(f"STUCK #{stuck_streak} moved_px={moved_px} vdiff={vdiff:.1f}")
                max_streak = 4
                if stuck_streak >= max_streak:
                    save_compact(im, out_img)
                    stop_reason = "STUCK_NEED_WORKER"
                    break
                if not args.no_stuck_rescue:
                    side_key = "a" if (stuck_streak % 2 == 1) else "d"
                    ctx.key(side_key, hold_ms=520, post_ms=120)
                    turn_amt = 180 if stuck_streak < 3 else 450
                    nav_ctrl.turn_pixels(turn_amt if stuck_streak % 2 == 1 else -turn_amt)
                    time.sleep(0.15)
            else:
                if walk_steps > 0 and ((moved_px or 0) >= 3.0 or vdiff >= 8.5):
                    stuck_streak = 0

            if walk_since_progress >= args.max_walk_steps:
                save_compact(im, out_img)
                stop_reason = "WALK_LIMIT_NEED_WORKER"
                break

            # 3. Gentle visual steering toward glowing portal/beacon (skip first step to avoid side pillars)
            if (not args.no_steer) and walk_steps >= 1:
                dx = find_bright_portal_dx(im)
                if dx != 0:
                    nav_ctrl.turn_pixels(dx)
                    time.sleep(0.06)

            # 4. Sprint forward with 16Hz real-time F-prompt brake (NEVER overshoots 觐见装置!)
            ctx.ensure_safe()
            move_res = nav_ctrl.smart_move_loop(
                "w+shift",
                max_ms=680,
                poll_ms=60,
                stop_on_f=True,
                f_targets=["*"],
                f_excludes=exclude_kws,
                anti_stuck=False,
            )
            walk_steps += 1
            walk_since_progress += 1
            stopped_move = move_res.get("stopped", "")
            matched_f = move_res.get("f_text") or ""
            if stopped_move in ("F_TEXT_MATCH", "F_PROMPT"):
                ctx.log(f"BRAKE_F: {matched_f!r}")
                if not any(ex in matched_f for ex in exclude_kws):
                    if any(kw in matched_f for kw in INTERACT_KEYWORDS) or matched_f == "":
                        interactions.append(matched_f or "<F>")
                        walk_since_progress = 0
                        ctx.key("f", post_ms=1100)
                        continue

            if args.use_technique and (walk_steps % 3 == 0):
                ctx.key("e", post_ms=850)
            elif args.attack_on_walk and (walk_steps % 2 == 0):
                ctx.click(1280, 720, post_ms=160)
            else:
                time.sleep(0.12)

        if stop_reason == "TIMEOUT":
            try:
                save_compact(ctx.grab_pil(), out_img)
            except Exception:
                pass

    result = {
        "status": stop_reason,
        "elapsed_s": round(time.time() - t0, 1),
        "walk_steps": walk_steps,
        "battles_seen": battles_seen,
        "blessings_picked": blessings_picked,
        "plane_entries": plane_entries,
        "dialogue_advances": dialogue_advances,
        "interactions": interactions,
        "ach_hits": ctx.ach_hits,
        "ui_summary": ui_summary,
        "stop_ocr": stop_ocr,
        "out_img": out_img if os.path.exists(out_img) else None,
        "logs_tail": ctx.logs[-15:],
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
