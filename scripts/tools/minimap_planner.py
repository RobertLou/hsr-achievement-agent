#!/usr/bin/env python3
"""Offline/Live Minimap Local Path-Planning Prototype for Honkai: Star Rail.

Extracts the current-floor walkable area directly from the top-left minimap
(without requiring any pre-stored full-game map assets), computes a safe
centerline-biased A* path around walls/corners, simplifies it into nav_ctrl
waypoints (compass headings + estimated sprint durations), and optionally
renders a 4-panel diagnostic image.

Usage:
  # Auto-pick the furthest reachable corridor end on a screenshot:
  python scripts/tools/minimap_planner.py --image cache/observe/achievements/ach_20261221_215940_082.jpg --auto-furthest --debug-out cache/observe/planner_demo.jpg

  # Plan to an explicit minimap pixel coordinate (in normalized 200x200 minimap space):
  python scripts/tools/minimap_planner.py --image path/to/shot.jpg --target 145,60 --debug-out cache/observe/plan.jpg

  # Plan toward the furthest reachable point near a compass direction (0=N, 90=E, 180=S, 270=W):
  python scripts/tools/minimap_planner.py --image path/to/shot.jpg --target-angle 45 --debug-out cache/observe/plan.jpg

  # Batch-test multiple screenshots into a single comparison sheet:
  python scripts/tools/minimap_planner.py --batch-dir cache/observe --batch-out cache/observe/planner_batch.jpg
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import pathlib
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
SCRIPTS_ROOT = SCRIPT_DIR.parent
REPO_ROOT = SCRIPTS_ROOT.parent
CHEST_TEMPLATE_PATH = REPO_ROOT / "assets" / "templates" / "minimap_chest.png"
MAP_CHEST_TEMPLATE_PATH = REPO_ROOT / "assets" / "templates" / "map_chest_800.png"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import observe as obs_mod  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# Normalized working size for minimap crop (matches nav_ctrl crop ratio 320x320 @ 2560x1440)
MM_SIZE = 200
MM_CENTER = (100, 100)  # (cx, cy)
# Usable inner circle radius inside the 200x200 crop (excludes outer white ring & corner icons)
MM_INNER_RADIUS = 74
# Approximate sprint speed on normalized 200x200 minimap (px per second, tunable via live calibration)
DEFAULT_PX_PER_SEC = 18.0


def minimap_roi(im: Image.Image) -> tuple[int, int, int, int]:
    """Return the minimap ROI (x1, y1, x2, y2) in screen pixels for the active backend.

    Uses `observe._scaled_roi` so the Android gamepad layout (14,22,174,182) and the
    PC 1440p layout (28,42,348,362) resolve correctly. Callers that map raw screen
    pixels into the planner's normalized 200x200 space MUST use this same ROI,
    otherwise the goal is off by the crop offset.
    """
    return obs_mod._scaled_roi(im, "minimap_box", (28, 42, 348, 362))


def screen_px_to_normalized(
    px: float,
    py: float,
    roi: tuple[int, int, int, int],
    size: int = MM_SIZE,
) -> tuple[float, float]:
    """Map a raw screen pixel inside the minimap ROI into normalized 200x200 space."""
    x1, y1, x2, y2 = roi
    w = max(1, x2 - x1)
    h = max(1, y2 - y1)
    return ((px - x1) * size / w, (py - y1) * size / h)


def crop_minimap_rgb(im: Image.Image) -> np.ndarray:
    """Crop the standard HSR top-left minimap square and resize to MM_SIZE x MM_SIZE RGB."""
    x1, y1, x2, y2 = minimap_roi(im)
    crop = im.crop((x1, y1, x2, y2)).resize((MM_SIZE, MM_SIZE), Image.BILINEAR)
    return np.array(crop.convert("RGB"))


def _build_fov_cone_mask(heading_deg: float, half_angle_deg: float = 42.0, max_r: float = 68.0) -> np.ndarray:
    """Return boolean mask of the player's translucent cyan camera-view cone on the minimap."""
    yy, xx = np.mgrid[:MM_SIZE, :MM_SIZE]
    dx = xx - MM_CENTER[0]
    dy = yy - MM_CENTER[1]
    rr = np.hypot(dx, dy)
    if heading_deg < 0:
        return np.zeros((MM_SIZE, MM_SIZE), dtype=bool)
    # 0 deg = North (0, -1), 90 deg = East (1, 0)
    ang = (np.degrees(np.arctan2(dx, -dy)) + 360.0) % 360.0
    diff = np.abs(((ang - heading_deg + 180.0) % 360.0) - 180.0)
    return (rr <= max_r) & (diff <= half_angle_deg)


