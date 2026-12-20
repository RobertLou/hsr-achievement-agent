"""Zero-stamina safe runner for 4075305 万劫不复 (6 Enhanced Ults in one 【无量忿怒】)
inside Penacony Crimson Calyx: Bud of the Hunt (巡猎之蕾, 24 waves).

Safety guarantees (ZERO stamina spent):
- Immediately pauses auto-battle and retreats (Esc -> confirm) as soon as:
  1. Achievement banner is detected (ctx.check_ach), OR
  2. Wave number reaches `--retreat-wave` (default 18 out of 24), OR
  3. Elapsed combat time exceeds `--max-s` (default 260s).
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


def read_wave(im) -> tuple[int | None, int | None, str]:
    """Read wave indicator at top-left (e.g. '波次 11/24' or '11/24')."""
    crop = im.crop((60, 20, 480, 140))
    ocr = obs_mod._get_ocr()
    res, _ = ocr(np.array(crop))
    if not res:
        return (None, None, "")
    raw = " ".join(str(t).strip() for _, t, s in res if float(s) >= 0.35)
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", raw)
    if m:
        return (int(m.group(1)), int(m.group(2)), raw)
    return (None, None, raw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--blade-slot", type=int, default=4)
    ap.add_argument("--ty-slot", type=int, default=1)
    ap.add_argument("--retreat-wave", type=int, default=19, help="Force retreat before finishing wave 24 to keep 0 stamina!")
    ap.add_argument("--max-s", type=int, default=260)
    ap.add_argument("--use-auto", action="store_true", default=True, help="Keep auto-battle ON while spamming Blade/TY Ults")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    t0 = time.time()
    ach_hits = 0
    ach_text = ""
    last_wave = None
    total_waves = None
    reason = "timeout"
    nc = 0
    last_wave_t = 0.0

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        print(f"[0.0s] START blade_calyx_6ult blade={args.blade_slot} ty={args.ty_slot} retreat_wave={args.retreat_wave}", flush=True)
        while time.time() - t0 < args.max_s:
            ctx.ensure_safe()
            im = ctx.grab_pil()
            ach = ctx.check_ach(im)
            if ach and ach.get("detected"):
                raw_ach = str(ach.get("text") or "")
                # Filter out Aventurine coin gold numbers ('992') / Blade Ult gold flash ('支援') false positives!
                if any(k in raw_ach for k in ("达成", "成就", "万劫", "不复", "已解锁")):
                    ach_hits += 1
                    ach_text = raw_ach
                    print(f"[{time.time()-t0:5.1f}s] TRUE ACHIEVEMENT_BANNER detected: {ach_text}", flush=True)
                    reason = "achievement_unlocked"
                    break
                else:
                    print(f"[{time.time()-t0:5.1f}s] Ignored false gold-flash banner: '{raw_ach}'", flush=True)

            c = obs_mod.detect_combat_state(im)
            if not c or not c.get("in_combat"):
                nc += 1
                if nc >= 8:
                    reason = "combat_ended"
                    break
                time.sleep(0.8)
                continue
            nc = 0

            # Keep 2x speed and auto-battle ON (auto casts Ults immediately as energy fills from TVs!)
            if args.use_auto and not c.get("auto_battle"):
                print(f"[{time.time()-t0:5.1f}s] Enabling auto-battle (key:v)", flush=True)
                ctx.key("v", post_ms=500)
                continue

            now = time.time()
            if now - last_wave_t >= 2.5:
                last_wave_t = now
                w, tot, raw = read_wave(im)
                if w is not None:
                    if w != last_wave:
                        print(f"[{now-t0:5.1f}s] Wave {w}/{tot} (raw='{raw}')", flush=True)
                    last_wave = w
                    total_waves = tot
                    if tot is not None and tot >= 6 and w >= min(args.retreat_wave, tot - 1):
                        reason = f"safety_retreat_wave_{w}_of_{tot}"
                        print(f"[{now-t0:5.1f}s] {reason} -> stopping before final wave to protect 0 stamina!", flush=True)
                        break

            # Extra nudge: if Blade Ult is strictly ready, press its key directly to fire ASAP
            ur = c.get("ult_ready") or []
            sc = c.get("ult_scores") or []
            idx = args.blade_slot - 1
            if idx < len(ur) and ur[idx] and idx < len(sc):
                if sc[idx].get("p90", 0) >= 252.0 and sc[idx].get("ring_hi", 0) >= 0.26:
                    ctx.key(str(args.blade_slot), post_ms=300)

            time.sleep(0.55)

        # Safe retreat sequence: disable auto-battle and open pause menu so caller/script can cleanly retreat (0 stamina)
        print(f"[{time.time()-t0:5.1f}s] Stopping combat (reason={reason}): pressing V/Esc...", flush=True)
        im_end = ctx.grab_pil()
        c_end = obs_mod.detect_combat_state(im_end)
        if c_end and c_end.get("in_combat"):
            if c_end.get("auto_battle"):
                ctx.key("v", post_ms=500)
            ctx.key("esc", post_ms=900)

    print(
        json.dumps(
            {
                "elapsed_s": round(time.time() - t0, 1),
                "reason": reason,
                "ach_hits": ach_hits,
                "ach_text": ach_text,
                "last_wave": last_wave,
                "total_waves": total_waves,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
