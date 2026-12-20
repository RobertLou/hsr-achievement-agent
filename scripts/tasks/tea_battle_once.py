"""
Single-battle automated runner for Forgotten Hall (回忆其一 / 回忆其二) to finish
4073406 「十万个冷知识」 (March 7th·Hunt Skill on 20 different teammates + WIN).

Precondition:
  - Game is on Forgotten Hall team/stage prep screen with 2-character team:
      Slot 1 = 三月七·巡猎 (March 7th·Hunt)
      Slot 2 = target new teammate
  - Or pass --in-stage if already inside the stage map before engaging the mob.

Flow (1 command ≈ 20-35 seconds):
  1. Click 开始挑战 (2256, 1310) -> wait -> dismiss 记忆紊流 (1280, 1250)
  2. Walk forward + left-click to engage mob directly ahead
  3. Ensure Auto-Battle is OFF; during combat:
       - Before tea cast: Slot 1 casts `skill` (double-tap `e`, auto-targets sole Slot 2!),
         Slot 2 only casts `q` (basic attack, avoids wiping mobs before tea!)
       - After tea cast: aggressively finish battle (`q` + Ults `1`/`2`) WITHOUT turning Auto-Battle ON
  4. Detect victory screen (`挑战成功` / `退出关卡`) via OCR and click `退出关卡` back to stage select
  5. Auto-captures any achievement banner (`十万个冷知识`!) via observe.py.

Usage:
  python scripts/tasks/tea_battle_once.py
  python scripts/tasks/tea_battle_once.py --in-stage
  python scripts/tasks/tea_battle_once.py --start-click 2256,1310 --max-seconds 95
"""
import argparse
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import nav_ctrl
import observe as obs_mod
from loop_runner import HSRLoopContext, find_text