def extract_walkable_mask(
    mm_rgb: np.ndarray,
    heading_deg: float = -1.0,
) -> dict:
    """Extract current-floor walkable mask & distance transform from a single minimap crop.

    Key insight verified across 20 real HSR screenshots:
      - Current-floor walkable polygons are uniform dark/mid-gray low-saturation interiors
        strictly enclosed by crisp bright-white/light-gray 1-2px wall border lines.
      - Areas outside the wall borders show translucent 3D background colors, higher
        variance/saturation, or wrap around most of the outer minimap rim.
      - When the player hugs a wall, the center pixel (100,100) can sit on or 1px across
        the wall border. Rather than blindly picking the single closest non-wall pixel,
        we partition the circle by waterproof wall borders and score all candidate
        connected regions touching the player's core (r<=10) to pick the true dark-gray
        interior floor polygon.
    """
    t0 = time.perf_counter()
    hsv = cv2.cvtColor(mm_rgb, cv2.COLOR_RGB2HSV)
    gray_u8 = cv2.cvtColor(mm_rgb, cv2.COLOR_RGB2GRAY)
    gray = gray_u8.astype(np.float32)
    sat = hsv[:, :, 1].astype(np.float32)

    yy, xx = np.mgrid[:MM_SIZE, :MM_SIZE]
    rr = np.hypot(xx - MM_CENTER[0], yy - MM_CENTER[1])
    circle_mask = rr <= MM_INNER_RADIUS
    # Extend wall detection slightly beyond MM_INNER_RADIUS so walls seal cleanly at the rim
    detect_mask = rr <= (MM_INNER_RADIUS + 8)
    rim_ring = (rr >= MM_INNER_RADIUS - 2) & circle_mask

    # 1. Identify player blue chevron & immediate cyan halo near center (strictly r<=15; never delete walls outside!)
    r_ch = mm_rgb[:, :, 0].astype(np.int16)
    g_ch = mm_rgb[:, :, 1].astype(np.int16)
    b_ch = mm_rgb[:, :, 2].astype(np.int16)
    player_blue = (rr <= 15) & (b_ch > 135) & (g_ch > 105) & ((b_ch - r_ch) > 40)
    player_core_excl = player_blue

    # 2. Sample local dark-gray floor reference around player
    sample_ring = (rr >= 6) & (rr <= 22) & (~player_core_excl) & (sat < 75) & (gray < 125)
    if int(sample_ring.sum()) >= 15:
        floor_gray_med = float(np.percentile(gray[sample_ring], 35))
    else:
        floor_gray_med = 72.0

    # 3. Detect crisp bright wall border lines (preserve FOV-tinted white walls; exclude player chevron core)
    blur_small = cv2.GaussianBlur(gray, (7, 7), 1.8)
    local_hp = gray - blur_small

    wall_bright = (
        detect_mask
        & (~player_core_excl)
        & (local_hp > 10.0)
        & (gray > max(92.0, floor_gray_med + 14.0))
    )
    wall_dim = (
        detect_mask
        & (~player_core_excl)
        & (local_hp > 15.0)
        & (gray > max(82.0, floor_gray_med + 9.0))
    )
    # Supplement with strong Canny edges adjacent to bright ridges (seals 1px dim wall breaks)
    edges_canny = cv2.Canny(cv2.GaussianBlur(gray_u8, (3, 3), 0.8), 55, 130) > 0
    near_bright_wall = cv2.dilate(
        (wall_bright | wall_dim).astype(np.uint8),
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)),
    ) > 0
    wall_canny_patch = edges_canny & detect_mask & (~player_core_excl) & near_bright_wall & (gray > 75.0)

    wall_raw = (wall_bright | wall_dim | wall_canny_patch).astype(np.uint8) * 255

    # Remove tiny isolated 1-3px noise specks
    num_l, labels, stats, _ = cv2.connectedComponentsWithStats(wall_raw, connectivity=8)
    wall_clean = np.zeros_like(wall_raw)
    for lbl in range(1, num_l):
        if stats[lbl, cv2.CC_STAT_AREA] >= 5:
            wall_clean[labels == lbl] = 255

    # Seal tiny 1-2px gaps in wall border without pinching narrow 5-6px corridors shut
    kernel_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    wall_closed = cv2.morphologyEx(wall_clean, cv2.MORPH_CLOSE, kernel_close, iterations=1)
    # Keep wall_seal 1px crisp (8-connected wall = waterproof barrier for 4-connected flood fill!)
    wall_seal = wall_closed

    wall_px_inside = int(((wall_clean > 0) & circle_mask).sum())
    if wall_px_inside < 70:
        return {
            "has_geometry": False,
            "walkable": np.zeros((MM_SIZE, MM_SIZE), dtype=bool),
            "wall": (wall_clean > 0) & circle_mask,
            "barrier": np.ones((MM_SIZE, MM_SIZE), dtype=bool),
            "circle": circle_mask,
            "dist_map": np.zeros((MM_SIZE, MM_SIZE), dtype=np.float32),
            "floor_gray_med": round(floor_gray_med, 1),
            "walkable_px": 0,
            "walkable_ratio": 0.0,
            "wall_px": wall_px_inside,
            "extract_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # 4. Partition the circle strictly by waterproof wall borders + non-floor colorful/bright scenery
    fov_mask = _build_fov_cone_mask(heading_deg, half_angle_deg=34.0, max_r=64.0)
    # Block colorful 3D scenery and overly bright translucent outside regions (exclude player chevron core r<=13!)
    colored_bg = circle_mask & (~player_core_excl) & (~fov_mask) & (rr > 13.0) & (sat > 76.0)
    bright_bg = circle_mask & (~player_core_excl) & (~fov_mask) & (rr > 18.0) & (gray > max(136.0, floor_gray_med + 48.0))
    barrier = (~circle_mask) | (wall_seal > 0) | colored_bg | bright_bg

    free_u8 = (~barrier).astype(np.uint8)
    num_c, cc_labels = cv2.connectedComponents(free_u8, connectivity=4)

    # 5. Find all candidate regions touching the player's immediate neighborhood (r <= 11)
    # and score them to robustly select the true dark-gray interior floor (even when hugging a wall!)
    core_zone = (rr <= 11) & (~barrier)
    cand_lbls = [int(lbl) for lbl in np.unique(cc_labels[core_zone]) if lbl > 0]

    best_lbl = 0
    best_score = -1e9
    rim_total = max(1.0, float(rim_ring.sum()))
    for lbl in cand_lbls:
        reg = cc_labels == lbl
        area = int(reg.sum())
        if area < 45:
            continue
        # Evaluate appearance excluding player blue chevron and FOV cone
        eval_mask = reg & (~player_core_excl) & (~fov_mask)
        if int(eval_mask.sum()) < 25:
            eval_mask = reg & (~player_core_excl)
        if int(eval_mask.sum()) < 10:
            continue

        med_g = float(np.median(gray[eval_mask]))
        std_g = float(np.std(gray[eval_mask]))
        med_s = float(np.median(sat[eval_mask]))
        rim_touch = float((reg & rim_ring).sum()) / rim_total

        # Minimum distance from region to exact minimap center
        ry, rx = np.where(reg & (rr <= 14))
        min_d = float(np.min(np.hypot(rx - MM_CENTER[0], ry - MM_CENTER[1]))) if len(rx) else 12.0

        # Scoring: HSR interior floors are darker (~50-95), lower-saturation, more uniform,
        # and rarely wrap around >50% of the outer minimap rim (unlike exterior 3D background).
        score = 0.0
        # Strong preference for dark/mid-gray floor brightness (sweet spot 45..95)
        score -= abs(med_g - 68.0) * 1.15
        if med_g > 110.0:
            score -= (med_g - 110.0) * 1.8
        # Prefer low saturation (neutral gray floor vs colorful 3D scenery)
        score -= med_s * 0.9
        # Prefer smooth uniform floor texture over noisy 3D scenery
        score -= std_g * 0.8
        # Heavy penalty for wrapping around most of the outer rim (signature of outside background)
        score -= rim_touch * 115.0
        # Mild preference for touching the exact center
        score -= min_d * 2.0
        # Slight bonus for having a reasonable room area (avoid tiny 50px trapped pockets)
        score += min(area, 600) * 0.02

        if score > best_score:
            best_score = score
            best_lbl = lbl

    if best_lbl == 0:
        walkable = np.zeros((MM_SIZE, MM_SIZE), dtype=bool)
        seed_xy = MM_CENTER
    else:
        walkable = cc_labels == best_lbl
        # Fill tiny internal holes (e.g., player chevron pixels) without crossing wall_seal
        walkable_filled = cv2.morphologyEx(
            walkable.astype(np.uint8) * 255,
            cv2.MORPH_CLOSE,
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)),
        )
        walkable = (walkable_filled > 0) & (wall_seal == 0) & circle_mask
        # Keep the single largest component (guaranteed connected)
        n2, cc2, st2, _ = cv2.connectedComponentsWithStats(walkable.astype(np.uint8), connectivity=4)
        if n2 > 1:
            biggest = 1 + int(np.argmax(st2[1:, cv2.CC_STAT_AREA]))
            walkable = cc2 == biggest

        # Pick seed inside walkable closest to player center (100, 100)
        if walkable[MM_CENTER[1], MM_CENTER[0]]:
            seed_xy = MM_CENTER
        else:
            wy, wx = np.where(walkable)
            if len(wx) > 0:
                idx = int(np.argmin((wx - MM_CENTER[0]) ** 2 + (wy - MM_CENTER[1]) ** 2))
                seed_xy = (int(wx[idx]), int(wy[idx]))
            else:
                seed_xy = MM_CENTER

    # 6. Distance transform: distance from every walkable pixel to nearest wall/barrier
    wall_only_free = ((wall_seal == 0) & (~colored_bg) & (~bright_bg)).astype(np.uint8)
    dist_map = cv2.distanceTransform(wall_only_free, cv2.DIST_L2, 5)
    dist_map = np.where(walkable, dist_map, 0.0).astype(np.float32)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    walkable_ratio = float(walkable.sum()) / max(1.0, float(circle_mask.sum()))

    return {
        "has_geometry": True,
        "seed_xy": seed_xy,
        "walkable": walkable,
        "wall": (wall_clean > 0) & circle_mask,
        "barrier": barrier,
        "circle": circle_mask,
        "dist_map": dist_map,
        "floor_gray_med": round(floor_gray_med, 1),
        "walkable_px": int(walkable.sum()),
        "walkable_ratio": round(walkable_ratio, 3),
        "wall_px": wall_px_inside,
        "extract_ms": elapsed_ms,
    }


