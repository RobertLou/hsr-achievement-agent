#!/usr/bin/env python3
"""Local Closed-Loop 3D Chest Hunter for Honkai: Star Rail (2560x1440).

Eliminates LLM "turn-based walking" (stop -> screenshot -> think -> walk 2s)
when clearing open-world 3D chests by combining:
  1. `scan-map`     : Open M big map, pan North/Center/South automatically, OCR
                      the top-left `X / Y` treasure counter, and detect all
                      Herta-radar chest icons across the entire map so no half
                      of the map is ever missed.
  2. `radar`        : Cast Herta's technique (E) to refresh nearby minimap chest
                      markers and report same-floor vs above/below chests.
  3. `chase`        : Zero-LLM local closed-loop pursuit: every ~40ms extracts
                      the current-floor walkable area from the minimap, plans a
                      centerline-biased A* path around corners/obstacles, drives
                      nav_ctrl with 100ms F-prompt braking, and presses F only
                      on verified treasure prompts. Stops safely with diagnostic
                      snapshots on other-floor chests, locked gates, or 2-strike
                      stucks so the LLM only handles puzzles/gates/2D portals.
  4. `capture-icon` : Save an 18x18 minimap chest icon crop into
                      `assets/templates/minimap_chest.png` for template boost.

Safety guardrails:
  - Strictly enforces Windows admin + exact foreground window lock via nav_ctrl.
  - Never clicks achievement rewards, never spends Trailblaze Power / fuel,
    never touches Relics or Light Cones.
  - Auto-presses F ONLY when RapidOCR confirms a treasure prompt (`战利品`).

Usage:
  python scripts/tools/chest_hunter.py scan-map [--use-radar] [--views 3]
  python scripts/tools/chest_hunter.py scan-map --offline-image cache/observe/yirongsuo_north_map.jpg
  python scripts/tools/chest_hunter.py radar [--no-skill]
  python scripts/tools/chest_hunter.py chase [--use-radar] [--multi] [--max-steps 18] [--target-angle 45]
  python scripts/tools/chest_hunter.py capture-icon --xy 120,75 [--offline-image path.jpg]
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
SCRIPTS_ROOT = SCRIPT_DIR.parent
REPO_ROOT = SCRIPTS_ROOT.parent
OBSERVE_DIR = REPO_ROOT / "cache" / "observe"

if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import config_loader  # noqa: E402
import nav_ctrl  # noqa: E402
import observe as obs_mod  # noqa: E402
import minimap_planner as mp  # noqa: E402
from win_capture import FastScreenGrabber  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

DEFAULT_OPEN_TARGETS = ["战利品", "普通战利品", "丰厚战利品", "贵重战利品"]
DEFAULT_OPEN_EXCLUDES = ["旁听", "传送", "界域锚点", "进入", "查看", "对话", "调查", "离开", "启动"]


def grab_live_pil() -> Image.Image:
    with FastScreenGrabber() as grabber:
        bgr = grabber.grab()
    return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))


def save_compact_rgb(im: Image.Image, out_path: pathlib.Path, size: tuple[int, int] = (1280, 720)):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    im.resize(size, Image.BILINEAR).save(out_path, quality=72)


def _parse_counter_tokens(raw_texts: list[str]) -> tuple[int, int] | None:
    """Parse (current, total) robustly from RapidOCR output tokens."""
    joined = " ".join(raw_texts)
    # 1. Exact slash match when valid (0 <= cur <= tot)
    m = re.search(r"(\d+)\s*[/|lI]\s*(\d+)", joined)
    if m:
        cur, tot = int(m.group(1)), int(m.group(2))
        if 0 <= cur <= tot and tot > 0:
            return cur, tot
        # 2. Overlapping det-box repair: e.g. ["26 / 2", "26"] or ["32/3", "32"]
        if len(raw_texts) >= 2:
            prefix = m.group(2)
            for tok in raw_texts[1:]:
                m2 = re.fullmatch(r"\d+", tok.strip())
                if m2 and tok.strip().startswith(prefix):
                    tot2 = int(tok.strip())
                    if 0 <= cur <= tot2 and tot2 > 0:
                        return cur, tot2

    # 3. Cleanly split two numeric boxes: e.g. ["23 /", "23"] or ["31", "31"]
    nums = [int(n) for n in re.findall(r"\d+", joined)]
    if len(nums) == 2 and 0 <= nums[0] <= nums[1] and nums[1] > 0:
        return nums[0], nums[1]

    # 4. Single-digit slash misread as '1' or '7' on low-res thumbnails (e.g. "818" -> 8/8)
    if len(nums) == 1:
        s = str(nums[0])
        if len(s) == 3 and s[1] in ("1", "7"):
            a, b = int(s[0]), int(s[2])
            if 0 <= a <= b and b > 0:
                return a, b
    return None


def ocr_map_chest_counter(full_im: Image.Image) -> dict:
    """Read the top-left `X / Y` treasure counter on the M big-map screen via RapidOCR."""
    w, h = full_im.size
    # Strictly inside the dark pill (excludes bright map background above y=188, chest icon <305, arrow >515)
    x1, y1 = int(w * 308 / 2560.0), int(h * 190 / 1440.0)
    x2, y2 = int(w * 515 / 2560.0), int(h * 242 / 1440.0)
    crop = full_im.crop((x1, y1, x2, y2))
    gray = np.array(crop.convert("L"))

    # Percentile stretch on the dark pill so muted-gray cleared counters ("8 / 8") become crisp white-on-black
    lo, hi = float(np.percentile(gray, 25)), float(np.percentile(gray, 99))
    span = max(25.0, hi - lo)
    norm = np.clip((gray - lo) * (255.0 / span), 0, 255).astype(np.uint8)

    raw_texts: list[str] = []
    parsed: tuple[int, int] | None = None
    try:
        ocr = obs_mod._get_ocr()
        # Primary path: direct CRNN line recognizer on tight glyph crop (avoids DB detector dropping single digits)
        ys, xs = np.where(norm > 90)
        if len(xs) and len(ys) and hasattr(ocr, "text_recognizer"):
            pad_x = max(4, int((xs.max() - xs.min()) * 0.12))
            pad_y = max(3, int((ys.max() - ys.min()) * 0.25))
            tight = norm[
                max(0, int(ys.min()) - pad_y) : min(norm.shape[0], int(ys.max()) + pad_y + 1),
                max(0, int(xs.min()) - pad_x) : min(norm.shape[1], int(xs.max()) + pad_x + 1),
            ]
            scale_r = 3 if tight.shape[1] < 160 else 2
            up_r = cv2.resize(tight, (tight.shape[1] * scale_r, tight.shape[0] * scale_r), interpolation=cv2.INTER_CUBIC)
            inv_r = cv2.cvtColor(255 - up_r, cv2.COLOR_GRAY2RGB)
            rec_res, _ = ocr.text_recognizer([inv_r])
            if rec_res:
                rec_txt, rec_conf = str(rec_res[0][0]).strip(), float(rec_res[0][1])
                if rec_txt and rec_conf >= 0.35:
                    raw_texts = [rec_txt]
                    parsed = _parse_counter_tokens(raw_texts)

        # Fallback path: full det+rec on padded inverted pill
        if parsed is None:
            scale = 3 if norm.shape[1] < 220 else 2
            up = cv2.resize(norm, (norm.shape[1] * scale, norm.shape[0] * scale), interpolation=cv2.INTER_CUBIC)
            padded = cv2.copyMakeBorder(255 - up, 24, 24, 32, 32, cv2.BORDER_CONSTANT, value=255)
            res, _ = ocr(cv2.cvtColor(padded, cv2.COLOR_GRAY2RGB))
            if res:
                det_texts: list[str] = []
                ordered = sorted(res, key=lambda item: float(item[0][0][0]))
                for _, txt, conf in ordered:
                    t = str(txt).strip()
                    if t and float(conf) >= 0.35:
                        det_texts.append(t)
                if det_texts:
                    p_det = _parse_counter_tokens(det_texts)
                    if p_det is not None or not raw_texts:
                        raw_texts = det_texts
                        parsed = p_det
    except Exception:
        pass

    if parsed is not None:
        cur, tot = parsed
        return {"found": True, "current": cur, "total": tot, "remaining": max(0, tot - cur), "raw": raw_texts}
    return {"found": False, "current": None, "total": None, "remaining": None, "raw": raw_texts}


def _annotate_map_view(full_im: Image.Image, chests: list[dict], label: str) -> Image.Image:
    thumb = full_im.resize((800, 450), Image.BILINEAR).convert("RGB")
    draw = ImageDraw.Draw(thumb)
    for idx, c in enumerate(chests, start=1):
        tx = int(round(c["x"] * 800.0 / 2560.0))
        ty = int(round(c["y"] * 450.0 / 1440.0))
        draw.ellipse((tx - 9, ty - 9, tx + 9, ty + 9), outline=(255, 220, 40), width=2)
        draw.text((tx + 10, ty - 7), f"#{idx}({c['x']},{c['y']})", fill=(255, 235, 90))
    draw.rectangle((4, 4, 290, 26), fill=(20, 22, 28))
    draw.text((10, 8), f"{label} | chests={len(chests)}", fill=(235, 240, 245))
    return thumb


def cmd_scan_map(args: argparse.Namespace) -> dict:
    """Scan the full M big-map (Center / North / South) so no sub-region is ever overlooked."""
    if args.offline_image:
        im = Image.open(args.offline_image).convert("RGB")
        # Support both full 16:9 screenshots and 1046x450 observe.py composites
        if im.size == (1046, 450):
            im = im.crop((246, 0, 1046, 450))
        counter = ocr_map_chest_counter(im)
        chests = mp.detect_map_chests(im)
        out_path = pathlib.Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        _annotate_map_view(im, chests, "offline").save(out_path, quality=85)
        return {
            "ok": True,
            "mode": "offline",
            "counter": counter,
            "views": [{"view": "offline", "chests": chests, "chest_count": len(chests)}],
            "total_detected_instances": len(chests),
            "scan_image": str(out_path),
        }

    nav_ctrl.ensure_can_control()
    if args.use_radar:
        nav_ctrl.key_hold("e", 80)
        time.sleep(1.1)

    # Open M big map
    nav_ctrl.key_hold("m", 90)
    time.sleep(1.0)

    views_out: list[dict] = []
    thumbs: list[Image.Image] = []
    counter = {"found": False, "current": None, "total": None, "remaining": None, "raw": []}

    try:
        # Optional zoom-out slightly to maximize coverage
        if args.zoom_out > 0:
            nav_ctrl.move_to(1150, 720)
            time.sleep(0.1)
            for _ in range(args.zoom_out):
                nav_ctrl.scroll_wheel(-240)
                time.sleep(0.12)
            time.sleep(0.25)

        # View 1: Center (default)
        im_center = grab_live_pil()
        counter = ocr_map_chest_counter(im_center)
        c_center = mp.detect_map_chests(im_center)
        views_out.append({"view": "center", "chests": c_center, "chest_count": len(c_center)})
        thumbs.append(_annotate_map_view(im_center, c_center, "1. Center"))

        if args.views >= 3:
            # View 2: Pan North (drag map downward to reveal northern half)
            nav_ctrl.ensure_can_control()
            nav_ctrl.drag_mouse(1150, 420, 1150, 1080, 420)
            time.sleep(0.35)
            im_north = grab_live_pil()
            c_north = mp.detect_map_chests(im_north)
            views_out.append({"view": "north", "chests": c_north, "chest_count": len(c_north)})
            thumbs.append(_annotate_map_view(im_north, c_north, "2. North"))

            # View 3: Pan South (drag map upward twice to reveal southern half)
            nav_ctrl.ensure_can_control()
            nav_ctrl.drag_mouse(1150, 1080, 1150, 380, 420)
            time.sleep(0.25)
            nav_ctrl.drag_mouse(1150, 1080, 1150, 380, 420)
            time.sleep(0.35)
            im_south = grab_live_pil()
            c_south = mp.detect_map_chests(im_south)
            views_out.append({"view": "south", "chests": c_south, "chest_count": len(c_south)})
            thumbs.append(_annotate_map_view(im_south, c_south, "3. South"))
    finally:
        if not args.keep_map_open:
            try:
                if nav_ctrl.is_hsr_foreground():
                    nav_ctrl.key_hold("esc", 80)
                    time.sleep(0.45)
            except Exception:
                pass

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if len(thumbs) == 1:
        thumbs[0].save(out_path, quality=85)
    elif thumbs:
        sheet = Image.new("RGB", (800, 450 * len(thumbs)), (16, 18, 22))
        for idx, th in enumerate(thumbs):
            sheet.paste(th, (0, idx * 450))
        sheet.save(out_path, quality=82)

    return {
        "ok": True,
        "mode": "live",
        "counter": counter,
        "views": views_out,
        "total_detected_instances": sum(v["chest_count"] for v in views_out),
        "scan_image": str(out_path),
    }


def cmd_radar(args: argparse.Namespace) -> dict:
    """Trigger Herta's technique (E) and inspect nearby minimap chest markers + first path."""
    if args.offline_image:
        res, diag = mp.plan_from_image(
            pathlib.Path(args.offline_image),
            prefer_gold=True,
        )
    else:
        nav_ctrl.ensure_can_control()
        if not args.no_skill:
            nav_ctrl.key_hold("e", 80)
            time.sleep(1.15)
        res, diag = mp.plan_from_live_screen(prefer_gold=True, render_diag=True)

    out_path = pathlib.Path(args.out)
    if diag is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        diag.save(out_path, quality=88)
        res["diag_image"] = str(out_path)
    return res


