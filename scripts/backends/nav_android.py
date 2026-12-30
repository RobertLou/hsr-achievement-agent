"""Android UHID Gamepad + ADB input -d command dispatcher for nav_ctrl.py.

Called by scripts/nav_ctrl.py whenever config_loader.get_backend() == "android_scrcpy".
Zero win32 / ctypes.windll dependency so it runs natively on Linux/macOS/Windows.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import config_loader  # noqa: E402
import observe as obs_mod  # noqa: E402
import ui_coords  # noqa: E402
from backends import android_scrcpy as and_b  # noqa: E402


class AndroidNavError(RuntimeError):
    pass


def _parse_filter_spec(spec: str, default_excludes: list[str] | None = None) -> tuple[list[str], list[str]]:
    targets_raw = spec
    excludes = list(default_excludes or [])
    if "|exclude:" in spec:
        targets_raw, ex_raw = spec.split("|exclude:", 1)
        excludes.extend([x.strip() for x in ex_raw.split("/") if x.strip()])
    targets = [x.strip() for x in targets_raw.split("/") if x.strip()]
    if not targets:
        targets = ["*"]
    return targets, excludes


def _match_text_filter(text: str | None, targets: list[str], excludes: list[str]) -> tuple[bool, bool]:
    """Return (matched_target, matched_exclude)."""
    t = str(text or "").strip()
    if any(ex in t for ex in excludes):
        return False, True
    if "*" in targets:
        return True, False
    return any(tg in t for tg in targets), False


def _angle_diff_deg(current: float, target: float) -> float:
    """Shortest signed angle delta in [-180, +180] (positive = clockwise)."""
    return ((target - current + 540.0) % 360.0) - 180.0


def _read_angle(im=None) -> tuple[float, float, str]:
    """Return (angle_deg, heading_iou, source)."""
    if im is None:
        im = and_b.capture_pil_image()
    hdg, iou = obs_mod.detect_minimap_heading(im)
    cam, snr = obs_mod.detect_minimap_camera(im) if iou >= 0.45 else (-1.0, 0.0)
    if cam >= 0 and snr >= 4.0:
        return cam, iou, "camera"
    if hdg >= 0 and iou >= 0.45:
        return hdg, iou, "heading"
    return -1.0, iou, "none"


def _turn_deg(deg: float, cal: dict[str, Any]) -> dict[str, Any]:
    mag = int(cal.get("right_stick_magnitude", 32000))
    rate_cw = float(cal.get("deg_per_sec_cw") or cal.get("deg_per_sec") or 105.0)
    rate_ccw = float(cal.get("deg_per_sec_ccw") or cal.get("deg_per_sec") or 105.0)
    rate = rate_cw if deg >= 0 else rate_ccw
    ms = max(40, int(round(abs(deg) / max(10.0, rate) * 1000.0)))
    rx = mag if deg >= 0 else -mag
    and_b.pad_stick(0, 0, rx, 0, ms)
    settle_ms = int(cal.get("turn_settle_ms", 120))
    if settle_ms > 0:
        time.sleep(settle_ms / 1000.0)
    return {"deg": round(deg, 1), "ms": ms, "rx": rx}


def _turn_to_heading(target_deg: float, tol_deg: float, cal: dict[str, Any], max_iters: int = 8) -> dict[str, Any]:
    target = float(target_deg) % 360.0
    history = []
    cur = -1.0
    src = "none"
    for _ in range(max_iters):
        cur, iou, src = _read_angle()
        if cur < 0:
            raise AndroidNavError(f"ERR:MINIMAP_NOT_DETECTED(iou={iou})")
        err = _angle_diff_deg(cur, target)
        history.append({"angle": round(cur, 1), "err": round(err, 1), "src": src})
        if abs(err) <= tol_deg:
            return {"target": target, "final": round(cur, 1), "err": round(err, 1), "iters": len(history), "src": src, "history": history}
        # Damp slightly on small errors to avoid overshoot with video encode latency
        gain = 0.85 if abs(err) > 25.0 else 0.7
        step_deg = max(-170.0, min(170.0, err * gain))
        _turn_deg(step_deg, cal)
        time.sleep(0.15)
    cur, _, src = _read_angle()
    err = _angle_diff_deg(cur, target) if cur >= 0 else 999.0
    return {"target": target, "final": round(cur, 1), "err": round(err, 1), "iters": len(history), "src": src, "history": history}


def _move_loop(
    max_ms: int,
    sprint: bool,
    cal: dict[str, Any],
    stop_on_f: bool = False,
    f_targets: list[str] | None = None,
    f_excludes: list[str] | None = None,
    poll_ms: int = 120,
) -> dict[str, Any]:
    mag = int(cal.get("left_stick_magnitude", 32000))
    buttons = (1 << and_b.BUTTON_BITS["rb"]) if sprint else 0
    t0 = time.time()
    deadline = t0 + max(0, max_ms) / 1000.0
    stopped = "TIME_UP"
    f_text = None
    f_ratio = 0.0
    polls = 0
    try:
        and_b.pad_set(lx=0, ly=-mag, rx=0, ry=0, buttons=buttons)
        if not stop_on_f:
            rem = deadline - time.time()
            if rem > 0:
                time.sleep(rem)
        else:
            while time.time() < deadline:
                time.sleep(max(0.05, poll_ms / 1000.0))
                im = and_b.capture_pil_image()
                polls += 1
                has_f, f_ratio = obs_mod.detect_f_prompt(im)
                if has_f:
                    # Brief brake before OCR to avoid sliding past prompt
                    and_b.pad_reset()
                    time.sleep(0.12)
                    if f_targets is None and not f_excludes:
                        stopped = "F_PROMPT"
                        break
                    im_b = and_b.capture_pil_image()
                    f_text = obs_mod.ocr_f_prompt_text(im_b)
                    ok_t, hit_ex = _match_text_filter(f_text, f_targets or ["*"], f_excludes or [])
                    if ok_t and not hit_ex:
                        stopped = "F_TEXT_MATCH"
                        break
                    # Excluded or non-matching prompt: resume moving
                    and_b.pad_set(lx=0, ly=-mag, rx=0, ry=0, buttons=buttons)
    finally:
        and_b.pad_reset()
    return {
        "stopped": stopped,
        "elapsed_ms": int((time.time() - t0) * 1000),
        "sprint": sprint,
        "polls": polls,
        "f_ratio": f_ratio,
        "f_text": f_text,
    }


def _click_text(spec: str) -> dict[str, Any]:
    import numpy as np

    parts = [p.strip() for p in spec.split("|") if p.strip()]
    kws = [k.strip() for k in parts[0].split("/") if k.strip()]
    excludes: list[str] = []
    region: tuple[int, int, int, int] | None = None
    pick = "best"
    optional = False

    for p in parts[1:]:
        if p.startswith("region:"):
            vals = [int(v.strip()) for v in p.split(":", 1)[1].split(",")]
            if len(vals) == 4:
                region = (vals[0], vals[1], vals[2], vals[3])
        elif p.startswith("exclude:"):
            excludes.extend([x.strip() for x in p.split(":", 1)[1].split("/") if x.strip()])
        elif p.startswith("pick:"):
            pick = p.split(":", 1)[1].strip().lower()
        elif p == "optional":
            optional = True

    im = and_b.capture_pil_image()
    ox, oy = 0, 0
    if region is not None:
        rx1, ry1, rx2, ry2 = region
        rx1 = max(0, min(im.width - 1, rx1))
        ry1 = max(0, min(im.height - 1, ry1))
        rx2 = max(rx1 + 1, min(im.width, rx2))
        ry2 = max(ry1 + 1, min(im.height, ry2))
        crop = im.crop((rx1, ry1, rx2, ry2))
        ox, oy = rx1, ry1
    else:
        crop = im

    ocr = obs_mod._get_ocr()
    res, _ = ocr(np.array(crop))
    cands = []
    for item in (res or []):
        if len(item) < 3:
            continue
        box, txt, score = item[0], str(item[1]).strip(), float(item[2])
        if not txt or score < 0.45:
            continue
        if any(ex in txt for ex in excludes):
            continue
        blocked, term = ui_coords.is_blocked_text(txt, kws)
        if blocked:
            continue
        hit_score = 0.0
        for kw in kws:
            if kw in txt:
                hit_score = max(hit_score, ui_coords.text_match_score(txt, kw))
            else:
                s = ui_coords.text_match_score(txt, kw)
                if s >= 0.72:
                    hit_score = max(hit_score, s)
        if hit_score <= 0.0:
            continue
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        cx = int(round(ox + sum(xs) / max(1, len(xs))))
        cy = int(round(oy + sum(ys) / max(1, len(ys))))
        cands.append({"text": txt, "score": round(hit_score, 3), "ocr_score": round(score, 3), "x": cx, "y": cy})

    if not cands:
        if optional:
            return {"clicked": False, "reason": "not_found_optional", "keywords": kws}
        raise AndroidNavError(f"ERR:TEXT_NOT_FOUND:{'/'.join(kws)}")

    if pick == "bottom":
        chosen = max(cands, key=lambda c: c["y"])
    elif pick == "top":
        chosen = min(cands, key=lambda c: c["y"])
    elif pick == "left":
        chosen = min(cands, key=lambda c: c["x"])
    elif pick == "right":
        chosen = max(cands, key=lambda c: c["x"])
    elif pick == "first":
        chosen = cands[0]
    elif pick == "last":
        chosen = cands[-1]
    else:
        chosen = max(cands, key=lambda c: (c["score"], c["ocr_score"]))

    and_b.tap(chosen["x"], chosen["y"])
    return {"clicked": True, **chosen, "candidates": len(cands)}


def _run_end_observe(save_img: bool = False, hq: bool = False) -> dict[str, Any]:
    im = and_b.capture_pil_image()
    hdg, iou = obs_mod.detect_minimap_heading(im)
    cam, snr = obs_mod.detect_minimap_camera(im) if iou >= 0.45 else (-1.0, 0.0)
    has_f, f_ratio = obs_mod.detect_f_prompt(im)
    f_text = obs_mod.ocr_f_prompt_text(im) if has_f else None
    shift, moved_px, stuck = obs_mod.compute_minimap_motion(im, iou)
    comp_path = None
    comp_kb = None
    if save_img or hq:
        comp_path = obs_mod.DEFAULT_OUT
        comp_kb = obs_mod.build_composite(
            im, hdg, iou, has_f, f_ratio, comp_path,
            hq=hq, f_text=f_text, moved_px=moved_px, possibly_stuck=stuck,
            camera_deg=cam, camera_snr=snr,
        )
    return {
        "foreground": "android_scrcpy",
        "is_game": True,
        "size": f"{im.width}x{im.height}",
        "heading_deg": hdg,
        "heading_cardinal": obs_mod.cardinal_from_deg(hdg) if hdg >= 0 else None,
        "heading_iou": iou,
        "camera_deg": cam,
        "camera_cardinal": obs_mod.cardinal_from_deg(cam) if cam >= 0 else None,
        "camera_snr": snr,
        "has_f_prompt": has_f,
        "f_match_ratio": f_ratio,
        "f_text": f_text,
        "minimap_shift_px": shift,
        "moved_px": moved_px,
        "possibly_stuck": stuck,
        "composite": comp_path,
        "composite_kb": comp_kb,
    }


def dispatch(args) -> int:
    events: list[dict[str, Any]] = []
    cal = and_b.load_android_calibration()
    default_excludes = [x.strip() for x in (args.exclude or "").split("/") if x.strip()]
    try:
        for raw_cmd in args.cmds:
            if ":" in raw_cmd:
                op, arg = raw_cmd.split(":", 1)
            else:
                op, arg = raw_cmd, ""
            op = op.strip().lower()

            if op == "preflight":
                alive, st = and_b.is_daemon_alive()
                events.append({
                    "op": "preflight",
                    "backend": "android_scrcpy",
                    "daemon_running": alive,
                    "status": st,
                    "calibrated": and_b.ANDROID_CAL_PATH.exists(),
                    "deg_per_sec_cw": cal.get("deg_per_sec_cw"),
                    "deg_per_sec_ccw": cal.get("deg_per_sec_ccw"),
                })
            elif op == "launch":
                events.append({"op": "launch", **and_b.send_cmd("launch")})
            elif op in ("sleep", "wait"):
                ms = int(arg) if arg else 100
                time.sleep(max(0, ms) / 1000.0)
                events.append({"op": "sleep", "ms": ms})
            elif op == "key":
                a = arg.split(",")
                k = a[0].strip()
                ms = int(a[1]) if len(a) > 1 and a[1].strip() else 120
                bit = and_b.map_key_to_button(k)
                if bit is None:
                    raise AndroidNavError(f"Unsupported Android key mapping: {k}")
                and_b.pad_btn(str(bit), ms)
                events.append({"op": "key", "key": k, "btn_bit": bit, "ms": ms})
            elif op in ("click", "click_at"):
                a = arg.split(",")
                x, y = int(a[0]), int(a[1])
                and_b.tap(x, y)
                events.append({"op": "click", "x": x, "y": y})
            elif op == "drag":
                a = arg.split(",")
                x1, y1, x2, y2 = int(a[0]), int(a[1]), int(a[2]), int(a[3])
                ms = int(a[4]) if len(a) > 4 and a[4].strip() else 450
                and_b.swipe(x1, y1, x2, y2, ms)
                events.append({"op": "drag", "from": [x1, y1], "to": [x2, y2], "ms": ms})
            elif op == "click_text":
                events.append({"op": "click_text", **_click_text(arg)})
            elif op == "turn_deg":
                deg = float(arg.split(",")[0])
                events.append({"op": "turn_deg", **_turn_deg(deg, cal)})
            elif op == "turn_to":
                a = arg.split(",")
                target = float(a[0]) % 360.0
                tol = float(a[1]) if len(a) > 1 and a[1].strip() else 5.0
                events.append({"op": "turn_to", **_turn_to_heading(target, tol, cal)})
            elif op == "sprint":
                ms = int(arg.split(",")[0]) if arg.strip() else 1500
                events.append({"op": "sprint", **_move_loop(ms, sprint=True, cal=cal)})
            elif op == "walk":
                ms = int(arg.split(",")[0]) if arg.strip() else 1000
                events.append({"op": "walk", **_move_loop(ms, sprint=False, cal=cal)})
            elif op == "walk_until":
                a = arg.split(",")
                max_ms = int(a[1]) if len(a) > 1 and a[1].strip() else 4500
                sprint = (not args.no_sprint)
                events.append({
                    "op": "walk_until",
                    **_move_loop(max_ms, sprint=sprint, cal=cal, stop_on_f=True,
                                 f_targets=["*"] if default_excludes else None,
                                 f_excludes=default_excludes or None),
                })
            elif op == "walk_until_text":
                a = arg.split(",")
                spec = a[0].strip() if a else "*"
                max_ms = int(a[1]) if len(a) > 1 and a[1].strip() else 6000
                sprint = (not args.no_sprint)
                targets, excludes = _parse_filter_spec(spec, default_excludes)
                res = _move_loop(max_ms, sprint=sprint, cal=cal, stop_on_f=True, f_targets=targets, f_excludes=excludes)
                events.append({"op": "walk_until_text", "targets": targets, "excludes": excludes, **res})
            else:
                raise AndroidNavError(f"Unsupported Android nav op: {op}")

        out: dict[str, Any] = {"ok": True, "backend": "android_scrcpy", "events": events}
        if args.observe or args.save_observe:
            out["observe"] = _run_end_observe(save_img=args.save_observe, hq=args.hq)
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as e:
        try:
            and_b.pad_reset()
        except Exception:
            pass
        print(json.dumps({"ok": False, "backend": "android_scrcpy", "error": str(e), "events": events}, ensure_ascii=False))
        return 1
