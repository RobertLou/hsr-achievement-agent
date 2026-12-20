"""Automated high-speed combat loop for 千冶·刃 achievements in Feixiao Echo of War (Diff VI):
- 4075305 万劫不复: cast 6 Enhanced Ults during a single 【无量忿怒】
- 4075302 刀声剑声打铁声，声声入耳: drop 千冶·刃 to 1 HP (shielded, no healing), overstack 【刃下，归葬】 to >=36/9 (or >=27/9), then trigger Hyacine (风堇) Ult/E heal to fire 4x in 1 turn!

Assumes default lineup already in combat:
  Slot 1: 停云 (Tingyun - Energy battery, default targets highest ATK = 千冶·刃)
  Slot 2: 风堇 (Hyacine - Basic ONLY until heal_armed, then Ult/E!)
  Slot 3: 砂金 / 丹恒·腾荒 (Shielder - E whenever SP >= 1)
  Slot 4: 支援 千冶·刃 (Blade SP - Ult whenever ready, E if lit else Q)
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

import numpy as np
from loop_runner import HSRLoopContext
import observe as obs_mod


def ocr_text_in_roi(im, roi: tuple[int, int, int, int]) -> str:
    x1, y1, x2, y2 = roi
    crop = im.crop((x1, y1, x2, y2))
    ocr = obs_mod._get_ocr()
    res, _ = ocr(np.array(crop))
    if not res:
        return ""
    return " ".join(str(t).strip() for _, t, s in res if float(s) >= 0.35)


def parse_hp(text: str) -> int | None:
    digits = re.findall(r"\d+", text.replace(",", ""))
    if not digits:
        return None
    # Take the first numeric token
    try:
        return int(digits[0])
    except Exception:
        return None


def parse_stacks(text: str) -> int | None:
    """Parse Blade SP 'x/9' stack badge (OCR often reads '/' as '7', '1', '|', or '/')."""
    s = text.strip().replace(" ", "")
    if not s:
        return None
    # Exact slash pattern first: e.g. 27/9, 36/9, 4/9
    m = re.search(r"(\d{1,3})[/|\\](\d)", s)
    if m and m.group(2) == "9":
        return int(m.group(1))
    # Common RapidOCR misread of '/' as '7' before '9': e.g. '479' -> 4, '3679' -> 36, '2779' -> 27
    m2 = re.match(r"^(\d{1,2})[71](\d)$", s)
    if m2 and m2.group(2) == "9":
        return int(m2.group(1))
    # Fallback: plain 1-2 digits ending with 9 if len>=3
    if len(s) >= 2 and s.endswith("9") and s[:-1].isdigit():
        val = int(s[:-1])
        if val <= 99:
            return val
    return None


def slot_hp_roi(slot: int) -> tuple[int, int, int, int]:
    # Empirically calibrated at 2560x1440:
    # Slot 1: x~415, Slot 2: x~715, Slot 3: x~1023, Slot 4: x~1316, y~1274
    cx = {1: 415, 2: 715, 3: 1020, 4: 1316}[slot]
    return (cx - 75, 1245, cx + 80, 1305)


def slot_stack_roi(slot: int) -> tuple[int, int, int, int]:
    # Badge sits ~120px left of HP number: Slot 4 x~1197, y~1264
    cx = {1: 295, 2: 595, 3: 900, 4: 1197}[slot]
    return (cx - 65, 1228, cx + 60, 1295)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ty-slot", type=int, default=1)
    ap.add_argument("--healer-slot", type=int, default=2)
    ap.add_argument("--shield-slot", type=int, default=3)
    ap.add_argument("--blade-slot", type=int, default=4)
    ap.add_argument("--target-stacks", type=int, default=36, help="Stacks to reach at 1 HP before triggering heal")
    ap.add_argument("--fallback-stacks", type=int, default=27, help="Fallback stacks if fight lasts > fallback-s")
    ap.add_argument("--fallback-s", type=int, default=240)
    ap.add_argument("--max-s", type=int, default=480)
    ap.add_argument("--no-heal", action="store_true", help="Never heal (for 4075301 1 HP clear)")
    ap.add_argument("--low-dmg", action="store_true", help="Disable Shielder Ult & Tingyun E buff to avoid killing Boss before 36 stacks")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    t0 = time.time()
    blade_ults = 0
    ty_ults = 0
    turns = 0
    nc = 0
    heal_armed = False
    heal_fired_at: float | None = None
    min_blade_hp = 999999
    max_blade_stacks = 0
    ach_hits = 0
    last_ocr_t = 0.0
    blade_hp: int | None = None
    blade_stacks: int | None = None
    overstack_hits = 0
    high_stack_hits = 0
    speed_tries = 0
    auto_off_confirmed = False
    auto_streak = 0
    last_ult_try: dict[int, float] = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
    last_turn_slot: int | None = None
    same_slot_streak = 0

    def is_truly_ready(c_dict: dict, slot_idx_1based: int, cooldown_s: float = 10.0) -> bool:
        now_t = time.time()
        if (now_t - last_ult_try.get(slot_idx_1based, 0.0)) < cooldown_s:
            return False
        scores = c_dict.get("ult_scores") or []
        if slot_idx_1based - 1 < len(scores):
            sc = scores[slot_idx_1based - 1]
            # Strict check prevents Blade SP's glowing red/fire icon (ring_hi~0.18, p90~247) from false-firing!
            if sc.get("p90", 0) < 252.0 or sc.get("ring_hi", 0) < 0.26:
                return False
        ur = c_dict.get("ult_ready") or []
        return slot_idx_1based - 1 < len(ur) and bool(ur[slot_idx_1based - 1])

    def p(msg: str):
        print(f"[{time.time()-t0:5.1f}s] {msg}", flush=True)

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        p(
            f"START blade_loop ty={args.ty_slot} healer={args.healer_slot} "
            f"shield={args.shield_slot} blade={args.blade_slot} "
            f"target_stacks={args.target_stacks} max_s={args.max_s}"
        )
        while time.time() - t0 < args.max_s:
            ctx.ensure_safe()
            im = ctx.grab_pil()
            c = obs_mod.detect_combat_state(im)
            ach = ctx.check_ach(im)
            if ach and ach.get("detected"):
                raw_ach = str(ach.get("text") or "")
                if any(k in raw_ach for k in ("达成", "成就", "刀声", "打铁", "声声", "已解锁")):
                    ach_hits += 1
                    p(f"TRUE ACHIEVEMENT_BANNER detected (#{ach_hits}): {raw_ach}")
                else:
                    p(f"Ignored false gold-flash banner: '{raw_ach}'")

            if not c or not c.get("in_combat"):
                nc += 1
                if nc >= 12:
                    p(f"Combat ended (not in_combat x{nc})")
                    break
                time.sleep(1.5)
                continue
            nc = 0

            # Enforce manual ONLY before manual mode is confirmed (or after 3 consecutive non-turn auto_battle reads)
            # Prevents Ult animation gold-glow OCR false positives from pressing 'v' and accidentally ENABLING auto-battle
            # (which previously made Natasha auto-heal 921 HP Blade back to 3357 HP!).
            if c.get("our_turn") and not c.get("auto_battle"):
                auto_off_confirmed = True
                auto_streak = 0
            if c.get("auto_battle"):
                auto_streak += 1
                need_streak = 1 if not auto_off_confirmed else 4
                if auto_streak >= need_streak:
                    p(f"auto_battle=True (streak={auto_streak}, confirmed={auto_off_confirmed}) -> key:v")
                    ctx.key("v", post_ms=900)
                    auto_streak = 0
                    continue
            else:
                auto_streak = 0
            want_2x = not heal_armed
            if bool(c.get("speed_2x")) != want_2x and speed_tries < 2:
                speed_tries += 1
                p(f"speed_2x={c.get('speed_2x')} -> key:b (want_2x={want_2x}, try={speed_tries})")
                ctx.key("b", post_ms=650)
                continue

            now = time.time()
            if now - last_ocr_t >= 2.2:
                last_ocr_t = now
                hp_raw = ocr_text_in_roi(im, slot_hp_roi(args.blade_slot))
                st_raw = ocr_text_in_roi(im, slot_stack_roi(args.blade_slot))
                hp_v = parse_hp(hp_raw)
                st_v = parse_stacks(st_raw)
                if hp_v is not None:
                    blade_hp = hp_v
                    if hp_v < min_blade_hp:
                        min_blade_hp = hp_v
                if st_v is not None and st_v <= 59:
                    # Reject single-frame bogus OCR jumps (e.g. '5/9' misread as '51' when prev was 4)
                    if blade_stacks is None or abs(st_v - blade_stacks) <= 15 or st_v <= 12:
                        blade_stacks = st_v
                        if st_v > max_blade_stacks:
                            max_blade_stacks = st_v
                        # Overstacking past 9/9 ONLY happens when 千冶·刃 is at 1 HP (OCR may skip '1' or read noise)
                        if st_v >= 10:
                            overstack_hits += 1
                            if overstack_hits >= 2:
                                blade_hp = 1
                                min_blade_hp = 1
                        else:
                            overstack_hits = 0

                # Check if ready to arm heal for 4075302! Require 2 consecutive confirmed high-stack reads!
                if not args.no_heal and not heal_armed and blade_stacks is not None:
                    need = args.target_stacks if (now - t0) < args.fallback_s else args.fallback_stacks
                    if blade_stacks >= need and (blade_hp is None or blade_hp <= 5 or overstack_hits >= 2):
                        high_stack_hits += 1
                        if high_stack_hits >= 2:
                            heal_armed = True
                            speed_tries = 0
                            p(f"HEAL_ARMED! blade_hp={blade_hp} blade_stacks={blade_stacks} blade_ults={blade_ults} (need={need})")
                    else:
                        high_stack_hits = 0

            ult_ready = c.get("ult_ready") or [False, False, False, False]

            # 1) If heal_armed and healer Ult is ready -> FIRE HEAL NOW!
            if heal_armed and heal_fired_at is None and is_truly_ready(c, args.healer_slot, 8.0):
                last_ult_try[args.healer_slot] = time.time()
                p(f"FIRING HEALER ULT slot={args.healer_slot} at stacks={blade_stacks} hp={blade_hp}!")
                ctx.key(str(args.healer_slot), post_ms=700)
                ctx.key("space", post_ms=4800)
                heal_fired_at = time.time()
                continue

            # If heal already fired, watch 32s for 4x follow-ups + achievement banner, then exit cleanly!
            if heal_fired_at is not None and (time.time() - heal_fired_at) >= 32.0:
                p(f"Post-heal window complete (blade_ults={blade_ults}, ach_hits={ach_hits}); stopping.")
                break

            # 2) Priority: Blade SP Ult whenever truly ready!
            # IMPORTANT: Keep casting Blade Ult even at 1 HP so Blade STAYS in 【无量忿怒】
            # (proven on Feixiao Diff VI to overstack to 53/9 for 4075302 AND progress 6 Enhanced Ults for 4075305!).
            if not heal_armed and is_truly_ready(c, args.blade_slot, 9.0):
                last_ult_try[args.blade_slot] = time.time()
                blade_ults += 1
                p(f"BLADE ULT #{blade_ults} (hp={blade_hp}, stacks={blade_stacks})")
                ctx.key(str(args.blade_slot), post_ms=700)
                ctx.key("space", post_ms=4500)
                continue

            # 3) Priority: Tingyun Ult whenever truly ready -> feed Blade SP to maintain 【无量忿怒】
            if not heal_armed and is_truly_ready(c, args.ty_slot, 9.0):
                last_ult_try[args.ty_slot] = time.time()
                ty_ults += 1
                p(f"TINGYUN ULT #{ty_ults} -> Blade (default highest ATK)")
                ctx.key(str(args.ty_slot), post_ms=700)
                ctx.key("space", post_ms=4200)
                continue

            # 4) Keep Shielder Ult flowing (unless --low-dmg to avoid Dan Heng PT dragon killing Boss early!)
            if (not args.low_dmg) and is_truly_ready(c, args.shield_slot, 12.0) and not heal_armed:
                last_ult_try[args.shield_slot] = time.time()
                p(f"SHIELD ULT slot={args.shield_slot} (hp4={blade_hp}, st4={blade_stacks})")
                ctx.key(str(args.shield_slot), post_ms=700)
                ctx.key("space", post_ms=3800)
                continue
            # In --no-heal mode once Blade is ALREADY at 1 HP (<=5), also fire Slot 2 Shielder Ult to finish Boss fast!
            if args.no_heal and blade_hp is not None and blade_hp <= 5:
                if is_truly_ready(c, args.healer_slot, 10.0):
                    last_ult_try[args.healer_slot] = time.time()
                    p(f"1-HP FINISHER ULT slot={args.healer_slot} (hp4={blade_hp})")
                    ctx.key(str(args.healer_slot), post_ms=700)
                    ctx.key("space", post_ms=3800)
                    continue

            if not c.get("our_turn"):
                time.sleep(0.8)
                continue

            s = c.get("active_slot")
            sp = c.get("sp_count")
            if sp is None:
                sp = 2
            if not s:
                # Fallback if active_slot is None during Blade's 1-HP turn: press Q + space after 2 retries!
                same_slot_streak += 1
                if same_slot_streak >= 3:
                    p(f"FALLBACK active_slot=None -> Q,space (hp4={blade_hp}, st4={blade_stacks})")
                    ctx.key("q", post_ms=420)
                    ctx.key("space", post_ms=1500)
                    same_slot_streak = 0
                else:
                    time.sleep(0.6)
                continue

            turns += 1
            if s == last_turn_slot:
                same_slot_streak += 1
            else:
                last_turn_slot = s
                same_slot_streak = 1

            # Anti-stuck fallback: if same slot repeated >=3 times (e.g. E blocked/disabled), force Q + space!
            if same_slot_streak >= 3:
                p(f"T{turns} UNSTUCK(s{s}, streak={same_slot_streak}) -> Q,space (hp4={blade_hp}, st4={blade_stacks})")
                ctx.key("q", post_ms=420)
                ctx.key("space", post_ms=1600)
                same_slot_streak = 0
                continue

            if s == args.shield_slot:
                if sp >= 1:
                    p(f"T{turns} SHIELD(s{s}) E,space (sp={sp}, hp4={blade_hp}, st4={blade_stacks}, b_ults={blade_ults})")
                    ctx.key("e", post_ms=420)
                    ctx.key("space", post_ms=1500)
                else:
                    p(f"T{turns} SHIELD(s{s}) Q,space (sp=0)")
                    ctx.key("q", post_ms=420)
                    ctx.key("space", post_ms=1400)
            elif s == args.healer_slot:
                if args.no_heal:
                    # In --no-heal mode, slot 2 is 2nd shielder (e.g. 丹恒·腾荒)
                    if sp >= 1:
                        p(f"T{turns} SHIELD2(s{s}) E,space (sp={sp}, hp4={blade_hp}, st4={blade_stacks})")
                        ctx.key("e", post_ms=420)
                        ctx.key("space", post_ms=1500)
                    else:
                        p(f"T{turns} SHIELD2(s{s}) Q,space (sp=0)")
                        ctx.key("q", post_ms=420)
                        ctx.key("space", post_ms=1400)
                elif heal_armed:
                    p(f"T{turns} HEALER(s{s}) E,space HEAL TRIGGER! (hp4={blade_hp}, st4={blade_stacks})")
                    ctx.key("e", post_ms=450)
                    ctx.key("space", post_ms=2200)
                    if heal_fired_at is None:
                        heal_fired_at = time.time()
                else:
                    p(f"T{turns} HEALER(s{s}) Q,space (no heal, hp4={blade_hp}, st4={blade_stacks})")
                    ctx.key("q", post_ms=420)
                    ctx.key("space", post_ms=1400)
            elif s == args.ty_slot:
                if (not args.low_dmg) and sp >= 2:
                    p(f"T{turns} TINGYUN(s{s}) E,space (sp={sp}, hp4={blade_hp}, st4={blade_stacks})")
                    ctx.key("e", post_ms=450)
                    ctx.key("space", post_ms=1500)
                else:
                    p(f"T{turns} TINGYUN(s{s}) Q,space (sp={sp}, low_dmg={args.low_dmg})")
                    ctx.key("q", post_ms=420)
                    ctx.key("space", post_ms=1400)
            elif s == args.blade_slot:
                p(f"T{turns} BLADE(s{s}) try E,space else Q,space (hp4={blade_hp}, st4={blade_stacks}, b_ults={blade_ults})")
                ctx.key("e", post_ms=350)
                ctx.key("space", post_ms=700)
                # Check if E was disabled (grey X) and we're still on Blade's turn
                im2 = ctx.grab_pil()
                c2 = obs_mod.detect_combat_state(im2)
                if c2 and c2.get("our_turn") and c2.get("active_slot") == args.blade_slot:
                    ctx.key("q", post_ms=350)
                    ctx.key("space", post_ms=1500)
            else:
                ctx.key("q", post_ms=420)
                ctx.key("space", post_ms=1200)

    summary = {
        "elapsed_s": round(time.time() - t0, 1),
        "turns": turns,
        "blade_ults": blade_ults,
        "ty_ults": ty_ults,
        "min_blade_hp": min_blade_hp,
        "max_blade_stacks": max_blade_stacks,
        "last_blade_hp": blade_hp,
        "last_blade_stacks": blade_stacks,
        "heal_armed": heal_armed,
        "heal_fired": heal_fired_at is not None,
        "ach_hits": ach_hits,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