def cmd_chase(args: argparse.Namespace) -> dict:
    """Zero-LLM local closed-loop minimap A* pursuit to open nearby same-floor 3D chests."""
    open_targets = [x.strip() for x in args.open_keywords.split("/") if x.strip()]
    open_excludes = list(DEFAULT_OPEN_EXCLUDES)

    # Offline dry-run smoke test (no input sent)
    if args.offline_image:
        res, diag = mp.plan_from_image(
            pathlib.Path(args.offline_image),
            target_angle=args.target_angle,
            prefer_gold=(args.target_angle is None),
        )
        out_path = OBSERVE_DIR / "chest_stop_plan.jpg"
        if diag is not None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            diag.save(out_path, quality=88)
        return {
            "ok": res["ok"],
            "status": "OFFLINE_DRY_RUN",
            "goal_source": res["goal_source"],
            "same_floor_chests": res.get("same_floor_chests", []),
            "all_chests": res.get("gold_markers", []),
            "first_cmd": res.get("first_cmd"),
            "segments": res.get("segments", []),
            "diag_image": str(out_path),
        }

    nav_ctrl.ensure_can_control()
    finder_mode = config_loader.get_chest_finder_mode()
    t_start = time.perf_counter()
    if args.use_radar and (finder_mode == "herta_radar" or not args.respect_profile):
        nav_ctrl.key_hold("e", 80)
        time.sleep(1.15)

    chests_opened = 0
    steps_log: list[dict] = []
    stuck_streak = 0
    stop_status = "MAX_STEPS_REACHED"
    last_diag: Image.Image | None = None

    for step_idx in range(1, args.max_steps + 1):
        elapsed_s = time.perf_counter() - t_start
        if elapsed_s >= args.max_sec:
            stop_status = "TIMEOUT"
            break

        nav_ctrl.ensure_can_control()

        # 1. Plan locally on current minimap (~40ms)
        res, diag = mp.plan_from_live_screen(
            prefer_gold=True,
            render_diag=True,
        )
        last_diag = diag

        if not res.get("has_geometry", True):
            stop_status = "NO_MINIMAP_GEOMETRY"
            break

        # If no same-floor chest detected yet, fall back to optional exploration heading
        if res["goal_source"] == "CHEST_OTHER_FLOOR":
            stop_status = "CHEST_OTHER_FLOOR"
            break
        if res["goal_source"] == "NO_SAME_FLOOR_CHEST":
            if args.target_angle is not None:
                res, diag = mp.plan_from_live_screen(
                    target_angle=args.target_angle,
                    prefer_gold=False,
                    render_diag=True,
                )
                last_diag = diag
            else:
                stop_status = "NO_SAME_FLOOR_CHEST"
                break

        segs = res.get("segments") or []
        if not segs:
            stop_status = "NO_PATH"
            break

        seg0 = segs[0]
        target_heading = float(seg0["heading_deg"])
        # Cap each sprint slice to <=1350ms so we replan smoothly around corners without hitting walls
        slice_ms = max(320, min(int(args.max_slice_ms), int(seg0["est_sprint_ms"])))

        # 2. Align compass heading (skip turn if already within 10 deg)
        cur_hdg = float(res.get("player_heading_deg", -1.0))
        if cur_hdg >= 0:
            diff = abs(nav_ctrl.angle_diff_cw(cur_hdg, target_heading))
            if diff > 10.0:
                nav_ctrl.turn_to_heading(target_heading, tol_deg=9.0, max_iters=2)

        # 3. Sprint along centerline segment with 100ms F-prompt OCR brake
        combo = "w" if args.no_sprint else "w+shift"
        mv = nav_ctrl.smart_move_loop(
            combo=combo,
            max_ms=slice_ms,
            poll_ms=80,
            stop_on_f=True,
            f_targets=open_targets,
            f_excludes=open_excludes,
            anti_stuck=not args.no_stuck_rescue,
            max_rescues=2,
        )

        step_rec = {
            "step": step_idx,
            "goal_source": res["goal_source"],
            "heading": target_heading,
            "slice_ms": slice_ms,
            "stopped": mv["stopped"],
            "moved_px": mv["moved_px"],
            "rescues": mv["rescues"],
            "f_text": mv.get("f_text"),
        }
        steps_log.append(step_rec)

        # 4. Verified treasure prompt hit -> press F to open!
        if mv["stopped"] == "F_TEXT_MATCH":
            nav_ctrl.ensure_can_control()
            nav_ctrl.key_hold("f", 90)
            time.sleep(0.75)
            chests_opened += 1
            stuck_streak = 0
            if not args.multi:
                stop_status = "OPENED_CHEST"
                break
            # In --multi mode, refresh Herta radar optionally and keep chasing next same-floor chest
            if args.use_radar:
                nav_ctrl.key_hold("e", 80)
                time.sleep(1.0)
            continue

        # 5. 2-Strike stuck circuit breaker (locked gate / railing / table obstacle)
        if mv["stopped"] == "STUCK_EXHAUSTED" or (mv["moved_px"] < 2.0 and slice_ms >= 500):
            stuck_streak += 1
            if stuck_streak >= 2:
                stop_status = "BLOCKED_BY_OBSTACLE_OR_GATE"
                break
        else:
            stuck_streak = 0

    # Save failure/handover debug artifacts if stopped without finishing cleanly
    stop_img_path = OBSERVE_DIR / "chest_stop.jpg"
    plan_img_path = OBSERVE_DIR / "chest_stop_plan.jpg"
    try:
        if nav_ctrl.is_hsr_foreground():
            save_compact_rgb(grab_live_pil(), stop_img_path)
    except Exception:
        pass
    if last_diag is not None:
        plan_img_path.parent.mkdir(parents=True, exist_ok=True)
        last_diag.save(plan_img_path, quality=88)

    return {
        "ok": chests_opened > 0 or stop_status in ("OPENED_CHEST", "NO_SAME_FLOOR_CHEST"),
        "status": stop_status,
        "chest_finder_mode": finder_mode,
        "chests_opened": chests_opened,
        "steps_used": len(steps_log),
        "elapsed_s": round(time.perf_counter() - t_start, 2),
        "stop_image": str(stop_img_path) if stop_img_path.exists() else None,
        "plan_image": str(plan_img_path) if plan_img_path.exists() else None,
        "steps": steps_log[-10:],
    }