def run_one_tea_battle(in_stage: bool = False, start_xy: tuple[int, int] = (2256, 1310), max_seconds: int = 95) -> dict:
    t0 = time.time()
    tea_cast = False
    turns = 0
    won = False
    exited = False
    entered_combat = False
    stopped = "TIMEOUT"

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        ctx.ensure_safe()

        # Step 1: Enter stage from team-prep screen if not already inside
        if not in_stage:
            ctx.log(f"CLICK_START {start_xy}")
            ctx.click(start_xy[0], start_xy[1], post_ms=3200)
            # Dismiss 记忆紊流 overlay if present
            ctx.click(1280, 1250, post_ms=900)
            ctx.click(1280, 1250, post_ms=700)

        # Step 2: Walk forward & attack to enter combat (up to 3 attempts)
        for attempt in range(3):
            im = ctx.grab_pil()
            _, iou = obs_mod.detect_minimap_heading(im)
            cs = obs_mod.detect_combat_state(im, heading_iou=iou, ocr_sp=False)
            if cs.get("in_combat"):
                entered_combat = True
                break
            ctx.log(f"ENGAGE_ATTEMPT #{attempt + 1}: walk forward + attack")
            ctx.key("w", hold_ms=1100, post_ms=150)
            ctx.click(1280, 720, post_ms=1800)

        # Step 3: Combat + Victory loop
        last_turn_ts = 0.0
        last_ocr_ts = 0.0
        non_combat_streak = 0
        post_auto_on = False

        while (time.time() - t0) < max_seconds:
            im = ctx.grab_pil()
            ach = ctx.check_ach(im)
            if ach.get("detected"):
                ctx.log(f"ACHIEVEMENT_POPUP: {ach.get('text')}")

            _, iou = obs_mod.detect_minimap_heading(im)
            cs = obs_mod.detect_combat_state(im, heading_iou=iou, ocr_sp=False)

            if cs.get("in_combat"):
                entered_combat = True
                non_combat_streak = 0

                # Safety: turn OFF auto-battle if detected while tea not yet cast
                if (not tea_cast) and cs.get("auto_battle"):
                    ctx.log("AUTO_BATTLE_ON_DETECTED -> press V to disable")
                    ctx.key("v", hold_ms=70, post_ms=400)
                    continue

                now = time.time()
                # Fire Ults ONLY after tea has been cast
                if tea_cast:
                    # After tea is cast, hand over to Auto-Battle (once) to finish reliably
                    if not post_auto_on:
                        if not cs.get("auto_battle"):
                            ctx.log("POST_TEA -> press V to enable auto-battle")
                            ctx.key("v", hold_ms=70, post_ms=800)
                        post_auto_on = True
                    time.sleep(0.5)
                    continue

                if cs.get("our_turn") and (now - last_turn_ts) >= 1.4:
                    slot = cs.get("active_slot")
                    turns += 1
                    if (not tea_cast) and (slot == 1 or slot is None):
                        # March 7th·Hunt is Slot 1 -> double-tap E auto-targets sole Slot 2 teammate!
                        ctx.log(f"TURN #{turns}: slot={slot} -> CAST TEA SKILL (EE)")
                        ctx.skill(gap_ms=260, post_ms=650)
                        tea_cast = True
                    else:
                        ctx.log(f"TURN #{turns}: slot={slot} tea={tea_cast} -> BASIC Q")
                        ctx.key("q", hold_ms=70, post_ms=500)
                    last_turn_ts = time.time()
                    continue

                time.sleep(0.25)
                continue

            # Not in combat: check if victory / exit modal is on screen (OCR every 1.0s)
            non_combat_streak += 1
            if (time.time() - last_ocr_ts) >= 0.9:
                last_ocr_ts = time.time()
                items = ctx.ocr_screen(im, scale=0.5, min_conf=0.45)
                all_txt = " | ".join(t for t, _, _, _ in items)

                if "挑战成功" in all_txt or "战斗胜利" in all_txt:
                    won = True

                exit_btn = find_text(items, ["退出关卡", "退出挑战", "返回"], y_range=(900, 1400))
                if exit_btn:
                    t, cx, cy, _ = exit_btn
                    ctx.log(f"CLICK_EXIT: {t!r} ({cx},{cy}) won={won}")
                    ctx.click(cx, cy, post_ms=2200)
                    exited = True
                    stopped = "WON_AND_EXITED" if won else "EXITED"
                    break

                # If back on Forgotten Hall stage select ("开始挑战" or "回顾" / "记忆")
                if entered_combat and ("开始挑战" in all_txt or "进入挑战" in all_txt):
                    exited = True
                    stopped = "BACK_ON_SELECT"
                    break

                # Dismiss any blank click prompt
                blank = find_text(items, ["点击空白处", "点击继续", "记忆紊流"])
                if blank:
                    ctx.click(1280, 1250, post_ms=600)
                    continue

                # If still in stage map after wave 1 (e.g. a 2-mob stage), stop cleanly and report
                if entered_combat and iou >= 0.45 and non_combat_streak >= 8:
                    stopped = "RETURNED_TO_STAGE_MAP"
                    break

            time.sleep(0.35)

        return {
            "ok": True,
            "stopped": stopped,
            "entered_combat": entered_combat,
            "tea_cast": tea_cast,
            "won": won,
            "exited": exited,
            "turns": turns,
            "elapsed_s": round(time.time() - t0, 1),
            "ach_hits": ctx.ach_hits,
            "logs": ctx.logs[-25:],
        }


def main():
    p = argparse.ArgumentParser(description="Run 1 automated March 7th Hunt tea battle in Forgotten Hall")
    p.add_argument("--in-stage", action="store_true", help="Already inside stage map before engaging mob")
    p.add_argument("--start-click", default="2256,1310", help="x,y of 开始挑战 button")
    p.add_argument("--max-seconds", type=int, default=95)
    args = p.parse_args()
    sx, sy = [int(v.strip()) for v in args.start_click.split(",")]
    try:
        res = run_one_tea_battle(in_stage=args.in_stage, start_xy=(sx, sy), max_seconds=args.max_seconds)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
