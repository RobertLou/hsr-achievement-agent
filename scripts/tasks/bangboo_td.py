"""
Fast local controller for HSR V4.8 ZZZ-collab tower defense mini-game
「『嗯呢』乐园交响！」(2560x1440 physical pixels).

Supports:
  - power999   : Clear Endless Mode Round 1 while holding 999 power (4055803 邦布电力公司)
  - tactical20 : Stall with Plugboos + light defense and spam Tactical Bangboos for 20 kills (4055802 真邦布无双)
  - battle_ops : Execute an explicit sequence of card/tactical/cell drags in battle (for 4055804 十二邦布军)

Safety:
  - Uses nav_ctrl.ensure_can_control() before every single click/drag.
  - Aborts immediately on ERR:NOT_FOREGROUND or ERR:NOT_ADMIN_FOR_ELEVATED_GAME.
  - Never clicks achievement reward claims or stamina buttons.
"""
import argparse
import json
import os
import re
import sys
import time
import cv2
import numpy as np
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_ROOT = os.path.dirname(SCRIPT_DIR)
REPO_ROOT = os.path.dirname(SCRIPTS_ROOT)
for p in (SCRIPTS_ROOT, os.path.join(SCRIPTS_ROOT, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import nav_ctrl
import observe as obs_mod
from win_capture import FastScreenGrabber

# --- Calibrated 2560x1440 Coordinates ---
# Navigation from Mysterious Computer -> Endless Mode (二维市区)
COORD_DEEP_DIVE = (2000, 750)       # 活动主界面「深潜探索」
COORD_TAB_ENDLESS = (1470, 145)     # 顶部「无尽模式」标签
COORD_STAGE_2D_CITY = (560, 670)    # 无尽模式「二维市区」
COORD_START_BATTLE = (2360, 1040)   # 备战界面「开始战斗」
COORD_SPEED_TOGGLE = (2410, 82)     # 右上角倍速 1x/2x
COORD_PAUSE_BACK = (100, 82)        # 左上角暂停/返回

# Prep Screen Selection Cards (7 combat Bangboos, 4 tactical Bangboos)
PREP_COMBAT = {
    1: (140, 340),  # 上排1
    2: (350, 340),  # 上排2
    3: (550, 340),  # 上排3
    4: (760, 340),  # 上排4
    5: (140, 560),  # 下排1
    6: (350, 560),  # 下排2
    7: (550, 560),  # 下排3
}
PREP_TACTICAL = {
    1: (140, 840),  # 鲨鱼布 (20)
    2: (350, 840),  # 纸袋布 (80)
    3: (550, 840),  # 恶魔布 (120)
    4: (760, 840),  # 共鸣布 (60)
}

# Battle HUD Bottom Cards (verified on 2560x1440 bangboo_mid.jpg)
CARD_X = {1: 435, 2: 615, 3: 800, 4: 985, 5: 1170}
CARD_Y = 1225
TACTICAL_X = {1: 2215, 2: 2405}
TACTICAL_Y = 1220

# Perspective-calibrated 5x9 Grid: row 1..5 -> (y, col1_x, col_step)
GRID_ROWS = {
    1: (275, 675, 162),
    2: (415, 650, 170),
    3: (575, 625, 180),
    4: (750, 590, 190),
    5: (935, 555, 200),
}

# Power ROI (left-bottom power display)
POWER_ROI = (100, 1220, 245, 1308)
# Center / Upper banner ROI for round clear / game over / prep detection
STATE_ROI = (750, 180, 1810, 920)
PREP_BTN_ROI = (2180, 980, 2500, 1100)


def grid_xy(row: int, col: int) -> tuple[int, int]:
    y, x1, step = GRID_ROWS[row]
    return (int(round(x1 + (col - 1) * step)), int(y))


def fast_drag(x1: int, y1: int, x2: int, y2: int, dur_ms: int = 230):
    """Safe, fast Unity-compatible mouse drag with foreground lock."""
    nav_ctrl.ensure_can_control()
    ix1, iy1, ix2, iy2 = int(x1), int(y1), int(x2), int(y2)
    nav_ctrl.user32.SetCursorPos(ix1, iy1)
    time.sleep(0.035)
    nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_MOVE, 1, 0, 0, 0)
    time.sleep(0.02)
    nav_ctrl.user32.SetCursorPos(ix1, iy1)
    time.sleep(0.03)
    nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    try:
        time.sleep(0.05)
        steps = max(12, dur_ms // 16)
        sleep_s = max(0.010, (dur_ms / 1000.0) / steps)
        prev_x, prev_y = ix1, iy1
        for i in range(1, steps + 1):
            x = int(round(ix1 + (ix2 - ix1) * i / steps))
            y = int(round(iy1 + (iy2 - iy1) * i / steps))
            dx, dy = x - prev_x, y - prev_y
            if dx != 0 or dy != 0:
                nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_MOVE, dx, dy, 0, 0)
            nav_ctrl.user32.SetCursorPos(x, y)
            prev_x, prev_y = x, y
            time.sleep(sleep_s)
        time.sleep(0.055)
    finally:
        nav_ctrl.user32.mouse_event(nav_ctrl.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.04)


def safe_click(x: int, y: int, hold_ms: int = 80, post_sleep: float = 0.18):
    nav_ctrl.ensure_can_control()
    nav_ctrl.click_at(x, y, "left", hold_ms)
    if post_sleep > 0:
        time.sleep(post_sleep)


def drag_card(card_idx: int, row: int, col: int, dur_ms: int = 230):
    tx, ty = grid_xy(row, col)
    fast_drag(CARD_X[card_idx], CARD_Y, tx, ty, dur_ms=dur_ms)


def drag_tactical(tac_idx: int, row: int, col: int, dur_ms: int = 230):
    tx, ty = grid_xy(row, col)
    fast_drag(TACTICAL_X[tac_idx], TACTICAL_Y, tx, ty, dur_ms=dur_ms)


def drag_cell(r1: int, c1: int, r2: int, c2: int, dur_ms: int = 260):
    x1, y1 = grid_xy(r1, c1)
    x2, y2 = grid_xy(r2, c2)
    fast_drag(x1, y1, x2, y2, dur_ms=dur_ms)


def ocr_roi(bgr: np.ndarray, roi: tuple[int, int, int, int], scale: float = 1.0) -> list[str]:
    x1, y1, x2, y2 = roi
    crop = bgr[y1:y2, x1:x2]
    if scale != 1.0:
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    engine = obs_mod._get_ocr()
    res, _ = engine(crop)
    if not res:
        return []
    return [str(item[1]).strip() for item in res if item and len(item) >= 2 and str(item[1]).strip()]


def read_power(bgr: np.ndarray) -> int | None:
    crop = bgr[1235:1302, 105:240]
    up = cv2.resize(crop, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    engine = obs_mod._get_ocr()
    for ch in (up[:, :, 2], np.max(up, axis=2)):
        _, bw = cv2.threshold(ch, 130, 255, cv2.THRESH_BINARY)
        inv = cv2.copyMakeBorder(255 - bw, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
        res, _ = engine(inv)
        if res:
            joined = " ".join(str(item[1]).strip() for item in res if item and len(item) >= 2)
            nums = re.findall(r"\d+", joined)
            vals = [int(n) for n in nums if 0 <= int(n) <= 999]
            if vals:
                return max(vals)
    return None


def check_end_or_prep(bgr: np.ndarray) -> tuple[str, list[str]]:
    """Classify current screen state: battle / prep / round_clear / game_over."""
    # Check achievement toast via observe helper (auto-saves snapshot if present!)
    pil_im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    ach = obs_mod.detect_achievement_banner(pil_im, auto_save=True)
    if ach and ach.get("detected"):
        print(f"[ACHIEVEMENT] {json.dumps(ach, ensure_ascii=False)}", flush=True)

    prep_texts = ocr_roi(bgr, PREP_BTN_ROI, scale=1.0)
    prep_joined = " ".join(prep_texts)
    if "开始战斗" in prep_joined or "继续战斗" in prep_joined:
        return "prep", prep_texts

    center_texts = ocr_roi(bgr, STATE_ROI, scale=0.75)
    joined = " ".join(center_texts)
    if any(k in joined for k in ("挑战结束", "战斗失败", "再试一次")):
        return "game_over", center_texts
    if any(k in joined for k in ("战斗胜利", "挑战胜利", "进入下一", "继续挑战", "回归队伍", "选择邦布", "本轮结束", "波次完成", "点击空白", "下一轮", "下一波")):
        return "round_clear", center_texts
    return "battle", center_texts


def save_debug_frame(bgr: np.ndarray, name: str) -> str:
    out_dir = os.path.join(REPO_ROOT, "cache", "observe")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, name)
    small = cv2.resize(bgr, (1280, 720), interpolation=cv2.INTER_AREA)
    cv2.imwrite(out_path, small, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
    return out_path


def navigate_to_endless_prep(
    combat_slots: list[int],
    tactical_slots: list[int],
    from_computer: bool = False,
    start_battle: bool = True,
):
    """Optionally navigate from Mysterious Computer -> Endless Mode 2D City -> select deck -> start."""
    if from_computer:
        nav_ctrl.ensure_can_control()
        nav_ctrl.key_hold("f", 80)
        time.sleep(2.2)
        safe_click(*COORD_DEEP_DIVE, post_sleep=1.5)
        safe_click(*COORD_TAB_ENDLESS, post_sleep=1.2)
        safe_click(*COORD_STAGE_2D_CITY, post_sleep=2.0)

    # Select combat & tactical Bangboos on prep screen
    for idx in combat_slots:
        safe_click(*PREP_COMBAT[idx], post_sleep=0.22)
    for idx in tactical_slots:
        safe_click(*PREP_TACTICAL[idx], post_sleep=0.22)

    if start_battle:
        safe_click(*COORD_START_BATTLE, post_sleep=1.5)


def run_power999(args):
    """Build 5 Plugboos + solid ranged/DPS defense, upgrade Plugboos, hold 999 power until Round 1 clear."""
    grabber = FastScreenGrabber()
    if args.from_computer or args.select_deck:
        # Selection-order cards verified from bangboo_mid.jpg:
        # Card 1: 插头布(40, locked)
        # Card 2: 果核布(100, slot 1, ranged DPS)
        # Card 3: 飞镖布(60, slot 5, cheap ranged DPS)
        # Card 4: 探员布(120, slot 3, heavy ranged DPS)
        # Card 5: 红蓝帽(80, slot 4, support)
        navigate_to_endless_prep(
            combat_slots=[1, 5, 3, 4],
            tactical_slots=[2, 4],  # 纸袋布 + 共鸣布
            from_computer=args.from_computer,
            start_battle=True,
        )
    elif args.start_only:
        safe_click(*COORD_START_BATTLE, post_sleep=1.5)

    t0 = time.time()
    max_sec = args.timeout
    # 30-step pure-DPS + Plugboo build (verified card order: 1=Plug, 2=Fruit 100, 3=Dart 60, 4=Agent 120)
    if args.hold_only:
        build_plan: list[list] = []
    else:
        build_plan = [
            # Phase 1: Immediate 5-lane cover with Plugboos (1, 40) + cheap ranged Dartboos (3, 60)!
            [1, 3, 1, False], [3, 3, 2, False],
            [1, 2, 1, False], [3, 2, 2, False],
            [1, 4, 1, False], [3, 4, 2, False],
            [1, 1, 1, False], [3, 1, 2, False],
            [1, 5, 1, False], [3, 5, 2, False],
            # Phase 2: Upgrade Plugboos to 2-star + plant Fruitboos (2, 100) in Col 3!
            [1, 3, 1, False], [2, 3, 3, False],
            [1, 2, 1, False], [2, 2, 3, False],
            [1, 4, 1, False], [2, 4, 3, False],
            [1, 1, 1, False], [2, 1, 3, False],
            [1, 5, 1, False], [2, 5, 3, False],
            # Phase 3: Upgrade Plugboos to 3-star + upgrade Dartboos (3, 60) to 2-star!
            [1, 3, 1, False], [3, 3, 2, False],
            [1, 2, 1, False], [3, 2, 2, False],
            [1, 4, 1, False], [3, 4, 2, False],
            [1, 1, 1, False], [3, 1, 2, False],
            [1, 5, 1, False], [3, 5, 2, False],
        ]

    min_cost = {1: 40, 2: 60, 3: 60, 4: 80, 5: 60}
    last_log = 0.0
    last_state_check = 0.0
    holding_999 = False
    saved_mid = False
    max_power_seen = 0
    last_card_ok: dict[int, float] = {}
    last_card_try: dict[int, float] = {}

    def card_brightness(img: np.ndarray, cid: int) -> float:
        cx = CARD_X[cid]
        return float(img[CARD_Y - 55 : CARD_Y + 25, cx - 45 : cx + 45].mean())

    while time.time() - t0 < max_sec:
        nav_ctrl.ensure_can_control()
        bgr = grabber.grab()
        now = time.time()

        if not saved_mid and (now - t0) >= 48.0:
            save_debug_frame(bgr, "bangboo_mid.jpg")
            saved_mid = True

        # Fast (<1ms) achievement badge check every tick
        pil_im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        ach = obs_mod.detect_achievement_banner(pil_im, auto_save=True)
        if ach and ach.get("detected"):
            print(f"[ACHIEVEMENT] {json.dumps(ach, ensure_ascii=False)}", flush=True)

        # Periodic state/power check every 1.8s (keeps loop blazingly fast)
        power = None
        if now - last_state_check >= 1.8 or holding_999:
            last_state_check = now
            state, texts = check_end_or_prep(bgr)
            power = read_power(bgr)
            if power is not None:
                max_power_seen = max(max_power_seen, power)
            if state != "battle":
                done_cnt = sum(1 for item in build_plan if item[3])
                snap = save_debug_frame(bgr, "bangboo_end.jpg")
                print(
                    json.dumps(
                        {
                            "mode": "power999",
                            "ended_state": state,
                            "elapsed_s": round(now - t0, 1),
                            "last_power": power,
                            "max_power_seen": max_power_seen,
                            "build_done": done_cnt,
                            "texts": texts[:8],
                            "snapshot": snap,
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
                return

        done_cnt = sum(1 for item in build_plan if item[3])
        if now - last_log >= 4.0:
            if power is None:
                power = read_power(bgr)
                if power is not None:
                    max_power_seen = max(max_power_seen, power)
            print(
                f"[{now - t0:5.1f}s] power={power} max_power={max_power_seen} "
                f"build={done_cnt}/{len(build_plan)} hold={holding_999}",
                flush=True,
            )
            last_log = now

        # Pick first ready task among the next 9 pending items (parallel across Cards 1, 5, 2, 3!)
        pending = [item for item in build_plan if not item[3]]
        if pending:
            acted = False
            for item in pending[:9]:
                cid, r, c, _ = item
                need = min_cost.get(cid, 60)
                if power is not None and power < need:
                    continue
                if (now - last_card_ok.get(cid, 0.0)) < 1.8:
                    continue
                if (now - last_card_try.get(cid, 0.0)) < 0.55:
                    continue

                v_before = card_brightness(bgr, cid)
                # Card is dimmed (on cooldown or unaffordable) when brightness < 66
                if v_before < 66.0:
                    continue

                last_card_try[cid] = now
                drag_card(cid, r, c, dur_ms=190)
                time.sleep(0.11)
                bgr_after = grabber.grab()
                v_after = card_brightness(bgr_after, cid)
                # Strict card-brightness drop check (eliminates false positives from grid animation!)
                if (v_after < v_before * 0.85) or (v_before - v_after >= 14.0):
                    item[3] = True
                    last_card_ok[cid] = time.time()
                    print(
                        f"  [+] t={now - t0:4.1f}s card={cid} -> ({r},{c}) v={v_before:.0f}->{v_after:.0f}",
                        flush=True,
                    )
                    acted = True
                    break
            if not acted:
                time.sleep(0.14)
        else:
            if not holding_999:
                holding_999 = True
                print(f"[{now - t0:5.1f}s] Build complete ({len(build_plan)}/{len(build_plan)})! Holding spending to hit 999 power...", flush=True)
            time.sleep(0.6)

    bgr = grabber.grab()
    snap = save_debug_frame(bgr, "bangboo_end.jpg")
    done_cnt = sum(1 for item in build_plan if item[3])
    print(json.dumps({"mode": "power999", "ended_state": "timeout", "max_power_seen": max_power_seen, "build_done": done_cnt, "snapshot": snap}, ensure_ascii=False))


def _execute_verified_plan(
    grabber: FastScreenGrabber,
    plan: list[list],
    timeout_s: float = 180.0,
    mid_snap_name: str | None = None,
    mid_snap_t: float = 35.0,
    post_cell_merges: list[tuple[int, int, int, int]] | None = None,
    spam_tacticals_after: bool = False,
    spam_tacticals_after_done: int | None = None,
    tactical_cols: tuple[int, int] = (7, 6),
    stop_on_achievement: bool = False,
) -> dict:
    """Generic strict-brightness non-blocking drag executor for Endless Mode rounds."""
    t0 = time.time()
    last_log = 0.0
    last_state_check = 0.0
    saved_mid = False
    merges_done = False
    ach_seen = None
    last_card_ok: dict[int, float] = {}
    last_card_try: dict[int, float] = {}
    last_tac_drop = 0.0
    tac_drops = 0

    def card_brightness(img: np.ndarray, cid: int) -> float:
        cx = CARD_X[cid]
        return float(img[CARD_Y - 55 : CARD_Y + 25, cx - 45 : cx + 45].mean())

    while time.time() - t0 < timeout_s:
        nav_ctrl.ensure_can_control()
        bgr = grabber.grab()
        now = time.time()

        if mid_snap_name and not saved_mid and (now - t0) >= mid_snap_t:
            save_debug_frame(bgr, mid_snap_name)
            saved_mid = True

        pil_im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        ach = obs_mod.detect_achievement_banner(pil_im, auto_save=True)
        if ach and ach.get("detected"):
            ach_seen = ach
            print(f"[ACHIEVEMENT] {json.dumps(ach, ensure_ascii=False)}", flush=True)
            if stop_on_achievement:
                snap = save_debug_frame(bgr, "bangboo_end.jpg")
                return {
                    "ended_state": "achievement",
                    "elapsed_s": round(now - t0, 1),
                    "done": sum(1 for x in plan if x[-1]),
                    "total": len(plan),
                    "tac_drops": tac_drops,
                    "achievement": ach_seen,
                    "snapshot": snap,
                }

        if now - last_state_check >= 1.8:
            last_state_check = now
            state, texts = check_end_or_prep(bgr)
            if state != "battle":
                snap = save_debug_frame(bgr, "bangboo_end.jpg")
                return {
                    "ended_state": state,
                    "elapsed_s": round(now - t0, 1),
                    "done": sum(1 for x in plan if x[-1]),
                    "total": len(plan),
                    "tac_drops": tac_drops,
                    "achievement": ach_seen,
                    "texts": texts[:8],
                    "snapshot": snap,
                }

        done_cnt = sum(1 for x in plan if x[-1])
        if now - last_log >= 4.0:
            print(
                f"[{now - t0:5.1f}s] plan={done_cnt}/{len(plan)} merges={merges_done} tac_drops={tac_drops}",
                flush=True,
            )
            last_log = now

        # Optionally interleave Tactical drops right alongside setup once enough economy/wall exists
        if (
            spam_tacticals_after_done is not None
            and done_cnt >= spam_tacticals_after_done
            and (now - last_tac_drop) >= 3.2
        ):
            last_tac_drop = now
            row = (tac_drops // 2) % 5 + 1
            c_res, c_bag = tactical_cols
            drag_tactical(2, row, c_res, dur_ms=200)  # 共鸣布 (60)
            time.sleep(0.10)
            drag_tactical(1, row, c_bag, dur_ms=200)  # 纸袋布 (80)
            tac_drops += 2
            print(f"  [T] t={now - t0:4.1f}s dropped tacticals on row {row} cols ({c_res},{c_bag}) (total={tac_drops})", flush=True)

        # Partition pending items up to the first uncompleted "merge" barrier
        pending_all = [item for item in plan if not item[-1]]
        if pending_all:
            first = pending_all[0]
            if first[0] == "merge":
                _, r1, c1, r2, c2, _ = first
                time.sleep(0.35)
                print(f"  [M] t={now - t0:4.1f}s merge ({r1},{c1}) -> ({r2},{c2})", flush=True)
                drag_cell(r1, c1, r2, c2, dur_ms=260)
                time.sleep(0.45)
                first[-1] = True
                continue
            if first[0] == "place4":
                _, r, c, _ = first

                def card_sat(img: np.ndarray, cx: int) -> float:
                    crop = img[CARD_Y - 55 : CARD_Y + 25, cx - 45 : cx + 45]
                    return float(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 1].mean())

                def has_4star_popup(img: np.ndarray) -> tuple[bool, tuple[float, float, float, float]]:
                    s1, s2, s3, sm = (
                        card_sat(img, CARD_X[1]),
                        card_sat(img, CARD_X[2]),
                        card_sat(img, CARD_X[3]),
                        card_sat(img, 1280),
                    )
                    return (s1 < 30.0 and s2 < 30.0 and s3 < 30.0 and sm >= 55.0), (s1, s2, s3, sm)

                # Wait up to 7.5s for HSV-verified 4* center popup (flat grey side bar sat ~18 vs colorful cards sat ~62-94)
                t_wait = time.time()
                appeared = False
                last_sat = (0.0, 0.0, 0.0, 0.0)
                while time.time() - t_wait < 7.5:
                    bgr_w = grabber.grab()
                    appeared, last_sat = has_4star_popup(bgr_w)
                    if appeared:
                        break
                    time.sleep(0.15)
                if not appeared:
                    print(
                        f"  [4*] t={now - t0:4.1f}s card_appeared=False sat={tuple(round(v, 1) for v in last_sat)}; skipping center drag",
                        flush=True,
                    )
                    first[-1] = True
                    continue
                time.sleep(0.35)
                fallback_cells = [(r, c), (r, c), (3, 3), (3, 2), (3, 4), (2, 3), (4, 3), (2, 4)]
                print(
                    f"  [4*] t={now - t0:4.1f}s card_appeared=True sat={tuple(round(v, 1) for v in last_sat)}; dragging (1280,1225) -> ({r},{c})",
                    flush=True,
                )
                for attempt in range(1, 7):
                    ar, ac = fallback_cells[min(attempt - 1, len(fallback_cells) - 1)]
                    tx, ty = grid_xy(ar, ac)
                    fast_drag(1280, 1225, tx, ty, dur_ms=300)
                    time.sleep(0.50)
                    bgr_chk1 = grabber.grab()
                    s1a, s2a, s3a = card_sat(bgr_chk1, CARD_X[1]), card_sat(bgr_chk1, CARD_X[2]), card_sat(bgr_chk1, CARD_X[3])
                    time.sleep(0.40)
                    bgr_chk2 = grabber.grab()
                    s1b, s2b, s3b = card_sat(bgr_chk2, CARD_X[1]), card_sat(bgr_chk2, CARD_X[2]), card_sat(bgr_chk2, CARD_X[3])
                    print(
                        f"  [4*] attempt {attempt} sat1=({s1a:.0f},{s2a:.0f},{s3a:.0f}) sat2=({s1b:.0f},{s2b:.0f},{s3b:.0f})",
                        flush=True,
                    )
                    # Check ONLY that colorful bottom cards restored on 2 consecutive frames (sat >= 35)!
                    if (s1a >= 35.0 or s2a >= 35.0 or s3a >= 35.0) and (s1b >= 35.0 or s2b >= 35.0 or s3b >= 35.0):
                        break
                    time.sleep(0.30)
                first[-1] = True
                continue

            # Collect drag items before the next merge/place4 barrier
            batch = []
            for it in pending_all:
                if it[0] in ("merge", "place4"):
                    break
                batch.append(it)
            acted = False
            for item in batch[:8]:
                cid, r, c, _ = item
                if (now - last_card_ok.get(cid, 0.0)) < 1.8:
                    continue
                if (now - last_card_try.get(cid, 0.0)) < 0.55:
                    continue
                v_before = card_brightness(bgr, cid)
                if v_before < 66.0:
                    continue
                last_card_try[cid] = now
                drag_card(cid, r, c, dur_ms=190)
                time.sleep(0.11)
                bgr_after = grabber.grab()
                v_after = card_brightness(bgr_after, cid)
                if (v_after < v_before * 0.85) or (v_before - v_after >= 14.0):
                    item[-1] = True
                    last_card_ok[cid] = time.time()
                    print(
                        f"  [+] t={now - t0:4.1f}s card={cid} -> ({r},{c}) v={v_before:.0f}->{v_after:.0f}",
                        flush=True,
                    )
                    acted = True
                    break
            if not acted:
                time.sleep(0.14)
        else:
            if post_cell_merges and not merges_done:
                merges_done = True
                time.sleep(0.4)
                for r1, c1, r2, c2 in post_cell_merges:
                    print(f"  [M] merge cell ({r1},{c1}) -> ({r2},{c2})", flush=True)
                    drag_cell(r1, c1, r2, c2, dur_ms=260)
                    time.sleep(0.35)
                continue
            if spam_tacticals_after and (now - last_tac_drop) >= 3.0:
                last_tac_drop = now
                row = (tac_drops // 2) % 5 + 1
                c_res, c_bag = tactical_cols
                drag_tactical(2, row, c_res, dur_ms=200)  # 共鸣布 (60)
                time.sleep(0.10)
                drag_tactical(1, row, c_bag, dur_ms=200)  # 纸袋布 (80)
                tac_drops += 2
                print(f"  [T] t={now - t0:4.1f}s dropped both tacticals on row {row} (total={tac_drops})", flush=True)
            else:
                time.sleep(0.5)

    bgr = grabber.grab()
    snap = save_debug_frame(bgr, "bangboo_end.jpg")
    return {
        "ended_state": "timeout",
        "elapsed_s": round(time.time() - t0, 1),
        "done": sum(1 for x in plan if x[-1]),
        "total": len(plan),
        "tac_drops": tac_drops,
        "achievement": ach_seen,
        "snapshot": snap,
    }


def run_army12_r3(args):
    """[v4 Round 1] Build 5 Plug + 5 Dart (R2/R3 at 2*) + 5 Fruit (R2/R3 at 2*) cleanly before Round 1 ends!"""
    grabber = FastScreenGrabber()
    if args.from_computer or args.select_deck:
        # Card 1: 插头(40), Card 2: 果核(100), Card 3: 飞靶(60), Card 4: 幽浮(40), Card 5: 探员(120)
        navigate_to_endless_prep(
            combat_slots=[1, 5, 7, 3],
            tactical_slots=[2, 4],  # 纸袋布 + 共鸣布
            from_computer=args.from_computer,
            start_battle=True,
        )
    elif args.start_only:
        safe_click(*COORD_START_BATTLE, post_sleep=1.5)

    # Only 19 drags (finishes ~52s, well before Round 1 clears at ~75s!):
    # Leaves 5 Plug (Col 1) + 5 Dart (Col 2, R2/R3 2*) + 5 Fruit (Col 3, R2/R3 2*) = 15 units
    plan = [
        # Immediate 5-lane cover: Plug(1) + Dart(3)
        [1, 3, 1, False], [3, 3, 2, False],
        [1, 2, 1, False], [3, 2, 2, False],
        [1, 4, 1, False], [3, 4, 2, False],
        [1, 1, 1, False], [3, 1, 2, False],
        [1, 5, 1, False], [3, 5, 2, False],
        # Add Col 3 Fruit(2) on all 5 rows
        [2, 3, 3, False], [2, 2, 3, False],
        [2, 4, 3, False], [2, 1, 3, False], [2, 5, 3, False],
        # Upgrade (2,2)&(3,2) Dart -> 2* and (2,3)&(3,3) Fruit -> 2*
        [3, 2, 2, False], [3, 3, 2, False],
        [2, 2, 3, False], [2, 3, 3, False],
    ]
    res = _execute_verified_plan(
        grabber,
        plan,
        timeout_s=args.timeout,
        mid_snap_name="bangboo_r1_mid.jpg",
        mid_snap_t=55.0,
    )
    res["mode"] = "army12_r1"
    print(json.dumps(res, ensure_ascii=False), flush=True)


def run_army12_r2(args):
    """[v4 Round 2] Fuse verified 4* (Fruit+Dart) at (3,3), keep all 5 lanes strong, place Ghost & Agent -> 6 types + banked power!"""
    grabber = FastScreenGrabber()
    if args.start_only:
        safe_click(*COORD_START_BATTLE, post_sleep=1.5)

    # Ends Round 2 with 6 distinct types: Plug, Dart, Fruit, Agent, Ghost, 4* (Fruit+Dart)
    # Guaranteed empty for Round 3: (1,4), (3,4), (5,4), (3,5), (5,5), Col 6-7
    plan = [
        # Step 1 (t=1s): Merge 2*+2* -> 3* Dart(3,2), 2*+2* -> 3* Fruit(3,3), 3*+3* -> 4* (auto-placed on 3,3!)
        ["merge", 2, 2, 3, 2, False],
        ["merge", 2, 3, 3, 3, False],
        ["merge", 3, 2, 3, 3, False],
        ["place4", 3, 3, False],
        # Step 2: Replant Row 2 defense (Dart at (2,2), Fruit at (2,3)) + Agent(5) at (4,4) + Ghost(4) at (3,2)
        [3, 2, 2, False],
        [2, 2, 3, False],
        [4, 3, 2, False],
        [5, 4, 4, False],
        # Step 3: Upgrade Plugs & Ghost for rock-solid survival while banking 900+ power
        [1, 2, 1, False],
        [1, 3, 1, False],
        [4, 3, 2, False],
    ]
    res = _execute_verified_plan(
        grabber,
        plan,
        timeout_s=args.timeout,
        mid_snap_name="bangboo_r2_mid.jpg",
        mid_snap_t=30.0,
    )
    res["mode"] = "army12_r2"
    print(json.dumps(res, ensure_ascii=False), flush=True)


def run_army12_r4(args):
    """[v4 Round 3] Swap to [Ghost, Shield, RedCap, Healer], fuse verified 4* (RedCap+Healer), replant both + drop BOTH tacticals -> 12 types!"""
    grabber = FastScreenGrabber()
    if args.swap_deck:
        # From Round 2 deck [1:果核, 5:飞靶, 7:幽浮, 3:探员]: keep 7:幽浮 checked, swap [1,5,3] -> [2:纸壳, 4:赤红, 6:阿饭]
        for idx in [1, 5, 3]:
            safe_click(*PREP_COMBAT[idx], post_sleep=0.25)
        for idx in [2, 4, 6]:
            safe_click(*PREP_COMBAT[idx], post_sleep=0.25)
        safe_click(*COORD_START_BATTLE, post_sleep=1.5)
    elif args.start_only:
        safe_click(*COORD_START_BATTLE, post_sleep=1.5)

    # Verified card order: 1=Plug(40), 2=Ghost(40), 3=Shield(80), 4=RedCap(80), 5=Healer(80)
    # Empty cells guaranteed: (1,4), (3,4), (5,4), (3,5), (5,5)
    plan = [
        # Place Shield (#7), RedCap (#8), Healer (#9)
        [3, 1, 4, False],
        [4, 3, 4, False],
        [5, 5, 4, False],
        # Build 2* RedCap at (3,4) and (3,5), and 2* Healer at (5,4) and (5,5)
        [4, 3, 4, False],
        [5, 5, 4, False],
        [4, 3, 5, False],
        [5, 5, 5, False],
        [4, 3, 5, False],
        [5, 5, 5, False],
        # Merge into 3* RedCap(3,4) + 3* Healer(5,4) -> 4* #2 at (3,4)! (#10)
        ["merge", 3, 5, 3, 4, False],
        ["merge", 5, 5, 5, 4, False],
        ["merge", 5, 4, 3, 4, False],
        ["place4", 3, 4, False],
        # Replant 1* RedCap at (3,5) and 1* Healer at (5,4) -> 10/10 combat Bangboos!
        [4, 3, 5, False],
        [5, 5, 4, False],
    ]
    res = _execute_verified_plan(
        grabber,
        plan,
        timeout_s=args.timeout,
        mid_snap_name="bangboo_r3_final.jpg",
        mid_snap_t=36.0,
        spam_tacticals_after=True,
        tactical_cols=(7, 6),
        stop_on_achievement=True,
    )
    res["mode"] = "army12_r3_final"
    print(json.dumps(res, ensure_ascii=False), flush=True)


def run_tactical20(args):
    """Build Plugboos + 0-DPS Shield/Healer wall and continuously drop Tactical Bangboos (纸袋布 + 共鸣布) for 20 kills."""
    grabber = FastScreenGrabber()
    if args.retry:
        # Click 「重新挑战」 on game_over modal to reach clean 0/4 0/2 Round 1 prep
        safe_click(1515, 1135, post_sleep=2.0)
    if args.from_computer or args.select_deck or args.retry:
        # Card 1: 插头布(40), Card 2: 纸壳布(80, shield tank), Card 3: 头盔布(80, healer), Card 4: 咔嚓仔(80, stun), Card 5: 幽灵布(40)
        navigate_to_endless_prep(
            combat_slots=[2, 6, 4, 7],
            tactical_slots=[2, 4],  # 纸袋布 + 共鸣布
            from_computer=args.from_computer,
            start_battle=True,
        )
    elif args.start_only:
        safe_click(*COORD_START_BATTLE, post_sleep=1.5)

    # 0-DPS immortal stall wall: Col 1 Plugboos (2-star) + Col 3 Shield walls (2-star) + Col 2 Healers
    # Tacticals start dropping onto Col 4-5 right after the first 6 placements!
    plan = [
        [1, 3, 1, False], [2, 3, 3, False],
        [1, 2, 1, False], [2, 2, 3, False],
        [1, 4, 1, False], [2, 4, 3, False],
        [1, 1, 1, False], [2, 1, 3, False],
        [1, 5, 1, False], [2, 5, 3, False],
        # Upgrade Plugboos to 2-star + plant Col 2 Healers (Card 3)
        [1, 3, 1, False], [3, 3, 2, False],
        [1, 2, 1, False], [3, 2, 2, False],
        [1, 4, 1, False], [3, 4, 2, False],
        [1, 1, 1, False], [3, 1, 2, False],
        [1, 5, 1, False], [3, 5, 2, False],
        # Upgrade Col 3 Shields to 2-star so nothing ever breaks through
        [2, 3, 3, False], [2, 2, 3, False], [2, 4, 3, False], [2, 1, 3, False], [2, 5, 3, False],
    ]
    res = _execute_verified_plan(
        grabber,
        plan,
        timeout_s=args.timeout,
        mid_snap_name="bangboo_tac_mid.jpg",
        mid_snap_t=40.0,
        spam_tacticals_after=True,
        spam_tacticals_after_done=6,
        tactical_cols=(5, 4),
        stop_on_achievement=False,
    )
    res["mode"] = "tactical20"
    print(json.dumps(res, ensure_ascii=False), flush=True)


def run_ops(args):
    """Execute explicit sequence of battle drags: card:idx,r,c | tac:idx,r,c | cell:r1,c1,r2,c2 | sleep:ms | click:x,y"""
    grabber = FastScreenGrabber()
    for tok in args.ops:
        nav_ctrl.ensure_can_control()
        parts = tok.split(":")
        op = parts[0].lower()
        if op == "card":
            cid, r, c = [int(x) for x in parts[1].split(",")]
            drag_card(cid, r, c)
        elif op == "tac":
            tid, r, c = [int(x) for x in parts[1].split(",")]
            drag_tactical(tid, r, c)
        elif op == "cell":
            r1, c1, r2, c2 = [int(x) for x in parts[1].split(",")]
            drag_cell(r1, c1, r2, c2)
        elif op == "click":
            x, y = [int(x) for x in parts[1].split(",")]
            safe_click(x, y)
        elif op == "sleep":
            time.sleep(int(parts[1]) / 1000.0)
        else:
            raise ValueError(f"Unknown op: {tok}")
    bgr = grabber.grab()
    state, texts = check_end_or_prep(bgr)
    power = read_power(bgr)
    snap = save_debug_frame(bgr, "bangboo_end.jpg")
    print(json.dumps({"mode": "ops", "state": state, "power": power, "texts": texts[:6], "snapshot": snap}, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description="Bangboo TD local automation script")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("power999")
    p1.add_argument("--from-computer", action="store_true")
    p1.add_argument("--select-deck", action="store_true")
    p1.add_argument("--start-only", action="store_true")
    p1.add_argument("--hold-only", action="store_true")
    p1.add_argument("--timeout", type=int, default=210)

    p2 = sub.add_parser("tactical20")
    p2.add_argument("--from-computer", action="store_true")
    p2.add_argument("--select-deck", action="store_true")
    p2.add_argument("--retry", action="store_true")
    p2.add_argument("--start-only", action="store_true")
    p2.add_argument("--timeout", type=int, default=210)

    p3 = sub.add_parser("army12_r1")
    p3.add_argument("--from-computer", action="store_true")
    p3.add_argument("--select-deck", action="store_true")
    p3.add_argument("--start-only", action="store_true")
    p3.add_argument("--timeout", type=int, default=210)

    p3b = sub.add_parser("army12_r2")
    p3b.add_argument("--start-only", action="store_true")
    p3b.add_argument("--timeout", type=int, default=210)

    p4 = sub.add_parser("army12_r3")
    p4.add_argument("--swap-deck", action="store_true")
    p4.add_argument("--start-only", action="store_true")
    p4.add_argument("--timeout", type=int, default=180)

    p5 = sub.add_parser("ops")
    p5.add_argument("ops", nargs="+")

    args = p.parse_args()
    if args.cmd == "power999":
        run_power999(args)
    elif args.cmd == "tactical20":
        run_tactical20(args)
    elif args.cmd == "army12_r1":
        run_army12_r3(args)
    elif args.cmd == "army12_r2":
        run_army12_r2(args)
    elif args.cmd == "army12_r3":
        run_army12_r4(args)
    elif args.cmd == "ops":
        run_ops(args)


if __name__ == "__main__":
    main()