def cmd_capture_icon(args: argparse.Namespace) -> dict:
    """Capture an 18x18 minimap chest icon template into assets/templates/minimap_chest.png."""
    parts = [int(v.strip()) for v in args.xy.split(",")]
    if len(parts) != 2:
        raise SystemExit("--xy must be x,y in 0..199 minimap coordinates")
    cx, cy = parts
    if args.offline_image:
        im = Image.open(args.offline_image).convert("RGB")
    else:
        nav_ctrl.ensure_can_control()
        im = grab_live_pil()
    mm_rgb = mp.crop_minimap_rgb(im)
    half = max(5, args.size // 2)
    x1, y1 = max(0, cx - half), max(0, cy - half)
    x2, y2 = min(mp.MM_SIZE, cx + half), min(mp.MM_SIZE, cy + half)
    patch = mm_rgb[y1:y2, x1:x2]
    out_p = pathlib.Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(patch).save(out_p)
    return {"ok": True, "saved": str(out_p), "shape": list(patch.shape), "center_xy": [cx, cy]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Local closed-loop 3D chest hunter for HSR.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan-map", help="Scan M big map (Center/North/South) and detect all radar chests.")
    p_scan.add_argument("--use-radar", action="store_true", help="Press E (Herta technique) before opening M.")
    p_scan.add_argument("--views", type=int, default=3, choices=[1, 3], help="1=center only, 3=center+north+south.")
    p_scan.add_argument("--zoom-out", type=int, default=0, help="Optional wheel-down ticks after opening M.")
    p_scan.add_argument("--keep-map-open", action="store_true", help="Do not press Esc after scanning.")
    p_scan.add_argument("--offline-image", type=str, help="Run offline on an existing M-map screenshot.")
    p_scan.add_argument("--out", type=str, default=str(OBSERVE_DIR / "chest_map_scan.jpg"))

    p_rad = sub.add_parser("radar", help="Cast E radar and detect same-floor vs other-floor minimap chests.")
    p_rad.add_argument("--no-skill", action="store_true", help="Inspect minimap without pressing E.")
    p_rad.add_argument("--offline-image", type=str, help="Run offline on an existing 16:9 screenshot.")
    p_rad.add_argument("--out", type=str, default=str(OBSERVE_DIR / "chest_radar.jpg"))

    p_chase = sub.add_parser("chase", help="Run zero-LLM local A* pursuit to open nearby same-floor 3D chests.")
    p_chase.add_argument("--use-radar", action="store_true", help="Press E before chasing (The Herta technique).")
    p_chase.add_argument("--respect-profile", action="store_true", help="Skip E technique if profile.local.json marks the_herta=false.")
    p_chase.add_argument("--multi", action="store_true", help="Keep chaining same-floor chests until area is clear.")
    p_chase.add_argument("--max-steps", type=int, default=18, help="Maximum local replanning steps.")
    p_chase.add_argument("--max-sec", type=float, default=45.0, help="Hard timeout in seconds.")
    p_chase.add_argument("--max-slice-ms", type=int, default=1350, help="Max sprint duration per A* slice.")
    p_chase.add_argument("--target-angle", type=float, help="Fallback exploration heading if no chest is in minimap.")
    p_chase.add_argument("--no-sprint", action="store_true", help="Walk instead of sprinting.")
    p_chase.add_argument("--no-stuck-rescue", action="store_true", help="Disable nav_ctrl sidestep rescue.")
    p_chase.add_argument("--open-keywords", type=str, default="/".join(DEFAULT_OPEN_TARGETS))
    p_chase.add_argument("--offline-image", type=str, help="Dry-run offline on an existing screenshot.")

    p_cap = sub.add_parser("capture-icon", help="Capture a minimap chest icon crop into assets/templates/.")
    p_cap.add_argument("--xy", type=str, required=True, help="Icon center x,y in 0..199 minimap space.")
    p_cap.add_argument("--size", type=int, default=18, help="Crop square size in px (default 18).")
    p_cap.add_argument("--offline-image", type=str, help="Capture from an offline screenshot instead of live screen.")
    p_cap.add_argument("--out", type=str, default=str(mp.CHEST_TEMPLATE_PATH))

    args = parser.parse_args()
    if args.cmd == "scan-map":
        res = cmd_scan_map(args)
    elif args.cmd == "radar":
        res = cmd_radar(args)
    elif args.cmd == "chase":
        res = cmd_chase(args)
    elif args.cmd == "capture-icon":
        res = cmd_capture_icon(args)
    else:
        raise SystemExit(f"Unknown command: {args.cmd}")

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
