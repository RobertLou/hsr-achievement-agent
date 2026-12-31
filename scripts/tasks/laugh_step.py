"""Safe manual turn-stepper for 4075707 (Greedy Moon / Echo of War).

Safety guarantees:
- NEVER presses 'v' (auto-battle).
- NEVER presses '1'/'2'/'3'/'4' (ultimates).
- Uses nav_ctrl.py for all input (preserves foreground window lock & failsafe).
- Stops cleanly after max_actions, on combat end, on long wait (e.g. P2 roulette),
  or when Boss phase dot count changes.
"""
import argparse
import json
import os
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPT_DIR)
import observe  # noqa: E402
import ui_coords  # noqa: E402
import numpy as np  # noqa: E402
from PIL import ImageGrab  # noqa: E402


def run_nav(*cmds: str) -> dict:
    res = subprocess.run(
        [sys.executable, os.path.join(SCRIPT_DIR, "nav_ctrl.py"), *cmds],
        capture_output=True, text=True, encoding="utf-8",
    )
    if res.returncode != 0:
        raise RuntimeError(f"nav_ctrl failed: {res.stderr or res.stdout}")
    return json.loads(res.stdout.strip().splitlines()[-1])


def grab_ref_frame():
    title = observe.get_foreground_title()
    is_game = ("崩坏" in title) or ("Star Rail" in title)
    if not is_game:
        return None, None, title
    rect = ui_coords.get_game_rect()
    if rect:
        l, t, w, h = rect
        img = ImageGrab.grab(bbox=(l, t, l + w, t + h))
    else:
        img = ImageGrab.grab()
    arr = np.array(img)
    return img, arr, title


def estimate_boss_state(arr):
    """Estimate boss HP fraction and bright phase dots near top HP bar (2560x1440 ref)."""
    if arr is None:
        return {"hp_ratio": None, "bright_dots": None}
    h, w = arr.shape[:2]
    sx, sy = w / 2560.0, h / 1440.0

    # HP bar pinkish-red line roughly x=600..1680, y=95..112
    x1, x2 = int(600 * sx), int(1680 * sx)
    y1, y2 = int(95 * sy), int(112 * sy)
    bar = arr[y1:y2, x1:x2]
    if bar.size == 0:
        return {"hp_ratio": None, "bright_dots": None}
    r = bar[:, :, 0].astype(np.float32)
    g = bar[:, :, 1].astype(np.float32)
    b = bar[:, :, 2].astype(np.float32)
    # Pinkish-red filled HP bar: high R, relatively lower G
    filled_cols = np.mean((r > 165) & (r - g > 65), axis=0) > 0.35
    hp_ratio = round(float(np.mean(filled_cols)), 3)

    # Phase dots region (top-left of HP bar): x=575..670, y=62..88
    dx1, dx2 = int(575 * sx), int(670 * sx)
    dy1, dy2 = int(62 * sy), int(88 * sy)
    dots_roi = arr[dy1:dy2, dx1:dx2]
    bright = ((dots_roi[:, :, 0] > 210) & (dots_roi[:, :, 1] > 180) & (dots_roi[:, :, 2] > 180)).astype(np.uint8)
    # Count connected-ish horizontal peaks
    col_sum = np.sum(bright, axis=0) > 2
    count = 0
    in_run = False
    for val in col_sum:
        if val and not in_run:
            count += 1
            in_run = True
        elif not val:
            in_run = False
    return {"hp_ratio": hp_ratio, "bright_dots": count}


def save_snap():
    run_nav("sleep:50", "--save-observe")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-actions", type=int, default=6)
    ap.add_argument("--max-wait-sec", type=float, default=18.0)
    ap.add_argument("--mode", choices=["normal", "p3_stall"], default="normal")
    ap.add_argument("--ignore-phase-stop", action="store_true")
    args = ap.parse_args()

    actions = []
    start_dots = None
    phase_drop_streak = 0
    auto_streak = 0
    not_combat_since = None
    last_turn_ts = time.time()
    stop_reason = "max_actions"

    for _ in range(1200):
        pil_img, arr, title = grab_ref_frame()
        if pil_img is None:
            stop_reason = f"not_foreground:{title}"
            break
        combat = observe.detect_combat_state(pil_img)
        bs = estimate_boss_state(arr)
        if not combat.get("in_combat"):
            # Debounce cutscenes / Aha Moment animations that briefly hide party HP bars
            if not_combat_since is None:
                not_combat_since = time.time()
            elif time.time() - not_combat_since > 10.0:
                stop_reason = "not_in_combat_10s"
                break
            time.sleep(0.4)
            continue
        not_combat_since = None
        if combat.get("auto_battle"):
            auto_streak += 1
            if auto_streak >= 3:
                stop_reason = "auto_battle_on_detected"
                break
            time.sleep(0.35)
            continue
        auto_streak = 0

        if start_dots is None and bs["bright_dots"] is not None and 1 <= bs["bright_dots"] <= 3:
            start_dots = bs["bright_dots"]

        # Debounced phase drop detection (e.g. 3 -> 2 or 2 -> 1)
        if (
            not args.ignore_phase_stop
            and len(actions) >= 1
            and start_dots is not None
            and bs["bright_dots"] is not None
            and 1 <= bs["bright_dots"] < start_dots
            and combat.get("our_turn")
        ):
            phase_drop_streak += 1
            if phase_drop_streak >= 2:
                stop_reason = f"phase_changed:{start_dots}->{bs['bright_dots']}"
                break
            time.sleep(0.4)
            continue
        else:
            phase_drop_streak = 0

        if not combat.get("our_turn"):
            if time.time() - last_turn_ts > args.max_wait_sec:
                stop_reason = f"wait_timeout_{args.max_wait_sec}s"
                break
            time.sleep(0.35)
            continue

        last_turn_ts = time.time()
        slot = combat.get("active_slot")
        sp = combat.get("sp_count")
        if slot is None:
            time.sleep(0.3)
            continue

        # Choose safe key (NEVER 'v', NEVER '1'-'4')
        if slot == 4:
            # Aha E: +10 laugh points!
            key = "e" if (sp is None or sp >= 1) else "q"
        elif slot == 3:
            # Pearl E: Defense/shield (0 damage!)
            key = "e" if (sp is None or sp >= 1) else "q"
        elif slot == 1:
            # Dan Heng shield when SP decent, else Q to build SP
            key = "e" if (sp is not None and sp >= 3) else "q"
        elif slot == 2:
            if args.mode == "p3_stall":
                # In P3, use E if SP >= 2 (each SP -> +1 laugh), else Q
                key = "e" if (sp is not None and sp >= 2) else "q"
            else:
                # Build SP in P1/P2
                key = "q"
        else:
            key = "q"

        # Execute action cleanly via nav_ctrl
        run_nav(f"key:{key}", "sleep:350", f"key:{key}", "sleep:900")
        actions.append({"slot": slot, "sp": sp, "key": key, "hp": bs["hp_ratio"], "dots": bs["bright_dots"]})

        if len(actions) >= args.max_actions:
            stop_reason = "max_actions"
            break

        # Wait briefly for turn transition animation
        time.sleep(1.2)
        last_turn_ts = time.time()

    save_snap()
    print(json.dumps({"stop_reason": stop_reason, "start_dots": start_dots, "actions": actions}, ensure_ascii=False))


if __name__ == "__main__":
    main()
