"""
Zero-latency micro-state-machine engine for Honkai: Star Rail (combat & minigames).

Eliminates 20-30 minute LLM turn-by-turn round-trips on repetitive loops (long-turn
Ult farming, MoC/Forgotten Hall stall fights, dice/board minigames, dialogue chains)
by running direct GDI BitBlt capture + Win32 input + observe.py detectors in-process
at 4-10 Hz, with strict foreground lock and automatic achievement-banner capture.

Built-in CLI modes:
  1. combat   : Deterministic combat loop (true white-halo Ult auto-fire, per-slot Q/E/SP policy)
  2. dialogue : Safe overworld dialogue advancer (Space/1-4 only, NEVER left-click)
  3. watch    : Passive zero-input achievement banner watcher (auto-saves 3s popups)

Library usage (for ~45-line custom minigame FSMs, see scripts/tools/template_fsm.py):
  from loop_runner import HSRLoopContext, OCRRule, run_ocr_fsm

CLI examples:
  # Stall & cast Slot 3 Ult 5 times, basic attack on all slots, auto-stop on achievement popup:
  python scripts/loop_runner.py combat --ult-slots 3 --track-ult-slot 3 --ult-count-goal 5 --stop-on-ach

  # Per-slot policy (Slot 1/2 basic, Slot 3 skill if SP>=2, Slot 4 basic; fire Ult 1,2,3):
  python scripts/loop_runner.py combat --slot-action "1:q,2:q,3:e_if_sp>=2,4:q" --ult-slots "1,2,3" --max-seconds 240

  # Safe dialogue skip until minimap returns or achievement pops:
  python scripts/loop_runner.py dialogue --choice 1 --stop-on-ach --max-seconds 90
"""
import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = os.path.join(SCRIPT_DIR, "tools")
for p in (SCRIPT_DIR, TOOLS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from win_capture import FastScreenGrabber, get_foreground_title, is_hsr_foreground
import nav_ctrl
import observe as obs_mod
import ui_coords


class HSRLoopContext:
    """In-process zero-overhead capture + safe Win32 input context for state machines."""

    def __init__(self, check_foreground: bool = True, auto_save_ach: bool = True):
        self.check_foreground = check_foreground
        self.auto_save_ach = auto_save_ach
        self.grabber = FastScreenGrabber()
        self.ach_hits: list[dict] = []
        self._last_ach_ts = 0.0
        self.logs: list[str] = []

    def close(self):
        if self.grabber:
            self.grabber.close()
            self.grabber = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def ensure_safe(self):
        if self.check_foreground:
            nav_ctrl.ensure_can_control()

    def grab_pil(self) -> Image.Image:
        if self.check_foreground and not is_hsr_foreground():
            raise nav_ctrl.NavError(f"ERR:NOT_FOREGROUND:{get_foreground_title()}")
        bgr = self.grabber.grab()
        return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))

    def check_ach(self, im: Image.Image, force_ocr: bool = False) -> dict:
        now = time.time()
        # Avoid duplicate saves of the same 3-second toast banner
        allow_save = self.auto_save_ach and ((now - self._last_ach_ts) >= 4.0)
        res = obs_mod.detect_achievement_banner(im, auto_save=allow_save, force_ocr=force_ocr)
        if res.get("detected"):
            if (now - self._last_ach_ts) >= 4.0:
                self._last_ach_ts = now
                self.ach_hits.append(res)
                self.log(f"ACHIEVEMENT_BANNER: text={res.get('text')!r} saved={res.get('saved_path')}")
        return res

    def ocr_screen(
        self,
        im: Image.Image,
        scale: float = 0.5,
        min_conf: float = 0.45,
        region: tuple[int, int, int, int] | None = None,
        ref_coords: bool = True,
    ) -> list[tuple[str, int, int, float]]:
        """
        Run local RapidOCR on full screen (downscaled for speed) or ROI.
        When ref_coords=True (default), input `region` and returned (cx, cy) are both
        in 2560x1440 reference space so callers work seamlessly on 1080p/1440p/4K & windowed clients.
        """
        img_w, img_h = im.size
        ox, oy = 0, 0
        src = im
        if region is not None:
            rx1, ry1, rx2, ry2 = region
            if ref_coords:
                x1, y1, x2, y2 = ui_coords.ref_box_to_client(rx1, ry1, rx2, ry2, img_w, img_h)
            else:
                x1, y1, x2, y2 = int(rx1), int(ry1), int(rx2), int(ry2)
            ox, oy = x1, y1
            src = im.crop((x1, y1, x2, y2))
        w, h = src.size
        if scale != 1.0:
            nw, nh = max(32, int(round(w * scale))), max(32, int(round(h * scale)))
            arr = np.array(src.resize((nw, nh), Image.BILINEAR))
            sx, sy = w / float(nw), h / float(nh)
        else:
            arr = np.array(src)
            sx, sy = 1.0, 1.0
        ocr = obs_mod._get_ocr()
        res, _ = ocr(arr)
        items: list[tuple[str, int, int, float]] = []
        if res:
            for box, txt, conf in res:
                t = txt.strip()
                c = float(conf)
                if t and c >= min_conf:
                    cx = int(round((sum(p[0] for p in box) / 4.0) * sx)) + ox
                    cy = int(round((sum(p[1] for p in box) / 4.0) * sy)) + oy
                    if ref_coords:
                        cx, cy = ui_coords.client_to_ref(cx, cy, img_w, img_h)
                    items.append((t, cx, cy, round(c, 3)))
        return items

    def log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        self.logs.append(f"[{ts}] {msg}")

    # --- Safe Input Helpers ---

    def key(self, combo: str, hold_ms: int = 70, post_ms: int = 250):
        self.ensure_safe()
        nav_ctrl.key_hold(combo, hold_ms)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def skill(self, gap_ms: int = 240, post_ms: int = 500):
        self.ensure_safe()
        nav_ctrl.key_hold("e", 70)
        time.sleep(max(50, gap_ms) / 1000.0)
        self.ensure_safe()
        nav_ctrl.key_hold("e", 70)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def click(self, x: int, y: int, btn: str = "left", hold_ms: int = 60, post_ms: int = 500):
        self.ensure_safe()
        nav_ctrl.click_at(int(x), int(y), btn=btn, hold_ms=hold_ms)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def drag(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 450, post_ms: int = 500):
        self.ensure_safe()
        nav_ctrl.drag_mouse(int(x1), int(y1), int(x2), int(y2), dur_ms=dur_ms)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)