def _classify_icon_elevation(mm_rgb: np.ndarray, cx: int, cy: int, half_h: int) -> str:
    """Check whether a bright white up/down elevation chevron sits just above or below an icon."""
    hsv = cv2.cvtColor(mm_rgb, cv2.COLOR_RGB2HSV)
    # Bright low-saturation white pixels (elevation arrow ▲ / ▼)
    white = (hsv[:, :, 2] >= 210) & (hsv[:, :, 1] <= 55)
    x1, x2 = max(0, cx - 5), min(MM_SIZE, cx + 6)
    top_y1, top_y2 = max(0, cy - half_h - 6), max(0, cy - half_h)
    bot_y1, bot_y2 = min(MM_SIZE, cy + half_h + 1), min(MM_SIZE, cy + half_h + 7)
    top_cnt = int(white[top_y1:top_y2, x1:x2].sum()) if top_y2 > top_y1 else 0
    bot_cnt = int(white[bot_y1:bot_y2, x1:x2].sum()) if bot_y2 > bot_y1 else 0
    if top_cnt >= 6 and top_cnt >= bot_cnt + 3:
        return "above"
    if bot_cnt >= 6 and bot_cnt >= top_cnt + 3:
        return "below"
    return "same"


def detect_chest_icons(mm_rgb: np.ndarray, walkable: np.ndarray) -> list[dict]:
    """Detect Herta-radar / treasure chest icons on the 200x200 minimap with elevation tagging.

    Calibrated against real HSR champagne-gold chest icons (H in 13..26, S in 38..115, V >= 150)
    with dark outline verification to reject warm 3D wall backgrounds. Also blends in
    template matching automatically if assets/templates/minimap_chest.png exists.
    """
    hsv = cv2.cvtColor(mm_rgb, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(mm_rgb, cv2.COLOR_RGB2GRAY)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    yy, xx = np.mgrid[:MM_SIZE, :MM_SIZE]
    rr = np.hypot(xx - MM_CENTER[0], yy - MM_CENTER[1])

    # Real HSR chest icon fill: warm champagne/gold (H 13..27, S 38..135, V >= 148)
    champagne = (
        (rr >= 10)
        & (rr <= MM_INNER_RADIUS - 3)
        & (h >= 13)
        & (h <= 27)
        & (s >= 38)
        & (s <= 135)
        & (v >= 148)
    )
    cand_u8 = cv2.morphologyEx(
        champagne.astype(np.uint8) * 255,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)),
    )
    num_l, labels, stats, centroids = cv2.connectedComponentsWithStats(cand_u8, connectivity=8)

    near_walkable = (
        cv2.dilate(
            walkable.astype(np.uint8),
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17)),
        )
        > 0
    )

    markers: list[dict] = []
    for lbl in range(1, num_l):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        if area < 14 or area > 260:
            continue
        if bw < 4 or bh < 4 or max(bw, bh) > 22:
            continue
        aspect = max(bw, bh) / max(1.0, float(min(bw, bh)))
        if aspect > 2.2:
            continue
        cx, cy = int(round(centroids[lbl][0])), int(round(centroids[lbl][1]))
        if not (0 <= cx < MM_SIZE and 0 <= cy < MM_SIZE):
            continue

        # Verify dark outline ring around the chest icon (rejects flat yellow 3D wall glow)
        x1, x2 = max(0, cx - bw // 2 - 3), min(MM_SIZE, cx + bw // 2 + 4)
        y1, y2 = max(0, cy - bh // 2 - 3), min(MM_SIZE, cy + bh // 2 + 4)
        border_patch = gray[y1:y2, x1:x2]
        dark_outline_px = int((border_patch < 70).sum())
        if dark_outline_px < 10:
            continue

        elev = _classify_icon_elevation(mm_rgb, cx, cy, max(4, bh // 2))
        reachable = bool(near_walkable[cy, cx])
        dist_from_player = float(math.hypot(cx - MM_CENTER[0], cy - MM_CENTER[1]))
        markers.append(
            {
                "x": cx,
                "y": cy,
                "area": area,
                "elevation": elev,
                "reachable": reachable,
                "source": "hsv_outline",
                "dist_px": round(dist_from_player, 1),
            }
        )

    # Optional high-precision template matching if user captured assets/templates/minimap_chest.png
    if CHEST_TEMPLATE_PATH.exists():
        tpl = cv2.imread(str(CHEST_TEMPLATE_PATH), cv2.IMREAD_COLOR)
        if tpl is not None and tpl.shape[0] <= 40 and tpl.shape[1] <= 40:
            tpl_rgb = cv2.cvtColor(tpl, cv2.COLOR_BGR2RGB)
            res = cv2.matchTemplate(mm_rgb, tpl_rgb, cv2.TM_CCOEFF_NORMED)
            th, tw = tpl_rgb.shape[:2]
            ys, xs = np.where(res >= 0.72)
            for ty, tx in zip(ys, xs):
                cx = int(tx + tw // 2)
                cy = int(ty + th // 2)
                if math.hypot(cx - MM_CENTER[0], cy - MM_CENTER[1]) > MM_INNER_RADIUS - 3:
                    continue
                if any(math.hypot(cx - m["x"], cy - m["y"]) <= 8 for m in markers):
                    continue
                elev = _classify_icon_elevation(mm_rgb, cx, cy, max(4, th // 2))
                markers.append(
                    {
                        "x": cx,
                        "y": cy,
                        "area": int(tw * th),
                        "elevation": elev,
                        "reachable": bool(near_walkable[cy, cx]),
                        "source": "template",
                        "score": round(float(res[ty, tx]), 3),
                        "dist_px": round(float(math.hypot(cx - MM_CENTER[0], cy - MM_CENTER[1])), 1),
                    }
                )

    # Sort: same-floor & reachable first, then nearest to player
    markers.sort(key=lambda m: (0 if m["elevation"] == "same" else 1, 0 if m["reachable"] else 1, m["dist_px"]))
    return markers


def detect_gold_markers(mm_rgb: np.ndarray, walkable: np.ndarray) -> list[dict]:
    """Backwards-compatible alias for detect_chest_icons."""
    return detect_chest_icons(mm_rgb, walkable)


def detect_map_chests(full_im: Image.Image) -> list[dict]:
    """Detect Herta-radar champagne-gold chest icons on a full M big-map screenshot.

    Uses canonical template matching (`assets/templates/map_chest_800.png`, score >= 0.60)
    combined with warm champagne-gold solid-core verification to achieve 0 false positives
    against shop bags, pinball machines, lifts, and minigame diamonds across all planets.
    Returns coordinates in 2560x1440 reference space.
    """
    im_800 = full_im.convert("RGB").resize((800, 450), Image.BILINEAR)
    rgb = np.array(im_800)
    h, w = rgb.shape[:2]
    # Interactive map canvas region (excludes top-left counter pill, top bar, right sidebar, bottom zoom)
    mx1, my1 = int(w * 0.11), int(h * 0.16)
    mx2, my2 = int(w * 0.76), int(h * 0.87)
    roi = rgb[my1:my2, mx1:mx2]
    hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)

    # Primary path: canonical template matching (eliminates all non-chest gold POI icons)
    if MAP_CHEST_TEMPLATE_PATH.exists():
        tpl = np.array(Image.open(MAP_CHEST_TEMPLATE_PATH).convert("RGB"))
        th, tw = tpl.shape[:2]
        if roi.shape[0] >= th and roi.shape[1] >= tw:
            res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(res >= 0.60)
            peaks: list[tuple[int, int, float]] = []
            for py, px in sorted(zip(ys, xs), key=lambda pt: -float(res[pt[0], pt[1]])):
                cx, cy = int(px + tw // 2), int(py + th // 2)
                if any(abs(cx - ox) <= 10 and abs(cy - oy) <= 10 for ox, oy, _ in peaks):
                    continue
                # Quick warm champagne-gold sanity check on the matched center
                patch_hsv = hsv[max(0, cy - 3) : cy + 4, max(0, cx - 3) : cx + 4]
                warm_ok = (
                    (patch_hsv[:, :, 0] >= 12)
                    & (patch_hsv[:, :, 0] <= 28)
                    & (patch_hsv[:, :, 1] >= 32)
                    & (patch_hsv[:, :, 2] >= 145)
                )
                if int(warm_ok.sum()) < 8:
                    continue
                peaks.append((cx, cy, round(float(res[py, px]), 3)))
            found = [
                {
                    "x": int(round((mx1 + cx) * 2560.0 / w)),
                    "y": int(round((my1 + cy) * 1440.0 / h)),
                    "score": sc,
                }
                for cx, cy, sc in peaks
            ]
            found.sort(key=lambda c: (c["y"], c["x"]))
            return found

    # Fallback path if template file is missing: HSV + solid-core filter
    mask = (
        (hsv[:, :, 0] >= 13)
        & (hsv[:, :, 0] <= 26)
        & (hsv[:, :, 1] >= 38)
        & (hsv[:, :, 1] <= 118)
        & (hsv[:, :, 2] >= 150)
    )
    u8 = cv2.morphologyEx(
        mask.astype(np.uint8) * 255,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)),
    )
    num_l, _, stats, centroids = cv2.connectedComponentsWithStats(u8, connectivity=8)
    found_fb: list[dict] = []
    rh, rw = roi.shape[:2]
    for lbl in range(1, num_l):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        if not (25 <= area <= 180) or bw < 6 or bh < 6 or max(bw, bh) > 20:
            continue
        lx, ly = int(round(centroids[lbl][0])), int(round(centroids[lbl][1]))
        cx1, cx2 = max(0, lx - 3), min(rw, lx + 4)
        cy1, cy2 = max(0, ly - 3), min(rh, ly + 4)
        if float(gray[cy1:cy2, cx1:cx2].mean()) < 135.0 or float(mask[cy1:cy2, cx1:cx2].mean()) < 0.35:
            continue
        found_fb.append({"x": int(round((mx1 + lx) * 2560.0 / w)), "y": int(round((my1 + ly) * 1440.0 / h)), "area": area})
    found_fb.sort(key=lambda c: (c["y"], c["x"]))
    return found_fb


def snap_to_walkable(
    target: tuple[int, int],
    walkable: np.ndarray,
    dist_map: np.ndarray,
    max_radius: int = 16,
) -> tuple[int, int] | None:
    """Snap a target point onto the nearest safe walkable pixel if it sits on an icon/wall."""
    tx = max(0, min(MM_SIZE - 1, int(target[0])))
    ty = max(0, min(MM_SIZE - 1, int(target[1])))
    if walkable[ty, tx] and dist_map[ty, tx] >= 1.5:
        return (tx, ty)

    ys, xs = np.where(walkable)
    if len(xs) == 0:
        return None
    d2 = (xs - tx) ** 2 + (ys - ty) ** 2
    mask = d2 <= max_radius ** 2
    if not np.any(mask):
        return None
    cand_x = xs[mask]
    cand_y = ys[mask]
    cand_d = np.sqrt(d2[mask])
    # Prefer close points with decent wall clearance
    clearance = dist_map[cand_y, cand_x]
    score = cand_d - np.minimum(clearance, 4.0) * 0.6
    best_i = int(np.argmin(score))
    return (int(cand_x[best_i]), int(cand_y[best_i]))


def pick_auto_target(
    walkable: np.ndarray,
    dist_map: np.ndarray,
    seed_xy: tuple[int, int] = MM_CENTER,
    target_angle_deg: float | None = None,
) -> tuple[int, int] | None:
    """Choose either the furthest reachable safe point, or the furthest point near target_angle_deg."""
    ys, xs = np.where(walkable & (dist_map >= 2.0))
    if len(xs) == 0:
        ys, xs = np.where(walkable)
    if len(xs) == 0:
        return None

    sx0, sy0 = seed_xy
    dx = xs - sx0
    dy = ys - sy0
    rr = np.hypot(dx, dy)

    if target_angle_deg is not None:
        ang = (np.degrees(np.arctan2(dx, -dy)) + 360.0) % 360.0
        diff = np.abs(((ang - target_angle_deg + 180.0) % 360.0) - 180.0)
        # Prefer points within ±28° of requested compass heading, maximized by distance
        in_sector = diff <= 28.0
        if np.any(in_sector):
            score = rr[in_sector] - diff[in_sector] * 0.6 + np.minimum(dist_map[ys[in_sector], xs[in_sector]], 6.0)
            idx = int(np.argmax(score))
            return (int(xs[in_sector][idx]), int(ys[in_sector][idx]))

    # Compute true geodesic distance from seed via BFS so we pick the furthest *corridor* end
    # (which forces testing corner-turning routes instead of just straight lines!)
    geo = np.full((MM_SIZE, MM_SIZE), -1.0, dtype=np.float32)
    q = [(sx0, sy0)]
    geo[sy0, sx0] = 0.0
    head = 0
    while head < len(q):
        cx, cy = q[head]
        head += 1
        base = geo[cy, cx]
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if 0 <= nx < MM_SIZE and 0 <= ny < MM_SIZE and walkable[ny, nx] and geo[ny, nx] < 0:
                geo[ny, nx] = base + 1.0
                q.append((nx, ny))

    # Prefer furthest reachable point with good wall clearance (>= 2.0px)
    safe = walkable & (geo > 10.0) & (dist_map >= 2.0)
    if not np.any(safe):
        safe = walkable & (geo > 5.0)
    if not np.any(safe):
        return None
    sy, sx = np.where(safe)
    # Slight bonus for non-straight detour (geo / euclid) to highlight obstacle avoidance in demos
    euclid = np.maximum(1.0, np.hypot(sx - sx0, sy - sy0))
    detour_bonus = np.minimum(1.8, geo[sy, sx] / euclid)
    score = geo[sy, sx] * (0.7 + 0.3 * detour_bonus)
    best_i = int(np.argmax(score))
    return (int(sx[best_i]), int(sy[best_i]))


def astar_centerline(
    walkable: np.ndarray,
    dist_map: np.ndarray,
    start: tuple[int, int],
    goal: tuple[int, int],
    wall_weight: float = 14.0,
) -> list[tuple[int, int]]:
    """8-connected A* biased toward corridor centerlines using Euclidean distance transform."""
    sx, sy = start
    gx, gy = goal
    if (sx, sy) == (gx, gy):
        return [(sx, sy)]

    # Precompute per-pixel traversal multiplier: high penalty near walls, ~1.0 in corridor center
    safe_d = np.maximum(dist_map, 0.75)
    penalty = 1.0 + wall_weight / (safe_d * safe_d)
    # Clamp penalty so narrow 3-4px corridors remain traversable when no wider path exists
    penalty = np.minimum(penalty, 25.0).astype(np.float32)

    g_score = np.full((MM_SIZE, MM_SIZE), np.inf, dtype=np.float32)
    g_score[sy, sx] = 0.0
    came_from: dict[tuple[int, int], tuple[int, int]] = {}

    open_heap: list[tuple[float, int, int]] = [(float(math.hypot(gx - sx, gy - sy)), sx, sy)]
    closed = np.zeros((MM_SIZE, MM_SIZE), dtype=bool)

    neighbors = (
        (1, 0, 1.0),
        (-1, 0, 1.0),
        (0, 1, 1.0),
        (0, -1, 1.0),
        (1, 1, 1.4142),
        (1, -1, 1.4142),
        (-1, 1, 1.4142),
        (-1, -1, 1.4142),
    )

    while open_heap:
        _, cx, cy = heapq.heappop(open_heap)
        if closed[cy, cx]:
            continue
        closed[cy, cx] = True
        if cx == gx and cy == gy:
            path = [(gx, gy)]
            cur = (gx, gy)
            while cur in came_from:
                cur = came_from[cur]
                path.append(cur)
            path.reverse()
            return path

        cur_g = float(g_score[cy, cx])
        for dx, dy, step in neighbors:
            nx, ny = cx + dx, cy + dy
            if not (0 <= nx < MM_SIZE and 0 <= ny < MM_SIZE):
                continue
            if closed[ny, nx] or not walkable[ny, nx]:
                continue
            # Prevent diagonal corner-cutting across wall pixels
            if dx != 0 and dy != 0:
                if not (walkable[cy, nx] and walkable[ny, cx]):
                    continue
            ng = cur_g + step * float(penalty[ny, nx])
            if ng < float(g_score[ny, nx]):
                g_score[ny, nx] = ng
                came_from[(nx, ny)] = (cx, cy)
                h = math.hypot(gx - nx, gy - ny)
                heapq.heappush(open_heap, (ng + h, nx, ny))

    return []


def _point_line_dist(pt: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> float:
    ax, ay = a
    bx, by = b
    px, py = pt
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / float(dx * dx + dy * dy)))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def simplify_rdp(path: list[tuple[int, int]], eps: float = 3.2) -> list[tuple[int, int]]:
    """Ramer-Douglas-Peucker simplification to turn dense pixel paths into clean waypoints."""
    if len(path) <= 2:
        return list(path)
    a, b = path[0], path[-1]
    max_d = -1.0
    max_i = 0
    for i in range(1, len(path) - 1):
        d = _point_line_dist(path[i], a, b)
        if d > max_d:
            max_d = d
            max_i = i
    if max_d > eps:
        left = simplify_rdp(path[: max_i + 1], eps)
        right = simplify_rdp(path[max_i:], eps)
        return left[:-1] + right
    return [a, b]


def waypoints_to_nav_segments(
    waypoints: list[tuple[int, int]],
    px_per_sec: float = DEFAULT_PX_PER_SEC,
) -> list[dict]:
    """Convert simplified minimap waypoints into nav_ctrl compass headings + sprint durations."""
    segs: list[dict] = []
    for i in range(len(waypoints) - 1):
        x1, y1 = waypoints[i]
        x2, y2 = waypoints[i + 1]
        dx = x2 - x1
        dy = y2 - y1
        dist_px = math.hypot(dx, dy)
        if dist_px < 1.5:
            continue
        # Compass angle: 0=North(0,-1), 90=East(1,0), 180=South(0,1), 270=West(-1,0)
        heading = (math.degrees(math.atan2(dx, -dy)) + 360.0) % 360.0
        est_ms = int(round((dist_px / max(1.0, px_per_sec)) * 1000.0))
        est_ms = max(250, min(6000, est_ms))
        segs.append(
            {
                "from": [x1, y1],
                "to": [x2, y2],
                "heading_deg": round(heading, 1),
                "cardinal": obs_mod.cardinal_ascii(heading),
                "dist_px": round(dist_px, 1),
                "est_sprint_ms": est_ms,
                "cmd_hint": f"turn_to:{int(round(heading))} sprint:{est_ms}",
            }
        )
    return segs


def render_diagnostic_panel(
    mm_rgb: np.ndarray,
    seg_info: dict,
    path: list[tuple[int, int]],
    waypoints: list[tuple[int, int]],
    goal: tuple[int, int] | None,
    markers: list[dict],
    title: str = "",
) -> Image.Image:
    """Render a 4-panel horizontal diagnostic strip (Original | Mask | Clearance | Plan)."""
    scale = 1
    S = MM_SIZE * scale
    walkable = seg_info["walkable"]
    wall = seg_info["wall"]
    dist_map = seg_info["dist_map"]

    # Panel 1: Original minimap + effective circle + gold markers
    p1 = mm_rgb.copy()
    cv2.circle(p1, MM_CENTER, MM_INNER_RADIUS, (110, 210, 255), 1)
    for m in markers:
        cv2.circle(p1, (m["x"], m["y"]), 6, (255, 220, 40), 1)

    # Panel 2: Walkable interior (green tint) + detected wall borders (red)
    p2 = (mm_rgb.astype(np.float32) * 0.45).astype(np.uint8)
    p2[walkable] = np.clip(p2[walkable].astype(np.int16) + np.array([0, 125, 45]), 0, 255).astype(np.uint8)
    p2[wall] = np.array([255, 65, 65], dtype=np.uint8)
    cv2.circle(p2, MM_CENTER, 3, (0, 220, 255), -1)

    # Panel 3: Distance transform (centerline safety field)
    dmax = max(1.0, float(dist_map.max()))
    d_norm = np.clip(dist_map / dmax * 255.0, 0, 255).astype(np.uint8)
    p3_bgr = cv2.applyColorMap(d_norm, cv2.COLORMAP_INFERNO)
    p3 = cv2.cvtColor(p3_bgr, cv2.COLOR_BGR2RGB)
    p3[~walkable] = (18, 18, 22)

    # Panel 4: Planned A* path + simplified waypoints + arrows
    p4 = mm_rgb.copy()
    # Slight green overlay for walkable
    overlay = p4.copy()
    overlay[walkable] = np.clip(overlay[walkable].astype(np.int16) + np.array([0, 55, 25]), 0, 255).astype(np.uint8)
    p4 = cv2.addWeighted(p4, 0.6, overlay, 0.4, 0)
    if len(path) >= 2:
        pts = np.array(path, dtype=np.int32).reshape(-1, 1, 2)
        cv2.polylines(p4, [pts], False, (80, 255, 160), 1, lineType=cv2.LINE_AA)
    for i in range(len(waypoints) - 1):
        cv2.arrowedLine(
            p4,
            waypoints[i],
            waypoints[i + 1],
            (255, 230, 50),
            2,
            tipLength=0.22,
            line_type=cv2.LINE_AA,
        )
    for idx, wp in enumerate(waypoints):
        col = (0, 220, 255) if idx == 0 else ((255, 80, 180) if idx == len(waypoints) - 1 else (255, 235, 60))
        cv2.circle(p4, wp, 3, col, -1)
    if goal is not None:
        cv2.circle(p4, goal, 5, (255, 80, 180), 1)

    pad = 4
    header_h = 24
    canvas = Image.new("RGB", (S * 4 + pad * 5, S + header_h + pad * 2), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)
    labels = [
        f"1. Raw ({title})" if title else "1. Raw Minimap",
        f"2. Walkable {int(seg_info['walkable_ratio']*100)}% / Wall(R)",
        "3. Wall Clearance (Centerline)",
        f"4. A* Path ({max(0, len(waypoints)-1)} segs)",
    ]
    for i, (arr, lbl) in enumerate(zip((p1, p2, p3, p4), labels)):
        x0 = pad + i * (S + pad)
        canvas.paste(Image.fromarray(arr), (x0, header_h + pad))
        draw.text((x0 + 3, 5), lbl, fill=(230, 235, 240))
    return canvas


def plan_from_pil(
    im: Image.Image,
    label: str = "live",
    target: tuple[int, int] | None = None,
    target_angle: float | None = None,
    auto_furthest: bool = False,
    prefer_gold: bool = False,
    px_per_sec: float = DEFAULT_PX_PER_SEC,
    render_diag: bool = True,
    snap_radius: int = 16,
) -> tuple[dict, Image.Image | None]:
    """Plan a route on the minimap.

    Args:
        target:      explicit goal in the normalized 200x200 minimap space.
        snap_radius: how far (in normalized px) a goal that sits outside the
                     walkable region may be snapped onto the nearest walkable
                     pixel.  Quest markers are frequently clamped to the minimap
                     rim (i.e. outside the walkable polygon), so a generous radius
                     is needed to get a usable route at all.
    """
    t0 = time.perf_counter()
    im_rgb = im.convert("RGB")
    heading_deg, heading_iou = obs_mod.detect_minimap_heading(im_rgb)
    mm_rgb = crop_minimap_rgb(im_rgb)

    seg_info = extract_walkable_mask(mm_rgb, heading_deg=heading_deg)
    walkable = seg_info["walkable"]
    dist_map = seg_info["dist_map"]
    seed_xy = seg_info.get("seed_xy", MM_CENTER)
    markers = detect_chest_icons(mm_rgb, walkable)
    same_floor_markers = [m for m in markers if m["elevation"] == "same" and m["reachable"]]

    chosen_goal: tuple[int, int] | None = None
    goal_source = "none"
    if not seg_info.get("has_geometry", True):
        goal_source = "NO_MINIMAP_GEOMETRY"
    elif target is not None:
        chosen_goal = snap_to_walkable(target, walkable, dist_map, max_radius=snap_radius)
        goal_source = "explicit_target"
    elif prefer_gold:
        if same_floor_markers:
            chosen_goal = snap_to_walkable(
                (same_floor_markers[0]["x"], same_floor_markers[0]["y"]),
                walkable,
                dist_map,
                max_radius=22,
            )
            goal_source = "chest_same_floor"
        elif markers:
            goal_source = "CHEST_OTHER_FLOOR"
        else:
            goal_source = "NO_SAME_FLOOR_CHEST"
    elif target_angle is not None:
        chosen_goal = pick_auto_target(walkable, dist_map, seed_xy=seed_xy, target_angle_deg=target_angle)
        goal_source = f"angle_{int(round(target_angle))}"
    elif auto_furthest or target is None:
        chosen_goal = pick_auto_target(walkable, dist_map, seed_xy=seed_xy, target_angle_deg=None)
        goal_source = "auto_furthest"

    path: list[tuple[int, int]] = []
    waypoints: list[tuple[int, int]] = []
    segments: list[dict] = []
    if chosen_goal is not None:
        path = astar_centerline(walkable, dist_map, seed_xy, chosen_goal)
        if path:
            waypoints = simplify_rdp(path, eps=3.2)
            segments = waypoints_to_nav_segments(waypoints, px_per_sec=px_per_sec)

    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    result = {
        "ok": bool(path),
        "has_geometry": seg_info.get("has_geometry", True),
        "image": label,
        "player_heading_deg": heading_deg,
        "player_heading_iou": heading_iou,
        "floor_gray_med": seg_info["floor_gray_med"],
        "walkable_px": seg_info["walkable_px"],
        "walkable_ratio": seg_info["walkable_ratio"],
        "gold_markers": markers,
        "same_floor_chests": same_floor_markers,
        "goal_source": goal_source,
        "goal_xy": list(chosen_goal) if chosen_goal else None,
        "path_px_len": len(path),
        "waypoints": [list(wp) for wp in waypoints],
        "segments": segments,
        "first_cmd": segments[0]["cmd_hint"] if segments else None,
        "extract_ms": seg_info["extract_ms"],
        "total_ms": total_ms,
    }
    diag = (
        render_diagnostic_panel(
            mm_rgb,
            seg_info,
            path,
            waypoints,
            chosen_goal,
            markers,
            title=label[:16],
        )
        if render_diag
        else None
    )
    return result, diag


def plan_from_image(
    img_path: pathlib.Path,
    target: tuple[int, int] | None = None,
    target_angle: float | None = None,
    auto_furthest: bool = False,
    prefer_gold: bool = False,
    px_per_sec: float = DEFAULT_PX_PER_SEC,
) -> tuple[dict, Image.Image | None]:
    im = Image.open(img_path)
    res, diag = plan_from_pil(
        im,
        label=img_path.stem,
        target=target,
        target_angle=target_angle,
        auto_furthest=auto_furthest,
        prefer_gold=prefer_gold,
        px_per_sec=px_per_sec,
        render_diag=True,
    )
    res["image"] = str(img_path)
    return res, diag


def plan_from_live_screen(
    target: tuple[int, int] | None = None,
    target_angle: float | None = None,
    auto_furthest: bool = False,
    prefer_gold: bool = True,
    px_per_sec: float = DEFAULT_PX_PER_SEC,
    render_diag: bool = False,
) -> tuple[dict, Image.Image | None]:
    """Capture current foreground screen directly via GDI BitBlt and run local A* planning."""
    from win_capture import FastScreenGrabber

    with FastScreenGrabber() as grabber:
        bgr = grabber.grab()
    im = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    return plan_from_pil(
        im,
        label="live",
        target=target,
        target_angle=target_angle,
        auto_furthest=auto_furthest,
        prefer_gold=prefer_gold,
        px_per_sec=px_per_sec,
        render_diag=render_diag,
    )


def run_batch(batch_dir: pathlib.Path, batch_out: pathlib.Path, limit: int = 8) -> dict:
    """Run offline prototype across diverse cached screenshots and stack diagnostic strips."""
    candidates: list[pathlib.Path] = []
    for p in sorted(batch_dir.rglob("*")):
        if p.suffix.lower() not in (".jpg", ".png"):
            continue
        if "planner_" in p.name or "minimap_samples" in p.name:
            continue
        try:
            with Image.open(p) as im:
                w, h = im.size
                if w >= 1280 and abs(w / h - 16 / 9) < 0.05:
                    deg, iou = obs_mod.detect_minimap_heading(im)
                    if deg >= 0 and iou >= 0.45:
                        candidates.append(p)
        except Exception:
            continue

    # Pick evenly spaced diverse scenes across dates/planets
    if len(candidates) > limit:
        idxs = [int(round(i * (len(candidates) - 1) / (limit - 1))) for i in range(limit)]
        picked = [candidates[i] for i in idxs]
    else:
        picked = candidates

    strips: list[Image.Image] = []
    results: list[dict] = []
    for p in picked:
        res, diag = plan_from_image(p, auto_furthest=True)
        results.append(res)
        if diag is not None:
            strips.append(diag)

    if strips:
        w = max(im.width for im in strips)
        h = sum(im.height for im in strips)
        sheet = Image.new("RGB", (w, h), (15, 16, 20))
        y = 0
        for s in strips:
            sheet.paste(s, (0, y))
            y += s.height
        batch_out.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(batch_out, quality=88)

    ok_cnt = sum(1 for r in results if r["ok"])
    avg_ms = round(sum(r["total_ms"] for r in results) / max(1, len(results)), 1)
    return {
        "ok": ok_cnt == len(results) and len(results) > 0,
        "tested": len(results),
        "planned_ok": ok_cnt,
        "avg_total_ms": avg_ms,
        "batch_out": str(batch_out),
        "cases": [
            {
                "image": pathlib.Path(r["image"]).name,
                "ok": r["ok"],
                "walkable_ratio": r["walkable_ratio"],
                "segments": len(r["segments"]),
                "first_cmd": r["first_cmd"],
                "gold_markers": len(r["gold_markers"]),
                "total_ms": r["total_ms"],
            }
            for r in results
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Minimap local A* path-planning prototype.")
    parser.add_argument("--image", type=str, help="Path to a 16:9 HSR game screenshot.")
    parser.add_argument("--target", type=str, help="Explicit minimap target x,y in 0..199.")
    parser.add_argument("--target-angle", type=float, help="Target compass heading deg (0=N, 90=E).")
    parser.add_argument("--auto-furthest", action="store_true", help="Auto-pick furthest corridor end.")
    parser.add_argument("--prefer-gold", action="store_true", help="Target nearest detected gold marker.")
    parser.add_argument("--debug-out", type=str, help="Save 4-panel diagnostic image to this path.")
    parser.add_argument("--batch-dir", type=str, help="Batch-test screenshots under this directory.")
    parser.add_argument("--batch-out", type=str, default="cache/observe/planner_batch.jpg")
    parser.add_argument("--batch-limit", type=int, default=8)
    args = parser.parse_args()

    if args.batch_dir:
        summary = run_batch(
            pathlib.Path(args.batch_dir),
            pathlib.Path(args.batch_out),
            limit=args.batch_limit,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if summary["ok"] else 1

    if not args.image:
        parser.error("Provide --image <path> or --batch-dir <dir>")

    target_xy = None
    if args.target:
        parts = [int(v.strip()) for v in args.target.split(",")]
        if len(parts) != 2:
            parser.error("--target must be x,y")
        target_xy = (parts[0], parts[1])

    res, diag = plan_from_image(
        pathlib.Path(args.image),
        target=target_xy,
        target_angle=args.target_angle,
        auto_furthest=args.auto_furthest,
        prefer_gold=args.prefer_gold,
    )
    if args.debug_out and diag is not None:
        out_p = pathlib.Path(args.debug_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        diag.save(out_p, quality=90)
        res["debug_out"] = str(out_p)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