# --- Mode 1: Deterministic Combat Micro-State-Machine ---

def parse_slot_actions(spec: str) -> dict[int, str]:
    """Parse e.g. '1:q,2:q,3:e_if_sp>=2,4:q' or 'all:q' into {1: ..., 2: ..., 3: ..., 4: ...}."""
    actions = {1: "q", 2: "q", 3: "q", 4: "q"}
    if not spec:
        return actions
    for part in spec.split(","):
        part = part.strip().lower()
        if not part or ":" not in part:
            continue
        k, v = part.split(":", 1)
        k, v = k.strip(), v.strip()
        if k in ("all", "*"):
            for s in (1, 2, 3, 4):
                actions[s] = v
        elif k.isdigit() and int(k) in (1, 2, 3, 4):
            actions[int(k)] = v
    return actions


def parse_ult_targets(spec: str) -> dict[int, list[str]]:
    """
    Parse optional post-Ult confirmation key sequences per slot.
    Example: '3:space' (confirm ally-targeted ult) or '3:a+space' -> wait, use '+' for seq keys e.g. '3:a>space'
    """
    out: dict[int, list[str]] = {}
    if not spec:
        return out
    for part in spec.split(","):
        part = part.strip().lower()
        if not part or ":" not in part:
            continue
        k, seq = part.split(":", 1)
        if k.strip().isdigit():
            out[int(k.strip())] = [s.strip() for s in seq.split(">") if s.strip()]
    return out


def decide_turn_action(policy: str, sp_count: int | None) -> str:
    """Resolve policy string ('q', 'e', 'e_if_sp>=2', 'q_if_sp<=1') into 'q' or 'e'."""
    p = policy.strip().lower()
    if p == "e":
        return "e" if (sp_count is None or sp_count >= 1) else "q"
    if p.startswith("e_if_sp>="):
        thresh = int(p.split(">=", 1)[1])
        return "e" if (sp_count is not None and sp_count >= thresh) else "q"
    if p.startswith("q_if_sp<="):
        thresh = int(p.split("<=", 1)[1])
        return "q" if (sp_count is not None and sp_count <= thresh) else "e"
    return "q"


def run_combat_loop(
    slot_actions: dict[int, str],
    ult_slots: list[int],
    ult_targets: dict[int, list[str]] | None = None,
    track_ult_slot: int | None = None,
    ult_count_goal: int = 0,
    stop_on_ach: bool = True,
    max_turns: int = 80,
    max_seconds: int = 300,
    poll_ms: int = 250,
    ult_cooldown_s: float = 3.2,
    turn_cooldown_s: float = 1.6,
) -> dict:
    """Run deterministic local combat loop using observe.py combat HUD telemetry."""
    ult_targets = ult_targets or {}
    t0 = time.time()
    turns = 0
    ult_casts = {1: 0, 2: 0, 3: 0, 4: 0}
    last_ult_ts = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
    last_turn_ts = 0.0
    out_of_combat_since: float | None = None
    stopped_reason = "MAX_SECONDS"

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        ctx.ensure_safe()
        ctx.log(f"START_COMBAT_LOOP: actions={slot_actions} ult_slots={ult_slots} goal={track_ult_slot}:{ult_count_goal}")
        while True:
            elapsed = time.time() - t0
            if elapsed >= max_seconds:
                stopped_reason = "MAX_SECONDS"
                break
            if turns >= max_turns:
                stopped_reason = "MAX_TURNS"
                break

            im = ctx.grab_pil()
            ach = ctx.check_ach(im)
            if stop_on_ach and ach.get("detected"):
                stopped_reason = "ACHIEVEMENT_DETECTED"
                break

            deg, iou = obs_mod.detect_minimap_heading(im)
            if iou >= 0.45:
                stopped_reason = "OVERWORLD_RETURNED"
                ctx.log(f"Minimap returned (iou={iou}); exiting combat loop.")
                break

            cs = obs_mod.detect_combat_state(im, heading_iou=iou, ocr_sp=True)
            if not cs.get("in_combat"):
                if out_of_combat_since is None:
                    out_of_combat_since = time.time()
                elif (time.time() - out_of_combat_since) >= 6.0:
                    stopped_reason = "COMBAT_ENDED"
                    ctx.log("No combat HUD for 6s; exiting combat loop.")
                    break
                time.sleep(poll_ms / 1000.0)
                continue
            out_of_combat_since = None

            now = time.time()

            # Priority 1: Fire true white-halo Ults for configured slots
            ult_ready = cs.get("ult_ready") or [False, False, False, False]
            fired_ult = False
            for slot in ult_slots:
                if 1 <= slot <= 4 and ult_ready[slot - 1] and (now - last_ult_ts[slot]) >= ult_cooldown_s:
                    ctx.log(f"FIRE_ULT slot={slot} (scores={cs['ult_scores'][slot-1]})")
                    ctx.key(str(slot), hold_ms=70, post_ms=500)
                    seq_keys = ult_targets.get(slot, ["space"])
                    for seq_key in seq_keys:
                        if seq_key in ("none", "skip"):
                            continue
                        ctx.key(seq_key, hold_ms=70, post_ms=400)
                    ult_casts[slot] += 1
                    last_ult_ts[slot] = time.time()
                    fired_ult = True
                    if track_ult_slot == slot and ult_count_goal > 0 and ult_casts[slot] >= ult_count_goal:
                        ctx.log(f"ULT_GOAL_REACHED slot={slot} count={ult_casts[slot]}")
                        time.sleep(2.0)
                        im2 = ctx.grab_pil()
                        ctx.check_ach(im2)
                        stopped_reason = "ULT_GOAL_REACHED"
                    break

            if stopped_reason == "ULT_GOAL_REACHED":
                break
            if fired_ult:
                time.sleep(0.8)
                continue

            # Priority 2: Execute turn action when Q/E icons confirm our_turn
            if cs.get("our_turn") and (now - last_turn_ts) >= turn_cooldown_s:
                slot = cs.get("active_slot")
                sp = cs.get("sp_count")
                policy = slot_actions.get(slot, "q") if slot else "q"
                act = decide_turn_action(policy, sp)
                turns += 1
                ctx.log(f"TURN #{turns}: slot={slot} sp={sp} policy={policy} -> {act.upper()}")
                if act == "e":
                    ctx.skill(gap_ms=240, post_ms=400)
                else:
                    ctx.key("q", hold_ms=70, post_ms=350)
                last_turn_ts = time.time()
                continue

            time.sleep(poll_ms / 1000.0)

        return {
            "ok": True,
            "mode": "combat",
            "stopped": stopped_reason,
            "elapsed_s": round(time.time() - t0, 1),
            "turns": turns,
            "ult_casts": ult_casts,
            "ach_hits": ctx.ach_hits,
            "logs": ctx.logs[-30:],
        }


# --- Mode 2: Safe Overworld Dialogue Advancer (NEVER left-clicks!) ---

def run_dialogue_loop(
    choice_key: str = "1",
    stop_on_ach: bool = True,
    max_seconds: int = 90,
    step_ms: int = 450,
) -> dict:
    """Advance dialogue safely via Space + choice key only (zero left-click basic-attack drift)."""
    t0 = time.time()
    presses = 0
    stopped_reason = "MAX_SECONDS"
    minimap_streak = 0

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        ctx.ensure_safe()
        while (time.time() - t0) < max_seconds:
            im = ctx.grab_pil()
            ach = ctx.check_ach(im)
            if stop_on_ach and ach.get("detected"):
                stopped_reason = "ACHIEVEMENT_DETECTED"
                break

            _, iou = obs_mod.detect_minimap_heading(im)
            if iou >= 0.45:
                minimap_streak += 1
                if minimap_streak >= 2:
                    stopped_reason = "MINIMAP_RETURNED"
                    break
            else:
                minimap_streak = 0

            ctx.key("space", hold_ms=65, post_ms=max(120, step_ms // 2))
            if choice_key:
                ctx.key(choice_key, hold_ms=65, post_ms=max(120, step_ms // 2))
            presses += 1

        return {
            "ok": True,
            "mode": "dialogue",
            "stopped": stopped_reason,
            "elapsed_s": round(time.time() - t0, 1),
            "presses": presses,
            "ach_hits": ctx.ach_hits,
            "logs": ctx.logs[-20:],
        }


# --- Mode 3: Passive Achievement Banner Watcher ---

def run_banner_watcher(max_seconds: int = 60, poll_ms: int = 250, stop_on_first: bool = True) -> dict:
    """Zero-input passive watcher to catch and auto-save 3-second achievement popups."""
    t0 = time.time()
    stopped_reason = "TIMEOUT"
    with HSRLoopContext(check_foreground=False, auto_save_ach=True) as ctx:
        while (time.time() - t0) < max_seconds:
            im = ctx.grab_pil()
            ach = ctx.check_ach(im)
            if stop_on_first and ach.get("detected"):
                stopped_reason = "ACHIEVEMENT_DETECTED"
                break
            time.sleep(poll_ms / 1000.0)
        return {
            "ok": True,
            "mode": "watch",
            "stopped": stopped_reason,
            "elapsed_s": round(time.time() - t0, 1),
            "ach_hits": ctx.ach_hits,
            "logs": ctx.logs[-20:],
        }


# --- Library Primitive: Declarative OCR State Machine for Minigames ---

@dataclass
class OCRRule:
    """One state-transition rule for declarative minigame FSMs."""
    name: str
    match: Callable[[list[tuple[str, int, int, float]], str, Image.Image], bool]
    action: Callable[[HSRLoopContext, list[tuple[str, int, int, float]], str, Image.Image], str | None]


def find_text(
    items: list[tuple[str, int, int, float]],
    keywords: list[str] | str,
    x_range: tuple[int, int] | None = None,
    y_range: tuple[int, int] | None = None,
) -> tuple[str, int, int, float] | None:
    """Find first OCR item matching any keyword within optional (x, y) bounds."""
    kws = [keywords] if isinstance(keywords, str) else list(keywords)
    for t, cx, cy, conf in items:
        if x_range and not (x_range[0] <= cx <= x_range[1]):
            continue
        if y_range and not (y_range[0] <= cy <= y_range[1]):
            continue
        if any(kw in t for kw in kws):
            return (t, cx, cy, conf)
    return None


def run_ocr_fsm(
    rules: list[OCRRule],
    max_steps: int = 180,
    max_seconds: int = 240,
    max_unknown: int = 8,
    unknown_sleep_s: float = 1.5,
    ocr_scale: float = 0.5,
    stop_on_ach: bool = False,
) -> dict:
    """
    Generic zero-overhead OCR finite-state-machine runner for HSR minigames & UI loops.
    Rules are evaluated in priority order each tick; if an action returns 'STOP:<reason>', the loop exits cleanly.
    """
    t0 = time.time()
    step = 0
    unknown_streak = 0
    stopped_reason = "MAX_STEPS"

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        ctx.ensure_safe()
        while step < max_steps and (time.time() - t0) < max_seconds:
            step += 1
            im = ctx.grab_pil()
            ach = ctx.check_ach(im)
            if stop_on_ach and ach.get("detected"):
                stopped_reason = "ACHIEVEMENT_DETECTED"
                break

            items = ctx.ocr_screen(im, scale=ocr_scale)
            all_txt = " | ".join(t for t, _, _, _ in items)

            matched = False
            for rule in rules:
                if rule.match(items, all_txt, im):
                    matched = True
                    unknown_streak = 0
                    res = rule.action(ctx, items, all_txt, im)
                    if isinstance(res, str) and res.startswith("STOP:"):
                        stopped_reason = res.split(":", 1)[1] or rule.name
                        return {
                            "ok": True,
                            "mode": "ocr_fsm",
                            "stopped": stopped_reason,
                            "steps": step,
                            "elapsed_s": round(time.time() - t0, 1),
                            "ach_hits": ctx.ach_hits,
                            "logs": ctx.logs[-40:],
                        }
                    break

            if not matched:
                unknown_streak += 1
                ctx.log(f"[{step}] UNKNOWN ({unknown_streak}/{max_unknown}): {all_txt[:160]}")
                if unknown_streak >= max_unknown:
                    stopped_reason = "UNKNOWN_EXHAUSTED"
                    break
                time.sleep(unknown_sleep_s)

        if (time.time() - t0) >= max_seconds:
            stopped_reason = "MAX_SECONDS"
        return {
            "ok": True,
            "mode": "ocr_fsm",
            "stopped": stopped_reason,
            "steps": step,
            "elapsed_s": round(time.time() - t0, 1),
            "ach_hits": ctx.ach_hits,
            "logs": ctx.logs[-40:],
        }


def main():
    parser = argparse.ArgumentParser(description="HSR zero-latency micro-state-machine runner")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_c = sub.add_parser("combat", help="Run deterministic combat HUD loop")
    p_c.add_argument("--slot-action", default="all:q", help="Per-slot action policy, e.g. '1:q,2:q,3:e_if_sp>=2,4:q'")
    p_c.add_argument("--ult-slots", default="", help="Comma-separated slot numbers to auto-fire on true white-halo Ult, e.g. '1,3'")
    p_c.add_argument("--ult-target", default="", help="Optional post-ult confirmation keys, e.g. '3:space' or '3:a>space'")
    p_c.add_argument("--track-ult-slot", type=int, default=0, help="Slot number whose Ult casts are counted toward --ult-count-goal")
    p_c.add_argument("--ult-count-goal", type=int, default=0, help="Stop after N ult casts on --track-ult-slot")
    p_c.add_argument("--stop-on-ach", action="store_true", help="Stop immediately when achievement unlock banner is detected")
    p_c.add_argument("--max-turns", type=int, default=80)
    p_c.add_argument("--max-seconds", type=int, default=300)
    p_c.add_argument("--poll-ms", type=int, default=250)

    p_d = sub.add_parser("dialogue", help="Safely advance overworld dialogue (Space + choice key only)")
    p_d.add_argument("--choice", default="1", help="Choice key to tap after Space (empty to press Space only)")
    p_d.add_argument("--stop-on-ach", action="store_true")
    p_d.add_argument("--max-seconds", type=int, default=90)
    p_d.add_argument("--step-ms", type=int, default=450)

    p_w = sub.add_parser("watch", help="Passive zero-input achievement banner auto-capturer")
    p_w.add_argument("--max-seconds", type=int, default=60)
    p_w.add_argument("--poll-ms", type=int, default=250)
    p_w.add_argument("--keep-watching", action="store_true", help="Keep watching after first banner")

    args = parser.parse_args()
    try:
        if args.mode == "combat":
            ult_slots = [int(x.strip()) for x in args.ult_slots.split(",") if x.strip().isdigit()]
            res = run_combat_loop(
                slot_actions=parse_slot_actions(args.slot_action),
                ult_slots=ult_slots,
                ult_targets=parse_ult_targets(args.ult_target),
                track_ult_slot=args.track_ult_slot or None,
                ult_count_goal=args.ult_count_goal,
                stop_on_ach=args.stop_on_ach,
                max_turns=args.max_turns,
                max_seconds=args.max_seconds,
                poll_ms=args.poll_ms,
            )
        elif args.mode == "dialogue":
            res = run_dialogue_loop(
                choice_key=args.choice,
                stop_on_ach=args.stop_on_ach,
                max_seconds=args.max_seconds,
                step_ms=args.step_ms,
            )
        else:
            res = run_banner_watcher(
                max_seconds=args.max_seconds,
                poll_ms=args.poll_ms,
                stop_on_first=(not args.keep_watching),
            )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
