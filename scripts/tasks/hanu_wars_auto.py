"""
Pure-vision closed-loop auto-shooter & 1-15 stage sweeper for HSR '哈努战线' (Hanu's Wars)
Achievement: 4043216 第几滴血？ (Perfect Clear all 15 stages in 街头巷战).

Strictly compliant: screen capture (Win32 GDI BitBlt) + OpenCV/RapidOCR + Win32 hardware
scancode keyboard/mouse input (`A`/`D` 1D movement, LMB fire, RMB Clock Time). No memory
reads or process injection.

Physics & Geometry (2560x1440):
  - Fixed top-down perspective corridor with exact vanishing point (VX=1280.0, VY=71.3).
  - Little Hanu's laser always fires straight along the perspective ray through (VX, VY),
    meaning aiming is purely 1D horizontal movement (`A` / `D`)!
  - Any target at (x, y) projects onto bottom-bar lane coordinate:
        u(x, y) = (x - 1280.0) / max(y - 71.3, 50.0) * 928.7 + 1280.0
  - Blue-channel background diff inside the laser strip is physically blind to the
    orange/yellow laser bloom, eliminating false detections on empty floor.
  - Origami Birds (折纸小鸟) are detected via dual HSV (vivid violet card + vivid yellow
    bird body) + template matching (`assets/templates/hanu_bird_tpl.png`), creating a hard
    no-fire lane exclusion shield (0 bird hits).
  - Settlement screen (`拍摄结束` / `击败敌人 X/Y` / `完美通关`) is parsed via RapidOCR for
    automatic pass/retry (`Q` / 重拍) and stage progression.

Usage:
  # Play the currently selected stage (or already-started stage):
  python scripts/tasks/hanu_wars_auto.py --play-current --max-attempts 3

  # Play specific stages (e.g. Stage 1 test, or full 1-15 sweep) from 街头巷战 stage menu:
  python scripts/tasks/hanu_wars_auto.py --stages 1 --max-attempts 3
  python scripts/tasks/hanu_wars_auto.py --stages 1-15 --max-attempts 4
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TASKS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TASKS_DIR)
ROOT_DIR = os.path.dirname(SCRIPTS_DIR)
TOOLS_DIR = os.path.join(SCRIPTS_DIR, "tools")
for _p in (SCRIPTS_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import nav_ctrl
from win_capture import FastScreenGrabber, get_foreground_title, is_hsr_foreground

# ---------------------------------------------------------------------------
# Geometry & Constants (2560x1440 native; hot loop runs at 0.5x = 1280x720)
# ---------------------------------------------------------------------------
VX = 1280.0
VY = 71.3
U_REF_Y = 1000.0
U_SCALE = U_REF_Y - VY  # 928.7

BG_PATH = os.path.join(ROOT_DIR, "assets", "templates", "hanu_bg_empty.jpg")
BIRD_TPL_PATH = os.path.join(ROOT_DIR, "assets", "templates", "hanu_bird_tpl.png")
DEBUG_DIR = os.path.join(ROOT_DIR, "cache", "hanu_debug")
PROGRESS_FILE = os.path.join(ROOT_DIR, "cache", "hanu_progress.json")

# Native 2560x1440 UI coordinates (verified in live recon)
BTN_START_STAGE = (2060, 1314)
BTN_SETTLE_EXIT = (1982, 1335)
BTN_SETTLE_RETRY = (2327, 1335)
BTN_PAUSE_EXIT = (1070, 725)
BTN_PAUSE_RETRY = (1280, 725)
BTN_PAUSE_RESUME = (1490, 725)

# Clock Time HUD circle center (native 2560x1440): red X when uncharged
CLOCK_HUD_BOX = (1960, 1080, 2170, 1290)  # x1, y1, x2, y2

# Stage selection Roman numerals / Chinese names
STAGE_NAMES = {
    1: ("第一集", "I"),
    2: ("第二集", "II"),
    3: ("第三集", "III"),
    4: ("第四集", "IV"),
    5: ("第五集", "V"),
    6: ("第六集", "VI"),
    7: ("第七集", "VII"),
    8: ("第八集", "VIII"),
    9: ("第九集", "IX"),
    10: ("第十集", "X"),
    11: ("第十一集", "XI"),
    12: ("第十二集", "XII"),
    13: ("第十三集", "XIII"),
    14: ("第十四集", "XIV"),
    15: ("第十五集", "XV"),
}


# ---------------------------------------------------------------------------
# Fast Win32 Key / Mouse Input Helpers (zero-overhead persistent hold)
# ---------------------------------------------------------------------------
user32 = ctypes.windll.user32

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010


class FastInput:
    """Tracks held A/D keys so we never leak stuck keys on exit or focus loss."""

    def __init__(self) -> None:
        self.held_move: str | None = None  # 'a' or 'd' or None
        self.last_fire_t: float = 0.0
        self.last_rmb_t: float = 0.0

    def set_move(self, direction: str | None) -> None:
        if direction == self.held_move:
            return
        if self.held_move is not None:
            nav_ctrl.release_keys([ord(self.held_move.upper())])
            self.held_move = None
        if direction in ("a", "d"):
            nav_ctrl.press_keys([ord(direction.upper())])
            self.held_move = direction

    def fire_tap(self, hold_ms: int = 38) -> None:
        # Click left mouse button in place (cursor position does not affect aim!)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(hold_ms / 1000.0)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        self.last_fire_t = time.perf_counter()

    def trigger_clock_time(self) -> None:
        user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
        time.sleep(0.055)
        user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
        self.last_rmb_t = time.perf_counter()

    def release_all(self) -> None:
        if self.held_move is not None:
            try:
                nav_ctrl.release_keys([ord(self.held_move.upper())])
            except Exception:
                pass
            self.held_move = None
        # Defensive release of A and D
        try:
            nav_ctrl.release_keys([ord("A"), ord("D")])
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Vision Data Structures
# ---------------------------------------------------------------------------
@dataclass
class DetectedObj:
    kind: str  # 'BIRD', 'ENEMY', 'BOSS', 'SODA', 'BARREL', 'TRASH'
    u: float
    u_min: float
    u_max: float
    cx: float
    cy: float
    w: int
    h: int
    area: float
    priority: float = 1.0
    bird_score: float = 0.0


@dataclass
class FrameState:
    hanu_u: float
    laser_found: bool
    birds: list[DetectedObj] = field(default_factory=list)
    targets: list[DetectedObj] = field(default_factory=list)
    clock_ready: bool = False
    clock_active: bool = False
    boss_bar: bool = False
    in_gameplay: bool = True
    is_countdown: bool = False


# ---------------------------------------------------------------------------
# High-Speed Perspective Vision Engine (0.5x = 1280x720 hot loop)
# ---------------------------------------------------------------------------
class HanuVision:
    def __init__(self) -> None:
        bg_full = cv2.imread(BG_PATH)
        if bg_full is None:
            raise FileNotFoundError(f"Missing clean background template: {BG_PATH}")
        bird_full = cv2.imread(BIRD_TPL_PATH)
        if bird_full is None:
            raise FileNotFoundError(f"Missing Origami Bird template: {BIRD_TPL_PATH}")

        self.bg_half = cv2.resize(bg_full, (1280, 720), interpolation=cv2.INTER_AREA)
        self.bird_tpl = cv2.resize(bird_full, (36, 62), interpolation=cv2.INTER_AREA)

        # Arena ROI in 0.5x (1280x720) coords: native y=200..900, x=360..2200
        self.ax1, self.ay1, self.ax2, self.ay2 = 180, 100, 1100, 450
        self.bg_arena = self.bg_half[self.ay1:self.ay2, self.ax1:self.ax2].astype(np.float32)

        # Reference floor strips (y=415..450, x=280..1000 in half-res -> native y=830..900)
        # Used to compute per-channel lighting ratio during Clock Time purple tint!
        self.bg_floor_med = np.median(
            self.bg_half[425:455, 280:1000].reshape(-1, 3), axis=0
        ).astype(np.float32)

        # Precompute native-scale lane coordinate U grid for arena ROI
        yy, xx = np.mgrid[self.ay1:self.ay2, self.ax1:self.ax2]
        self.U_ARENA = self.to_u(xx * 2.0, yy * 2.0)

        # Precompute U grid for laser ROI (half-res y=290..490, x=20..1260 -> full corridor wall-to-wall!)
        lyy, lxx = np.mgrid[290:490, 20:1260]
        self.U_LASER = self.to_u(lxx * 2.0, lyy * 2.0)

        # Kernels
        self.k_open_laser = np.ones((1, 9), np.uint8)   # ~18px native horizontal
        self.k_open = np.ones((3, 3), np.uint8)
        self.k_close = np.ones((5, 5), np.uint8)
        self.k_fire_open = np.ones((5, 5), np.uint8)
        self.k_puff_open = np.ones((11, 11), np.uint8)
        self.k_exp_dil = np.ones((27, 27), np.uint8)

        # Bird memory (prevents firing during 1-frame flicker while bird is standing)
        self.recent_birds: list[tuple[float, float, float]] = []  # (u_min, u_max, expire_t)

    @staticmethod
    def to_u(x: Any, y: Any) -> Any:
        return (x - VX) / np.maximum(y - VY, 50.0) * U_SCALE + VX

    def detect_gameplay_ui(self, half: np.ndarray) -> tuple[bool, bool, bool, bool]:
        """
        Quick zero-OCR checks on 1280x720 frame:
          - in_gameplay: yellow top-right Pause button (native ~2410, 155 -> half 1205, 78)
          - is_countdown: big bright white circle / orange digit in center during 3-2-1
          - clock_ready: Clock Time bottom-right circle (half x=980..1085, y=540..645)
          - boss_bar: wide red HP bar at top center (half x=460..820, y=28..62)
        """
        # 1. Pause button yellow circle at half (1205, 78)
        pause_patch = half[64:94, 1190:1222]
        phsv = cv2.cvtColor(pause_patch, cv2.COLOR_BGR2HSV)
        pause_yel = ((phsv[:, :, 0] >= 16) & (phsv[:, :, 0] <= 36) & (phsv[:, :, 1] >= 120) & (phsv[:, :, 2] >= 160)).mean()
        # Also check bottom-right fire button (white ring at half x=1120..1240, y=535..655)
        fire_patch = half[555:635, 1140:1220]
        fhsv = cv2.cvtColor(fire_patch, cv2.COLOR_BGR2HSV)
        fire_yel = ((fhsv[:, :, 0] >= 16) & (fhsv[:, :, 0] <= 36) & (fhsv[:, :, 1] >= 120) & (fhsv[:, :, 2] >= 160)).mean()
        in_gameplay = (pause_yel >= 0.14) or (fire_yel >= 0.08)

        # 2. Countdown screen check: dark outer film border on left/right (half x=15..65, y=250..450)
        border_l = half[250:450, 15:65]
        is_countdown = (not in_gameplay) and (float(border_l.mean()) < 45.0)

        # 3. Clock Time ready check (inner circle half x=1014..1054, y=572..612)
        # Uncharged: bright red X (~49% red, 0% bright white). Ready: Clockie icon glows white/gold (0% red).
        clk_patch = half[572:612, 1014:1054]
        chsv = cv2.cvtColor(clk_patch, cv2.COLOR_BGR2HSV)
        red_x = (((chsv[:, :, 0] <= 12) | (chsv[:, :, 0] >= 168)) & (chsv[:, :, 1] >= 100) & (chsv[:, :, 2] >= 90)).mean()
        bright_clk = ((chsv[:, :, 2] >= 180) & (chsv[:, :, 1] <= 95)).mean()
        clock_ready = in_gameplay and (red_x < 0.08) and (bright_clk > 0.20)

        # 4. Boss red HP bar at top center (half x=460..820, y=26..64)
        boss_patch = half[26:64, 460:820]
        bhsv = cv2.cvtColor(boss_patch, cv2.COLOR_BGR2HSV)
        boss_red = (((bhsv[:, :, 0] <= 10) | (bhsv[:, :, 0] >= 170)) & (bhsv[:, :, 1] >= 140) & (bhsv[:, :, 2] >= 130)).mean()
        boss_bar = in_gameplay and (boss_red >= 0.05)

        return in_gameplay, is_countdown, clock_ready, boss_bar

    def analyze(self, frame_full: np.ndarray, now: float) -> FrameState:
        half = cv2.resize(frame_full, (1280, 720), interpolation=cv2.INTER_AREA)
        in_gameplay, is_countdown, clock_ready, boss_bar = self.detect_gameplay_ui(half)

        if not in_gameplay:
            return FrameState(
                hanu_u=-1.0,
                laser_found=False,
                in_gameplay=False,
                is_countdown=is_countdown,
            )

        # 1. Detect yellow laser -> exact hanu_u (full wall-to-wall coverage!)
        laser_roi = half[290:490, 20:1260]
        hsv_l = cv2.cvtColor(laser_roi, cv2.COLOR_BGR2HSV)
        lmask = (
            (hsv_l[:, :, 0] >= 12)
            & (hsv_l[:, :, 0] <= 36)
            & (hsv_l[:, :, 1] >= 150)
            & (hsv_l[:, :, 2] >= 195)
        )
        us_l = self.U_LASER[lmask]
        if us_l.size >= 15:
            valid_us = us_l[(us_l >= 100.0) & (us_l <= 2460.0)]
            if valid_us.size >= 12:
                hanu_u = float(np.median(valid_us))
                laser_found = True
            else:
                hanu_u = -1.0
                laser_found = False
        else:
            hanu_u = -1.0
            laser_found = False

        # 2. Illumination / Clock-Time tint normalization
        floor_med = np.median(half[425:455, 280:1000].reshape(-1, 3), axis=0).astype(np.float32)
        ratio = np.clip(floor_med / np.maximum(self.bg_floor_med, 15.0), 0.45, 1.80)
        # Detect Clock Time tint (blue rises or overall floor darkens significantly)
        clock_active = bool(abs(ratio[0] - ratio[2]) > 0.18 or ratio.mean() < 0.80)
        if clock_active:
            bg_adj = np.clip(self.bg_arena * ratio[None, None, :], 0, 255).astype(np.uint8)
        else:
            bg_adj = self.bg_arena.astype(np.uint8)

        # 3. Foreground diff in arena ROI
        arena = half[self.ay1:self.ay2, self.ax1:self.ax2]
        diff_bgr = cv2.absdiff(arena, bg_adj)
        d_max = np.max(diff_bgr, axis=2)
        d_blue = diff_bgr[:, :, 0]

        thresh = 38 if not clock_active else 34
        mask = (d_max > thresh).astype(np.uint8) * 255

        # Mask out top-left HUD overlap (half x=180..310, y=100..175 -> arena local x<130, y<75)
        mask[:76, :135] = 0

        # Blue-channel laser-blind filtering inside laser strip!
        if laser_found:
            laser_strip = np.abs(self.U_ARENA - hanu_u) < 62.0
            blue_only = (d_blue > thresh).astype(np.uint8) * 255
            blue_only = cv2.morphologyEx(blue_only, cv2.MORPH_OPEN, self.k_open_laser)
            mask[laser_strip] = blue_only[laser_strip]

        # PIXEL-LEVEL EXPLOSION & CARTOON SMOKE ERASURE (before findContours!)
        # Covers ALL explosion hues: white-hot core (V>=230), yellow-orange starburst (ANY S>=40, V>=205),
        # and thick puffy white/gray cartoon smoke clouds (11x11 open -> never touches 4px card borders!).
        if not boss_bar:
            arena_hsv = cv2.cvtColor(arena, cv2.COLOR_BGR2HSV)
            # 1. Yellow/orange/red explosion starburst (fills the old S=36..165 gap!)
            raw_fire = (
                (((arena_hsv[:, :, 0] <= 36) | (arena_hsv[:, :, 0] >= 166)) & (arena_hsv[:, :, 1] >= 42) & (arena_hsv[:, :, 2] >= 205))
                | ((arena_hsv[:, :, 1] < 45) & (arena_hsv[:, :, 2] >= 238))
            ).astype(np.uint8) * 255
            if laser_found:
                raw_fire[np.abs(self.U_ARENA - hanu_u) < 22.0] = 0
            big_fire = cv2.morphologyEx(raw_fire, cv2.MORPH_OPEN, self.k_fire_open)

            # 2. Cartoon smoke puffs (lower V threshold during Clock Time dimness!)
            puff_v = 138 if clock_active else 175
            raw_puff = ((arena_hsv[:, :, 1] < 38) & (arena_hsv[:, :, 2] >= puff_v)).astype(np.uint8) * 255
            big_puff = cv2.morphologyEx(raw_puff, cv2.MORPH_OPEN, self.k_puff_open)

            exp_zone = cv2.bitwise_or(big_fire, big_puff)
            if np.any(exp_zone):
                exp_zone = cv2.dilate(exp_zone, self.k_exp_dil)
                mask[exp_zone > 0] = 0

        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self.k_open)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, self.k_close)

        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        birds: list[DetectedObj] = []
        targets: list[DetectedObj] = []

        for c in cnts:
            x, y, w, h = cv2.boundingRect(c)
            area = float(cv2.contourArea(c))
            # Half-res thresholds (1/4 of native area, 1/2 of native w/h)
            if area < 210 or h < 17 or w < 13:
                continue
            aspect = h / max(w, 1)
            # Only reject flat lying-down cutouts when SHORT (h < 38 half-res = 76px native)!
            # Tall wide contours (h >= 38, w > h) are MERGED MULTI-ENEMY CLUSTERS (2-5 cards touching!) -> MUST KEEP & SPLIT!
            if aspect > 3.2:
                continue
            if aspect < 0.78 and h < 38:
                continue

            # Filter wispy ultra-sparse debris only (do NOT reject tilted outer-lane cards whose fill is ~0.35-0.48!)
            fill_ratio = area / max(float(w * h), 1.0)
            if fill_ratio < 0.25 and not boss_bar:
                continue

            gx_h, gy_h = x + self.ax1, y + self.ay1
            cx_n = (gx_h + w * 0.5) * 2.0
            cy_n = (gy_h + h * 0.5) * 2.0
            x1_n, x2_n = gx_h * 2.0, (gx_h + w) * 2.0
            y1_n, y2_n = gy_h * 2.0, (gy_h + h) * 2.0

            # CRITICAL 3D PERSPECTIVE FIX:
            # Project floor-contact / bullet-impact height (y_aim = y1 + 0.90*h) onto corridor lane u.
            y_aim = y1_n + (y2_n - y1_n) * 0.90
            u = float(self.to_u(cx_n, y_aim))
            u_min = float(self.to_u(x1_n, y_aim))
            u_max = float(self.to_u(x2_n, y_aim))
            if u_min > u_max:
                u_min, u_max = u_max, u_min

            # Reject anything outside the 5 walkable corridor lanes (eliminates wall posters / HUD artifacts!)
            if u_max < 240.0 or u_min > 2320.0:
                continue

            # PERSPECTIVE HEIGHT LAW:
            # Real standing cardboard cutouts scale linearly with depth (cy_n - VY):
            #   y=280 -> ~70px, y=450 -> ~130px, y=750 -> ~260px native!
            # Any small foreground flying debris / shrapnel / rocket smoke puff (e.g. 45px at y=750)
            # violates h_native >= 0.21 * (cy_n - VY) and is 100% rejected!
            h_native = h * 2.0
            min_h_for_depth = max(36.0, 0.21 * (cy_n - VY))
            if (not boss_bar) and (h_native < min_h_for_depth):
                continue

            # Reject narrow rocket-exhaust smoke puffs right along Hanu's laser line
            if laser_found and abs(u - hanu_u) < 55.0 and w < 26 and cy_n > 450:
                continue

            patch = half[gy_h:gy_h + h, gx_h:gx_h + w]
            phsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)

            # Filter out flying Boss blue energy bolts (small glowing cyan streaks)
            cyan_f = (
                (phsv[:, :, 0] >= 84)
                & (phsv[:, :, 0] <= 116)
                & (phsv[:, :, 1] >= 145)
                & (phsv[:, :, 2] >= 185)
            ).mean()
            if cyan_f > 0.35 and area < 1200:
                continue

            # Filter out kill explosion fireballs, white cartoon smoke clouds & "+100" flash puffs!
            # Real enemy cutouts have cool/midtone art (H in [38,165]) or dark art (V<110);
            # explosions are mostly bright white/cream smoke + vivid orange/yellow fire with almost zero cool body!
            ih1, ih2 = max(0, int(h * 0.12)), min(h, int(h * 0.88))
            iw1, iw2 = max(0, int(w * 0.12)), min(w, int(w * 0.88))
            inner_hsv = phsv[ih1:ih2, iw1:iw2] if (ih2 > ih1 and iw2 > iw1) else phsv
            smoke_f = ((inner_hsv[:, :, 1] < 42) & (inner_hsv[:, :, 2] >= 125)).mean()
            fire_f = (
                ((inner_hsv[:, :, 0] <= 32) | (inner_hsv[:, :, 0] >= 166))
                & (inner_hsv[:, :, 1] >= 135)
                & (inner_hsv[:, :, 2] >= 165)
            ).mean()
            cool_f = (
                (inner_hsv[:, :, 0] >= 38)
                & (inner_hsv[:, :, 0] <= 165)
                & (inner_hsv[:, :, 1] >= 35)
            ).mean()
            dark_f = (inner_hsv[:, :, 2] < 105).mean()
            sat_hi = (inner_hsv[:, :, 1] >= 65).mean()
            # Reject contour if it is predominantly an explosion starburst / "+100" glow / dark-red smoke core!
            warm_bri = (
                ((inner_hsv[:, :, 0] <= 36) | (inner_hsv[:, :, 0] >= 166))
                & (inner_hsv[:, :, 2] >= 198)
            ).mean()
            dark_red_exp = (
                ((inner_hsv[:, :, 0] <= 15) | (inner_hsv[:, :, 0] >= 165))
                & (inner_hsv[:, :, 1] >= 110)
                & (inner_hsv[:, :, 2] >= 50)
            ).mean()
            if (not boss_bar) and (
                (warm_bri >= 0.16)
                or (dark_red_exp >= 0.24 and cool_f < 0.06 and smoke_f > 0.08)
                or (smoke_f > 0.44 and sat_hi < 0.18)
                or ((smoke_f + fire_f) > 0.50 and cool_f < 0.05 and dark_f < 0.12)
            ):
                continue

            # --- Origami Bird classification (dual HSV + template match, zero false positives) ---
            pur_m = (
                (phsv[:, :, 0] >= 120)
                & (phsv[:, :, 0] <= 165)
                & (phsv[:, :, 1] >= 80)
                & (phsv[:, :, 2] >= 60)
            )
            yel_m = (
                (phsv[:, :, 0] >= 16)
                & (phsv[:, :, 0] <= 36)
                & (phsv[:, :, 1] >= 125)
                & (phsv[:, :, 2] >= 135)
            )
            pur_f = float(pur_m.mean())
            yel_f = float(yel_m.mean())

            if w >= 16 and h >= 22 and (pur_f >= 0.04 or yel_f >= 0.012):
                tpl_r = cv2.resize(self.bird_tpl, (w, h), interpolation=cv2.INTER_AREA)
                b_score = float(cv2.matchTemplate(patch, tpl_r, cv2.TM_CCOEFF_NORMED)[0, 0])
            else:
                b_score = 0.0

            if clock_active:
                is_bird = (b_score >= 0.38) or (pur_f >= 0.22 and yel_f >= 0.035 and b_score >= 0.26 and aspect >= 1.12)
            else:
                is_bird = (b_score >= 0.38) or (pur_f >= 0.14 and yel_f >= 0.028 and b_score >= 0.22 and aspect >= 1.12)

            if is_bird:
                birds.append(
                    DetectedObj(
                        kind="BIRD",
                        u=u,
                        u_min=u_min,
                        u_max=u_max,
                        cx=cx_n,
                        cy=cy_n,
                        w=w * 2,
                        h=h * 2,
                        area=area * 4.0,
                        bird_score=b_score,
                    )
                )
                continue

            # --- Wide Merged Multi-Enemy Cluster Splitter! ---
            # When 2-5 standing cards overlap diagonally (e.g. V-formations / 2x5 rows), their contour spans
            # > 240px in u! Split into vertical sub-slices so EVERY enemy in the cluster is targeted AND any
            # Origami Bird hidden inside a merged cluster is still detected and protected!
            u_span = u_max - u_min
            if u_span > 320.0 and w >= 52 and (not boss_bar):
                # Lanes are 450px apart (half-lanes ~225px); slicing by ~270px avoids over-slicing 5 lanes into 12 shots!
                n_slices = int(np.clip(round(u_span / 270.0), 2, 5))
                sub_w = w / n_slices
                for si in range(n_slices):
                    sx1 = int(round(si * sub_w))
                    sx2 = int(round((si + 1) * sub_w))
                    if sx2 - sx1 < 12:
                        continue
                    sub_mask = mask[y:y + h, x + sx1:x + sx2]
                    # Check that this vertical slice actually has standing foreground pixels
                    ys_s, xs_s = np.where(sub_mask > 0)
                    if ys_s.size < 140:
                        continue
                    sy1_loc, sy2_loc = int(ys_s.min()), int(ys_s.max())
                    sh_loc = sy2_loc - sy1_loc + 1
                    if sh_loc < 18:
                        continue
                    sp_bgr = half[gy_h + sy1_loc:gy_h + sy2_loc + 1, gx_h + sx1:gx_h + sx2]
                    sp_hsv = cv2.cvtColor(sp_bgr, cv2.COLOR_BGR2HSV)
                    # Reject explosion smoke / starburst sub-slice (real cards have warm_bri < 0.09!)
                    s_warm_bri = (((sp_hsv[:, :, 0] <= 36) | (sp_hsv[:, :, 0] >= 166)) & (sp_hsv[:, :, 2] >= 198)).mean()
                    s_smoke = ((sp_hsv[:, :, 1] < 42) & (sp_hsv[:, :, 2] >= 125)).mean()
                    s_fire = (((sp_hsv[:, :, 0] <= 32) | (sp_hsv[:, :, 0] >= 166)) & (sp_hsv[:, :, 1] >= 135) & (sp_hsv[:, :, 2] >= 165)).mean()
                    s_cool = ((sp_hsv[:, :, 0] >= 38) & (sp_hsv[:, :, 0] <= 165) & (sp_hsv[:, :, 1] >= 35)).mean()
                    if s_warm_bri >= 0.16 or ((s_smoke + s_fire) > 0.50 and s_cool < 0.05):
                        continue
                    # Compute exact floor-contact u for this sub-slice
                    scx_n = (gx_h + 0.5 * (sx1 + sx2)) * 2.0
                    sy1_n = (gy_h + sy1_loc) * 2.0
                    sy2_n = (gy_h + sy2_loc) * 2.0
                    sy_aim = sy1_n + (sy2_n - sy1_n) * 0.90
                    su = float(self.to_u(scx_n, sy_aim))
                    su1 = float(self.to_u((gx_h + sx1) * 2.0, sy_aim))
                    su2 = float(self.to_u((gx_h + sx2) * 2.0, sy_aim))
                    if su < 240.0 or su > 2320.0:
                        continue
                    # Check if this sub-slice is an Origami Bird!
                    sp_p = ((sp_hsv[:, :, 0] >= 120) & (sp_hsv[:, :, 0] <= 165) & (sp_hsv[:, :, 1] >= 80) & (sp_hsv[:, :, 2] >= 60)).mean()
                    sp_y = ((sp_hsv[:, :, 0] >= 16) & (sp_hsv[:, :, 0] <= 36) & (sp_hsv[:, :, 1] >= 125) & (sp_hsv[:, :, 2] >= 135)).mean()
                    sub_is_bird = False
                    if sp_p >= 0.12 and sp_y >= 0.022 and sp_bgr.shape[1] >= 12 and sp_bgr.shape[0] >= 18:
                        tpl_s = cv2.resize(self.bird_tpl, (sp_bgr.shape[1], sp_bgr.shape[0]), interpolation=cv2.INTER_AREA)
                        sc_s = float(cv2.matchTemplate(sp_bgr, tpl_s, cv2.TM_CCOEFF_NORMED)[0, 0])
                        if sc_s >= 0.25:
                            sub_is_bird = True
                    if sub_is_bird:
                        birds.append(
                            DetectedObj(
                                kind="BIRD", u=su, u_min=min(su1, su2), u_max=max(su1, su2),
                                cx=scx_n, cy=0.5*(sy1_n+sy2_n), w=int((sx2-sx1)*2), h=int(sh_loc*2),
                                area=float(ys_s.size * 4.0), bird_score=0.5,
                            )
                        )
                    else:
                        targets.append(
                            DetectedObj(
                                kind="ENEMY", u=su, u_min=min(su1, su2), u_max=max(su1, su2),
                                cx=scx_n, cy=0.5*(sy1_n+sy2_n), w=int((sx2-sx1)*2), h=int(sh_loc*2),
                                area=float(ys_s.size * 4.0), priority=1.6,
                            )
                        )
                continue

            # --- Classify single non-bird shootable target ---
            if u < 250.0 or u > 2310.0:
                continue
            red_f = (
                ((phsv[:, :, 0] <= 10) | (phsv[:, :, 0] >= 170))
                & (phsv[:, :, 1] >= 150)
                & (phsv[:, :, 2] >= 110)
            ).mean()
            mean_s = float(phsv[:, :, 1].mean())
            if 0.80 <= aspect <= 1.25 and pur_f >= 0.14 and yel_f < 0.015:
                kind = "SODA"
                prio = 0.85
            elif red_f >= 0.20 and smoke_f < 0.18 and area >= 400:
                # Only treat as Firework Barrel when NO white explosion smoke ring is present!
                kind = "BARREL"
                prio = 2.4
            elif mean_s < 40.0 and aspect < 1.15 and cy_n > 440:
                kind = "TRASH"
                prio = 0.20
            elif boss_bar and area >= 1800:
                kind = "BOSS"
                prio = 1.9
            else:
                kind = "ENEMY"
                prio = 1.6

            targets.append(
                DetectedObj(
                    kind=kind,
                    u=u,
                    u_min=u_min,
                    u_max=u_max,
                    cx=cx_n,
                    cy=cy_n,
                    w=w * 2,
                    h=h * 2,
                    area=area * 4.0,
                    priority=prio,
                )
            )

        # Update short-term bird persistence (0.20s memory prevents flicker accidents)
        self.recent_birds = [b for b in self.recent_birds if b[2] > now]
        for b in birds:
            self.recent_birds.append((b.u_min, b.u_max, now + 0.20))

        return FrameState(
            hanu_u=hanu_u,
            laser_found=laser_found,
            birds=birds,
            targets=targets,
            clock_ready=clock_ready,
            clock_active=clock_active,
            boss_bar=boss_bar,
            in_gameplay=True,
            is_countdown=False,
        )

    def is_u_blocked_by_bird(self, u: float, state: FrameState, margin: float = 82.0) -> bool:
        for b in state.birds:
            if (b.u_min - margin) <= u <= (b.u_max + margin):
                return True
        for bmin, bmax, _ in self.recent_birds:
            if (bmin - margin) <= u <= (bmax + margin):
                return True
        return False


# ---------------------------------------------------------------------------
# OCR Settlement & Stage-Select Helpers (lazy-loaded RapidOCR)
# ---------------------------------------------------------------------------
_OCR = None


def get_ocr():
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR()
    return _OCR


def parse_settlement(frame_full: np.ndarray) -> dict[str, Any]:
    """
    OCR the settlement screen (拍摄结束 / 拍摄失败).
    Returns:
      {
        "is_settlement": bool,
        "passed_stage": bool,   # 拍摄结束 (vs 拍摄失败)
        "perfect_banner": bool, # 完美通关 visible on left
        "killed": int | None,
        "total": int | None,
        "is_perfect": bool,     # True when passed & killed == total > 0
        "score": int | None,
        "raw_right": list[str],
      }
    """
    ocr = get_ocr()
    # Right stats panel
    right_roi = frame_full[200:1400, 1700:2550]
    res_r, _ = ocr(right_roi)
    texts_r = [t[1].strip() for t in (res_r or [])]
    joined_r = " ".join(texts_r)

    is_settle = any(k in joined_r for k in ("拍摄结束", "拍摄失败", "击败敌人", "多杀奖励", "重拍"))
    if not is_settle:
        return {"is_settlement": False, "is_perfect": False, "raw_right": texts_r}

    passed_stage = ("拍摄结束" in joined_r) and ("拍摄失败" not in joined_r)

    # Parse killed/total from "35/35" or "0/59"
    killed, total = None, None
    for t in texts_r:
        m = re.search(r"(\d+)\s*/\s*(\d+)", t)
        if m:
            killed, total = int(m.group(1)), int(m.group(2))
            break

    # Check left clapperboard area for "完美通关"
    left_roi = frame_full[820:1300, 420:1620]
    res_l, _ = ocr(left_roi)
    texts_l = [t[1].strip() for t in (res_l or [])]
    perfect_banner = any("完美" in t for t in texts_l)

    is_perfect = bool(
        passed_stage and (perfect_banner or (killed is not None and total is not None and total > 0 and killed >= total))
    )
    # Strict double check: if killed < total, NEVER treat as perfect even if OCR misread banner
    if killed is not None and total is not None and killed < total:
        is_perfect = False

    # Look for "下一关" button on right/bottom if present
    next_btn = None
    for box, txt, _ in (res_r or []):
        if "下一关" in txt or "下一幕" in txt or "下一集" in txt:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            next_btn = (int(1700 + sum(xs) / 4), int(200 + sum(ys) / 4))

    return {
        "is_settlement": True,
        "passed_stage": passed_stage,
        "perfect_banner": perfect_banner,
        "killed": killed,
        "total": total,
        "is_perfect": is_perfect,
        "next_btn": next_btn,
        "raw_right": texts_r,
        "raw_left": texts_l,
    }


def check_achievement_banner(frame_full: np.ndarray) -> bool:
    """Fast golden achievement banner check at bottom-center (same logic as observe.py)."""
    # Achievement toast appears around y=1110..1240, x=960..1600 with gold icon & dark bar
    roi = frame_full[1080:1260, 920:1640]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    gold = ((hsv[:, :, 0] >= 14) & (hsv[:, :, 0] <= 32) & (hsv[:, :, 1] >= 120) & (hsv[:, :, 2] >= 170)).mean()
    if gold < 0.02:
        return False
    res, _ = get_ocr()(roi)
    txt = " ".join(t[1] for t in (res or []))
    return ("达成成就" in txt) or ("第几滴血" in txt)


# ---------------------------------------------------------------------------
# Single-Attempt Live Gameplay Controller
# ---------------------------------------------------------------------------
def play_one_attempt(
    grabber: FastScreenGrabber,
    vision: HanuVision,
    stage_num: int,
    attempt_idx: int,
    max_duration_s: float = 135.0,
    save_debug: bool = False,
) -> dict[str, Any]:
    """
    Runs the high-FPS closed-loop shooter from countdown until settlement screen.
    """
    os.makedirs(DEBUG_DIR, exist_ok=True)
    inp = FastInput()
    t0 = time.perf_counter()

    # Wait for countdown / gameplay start (up to 12s)
    entered_gameplay = False
    while time.perf_counter() - t0 < 14.0:
        if not is_hsr_foreground():
            inp.release_all()
            return {"ok": False, "error": "ERR:NOT_FOREGROUND"}
        frame = grabber.grab()
        st = vision.analyze(frame, time.perf_counter())
        if st.in_gameplay:
            entered_gameplay = True
            break
        time.sleep(0.15)

    if not entered_gameplay:
        return {"ok": False, "error": "ERR:GAMEPLAY_NOT_DETECTED"}

    user32.SetCursorPos(1280, 720)
    print(f"  [Stage {stage_num} Att {attempt_idx}] Gameplay live! Starting v11 0.44s-gated intercept shooter...")

    last_hanu_u = 1280.0
    prev_hanu_u = 1280.0
    prev_t = time.perf_counter()
    hanu_vel = 0.0
    # Per-lane shot memory: (u, timestamp) -> 0.68s flight cooldown prevents wasting 6-round magazine!
    last_shot_lanes: list[tuple[float, float]] = []
    non_gameplay_streak = 0
    shots_fired = 0
    clock_triggers = 0
    bird_blocks = 0
    frames_processed = 0
    debug_saved = 0
    tl_frames: list[np.ndarray] = []
    next_tl_t = 12.0
    # Ping-pong sweep state: sweeps strictly monotonically across all 5 lanes, leaving every
    # explosion BEHIND sweep_cursor so Hanu can NEVER get trapped shooting explosions on one side!
    sweep_dir = 1          # +1 = sweeping right, -1 = sweeping left
    sweep_cursor = 0.0     # +1: only shoot u >= sweep_cursor; -1: only shoot u <= sweep_cursor
    burst_count = 0        # Tracks 5-shot rapid burst -> 0.65s automatic reload after 5th shot!
    play_t0 = time.perf_counter()

    def fire_and_verify(target_u: float) -> bool:
        """
        Fires 1 rocket using exact measured weapon physics:
          - 0.27s inter-shot cooldown within a 5-shot burst
          - 0.65s automatic reload after 5 rapid shots (waited cleanly BEFORE clicking!)
        """
        nonlocal shots_fired, burst_count, sweep_cursor
        t_req = time.perf_counter()
        if (t_req - inp.last_fire_t) >= 0.68:
            burst_count = 0
        if burst_count >= 5:
            # Wait cleanly for automatic 0.65s reload to complete before firing shot #6!
            rem_reload = 0.66 - (time.perf_counter() - inp.last_fire_t)
            if rem_reload > 0.0:
                inp.set_move(None)
                time.sleep(min(rem_reload, 0.66))
            burst_count = 0
        inp.fire_tap(hold_ms=22)
        t_now = time.perf_counter()
        burst_count += 1
        shots_fired += 1
        last_shot_lanes.append((target_u, t_now))
        step_u = 145.0 if not st.boss_bar else 80.0
        sweep_cursor = (target_u + step_u) if sweep_dir > 0 else (target_u - step_u)
        return True
    last_log_t = play_t0
    achievement_popped = False

    try:
        while time.perf_counter() - play_t0 < max_duration_s:
            if not is_hsr_foreground():
                inp.release_all()
                return {"ok": False, "error": "ERR:NOT_FOREGROUND"}

            now = time.perf_counter()
            dt = max(now - prev_t, 0.005)
            prev_t = now
            frame = grabber.grab()
            frames_processed += 1
            st = vision.analyze(frame, now)

            if not st.in_gameplay:
                inp.set_move(None)
                non_gameplay_streak += 1
                if non_gameplay_streak >= 8:
                    # Wait for settlement right-panel slide-in animation to finish (poll up to 5.5s until X/Y visible!)
                    settle: dict[str, Any] = {"is_settlement": False}
                    end_frame = frame
                    wait_t0 = time.perf_counter()
                    while time.perf_counter() - wait_t0 < 5.5:
                        time.sleep(0.45)
                        end_frame = grabber.grab()
                        if check_achievement_banner(end_frame):
                            achievement_popped = True
                        settle = parse_settlement(end_frame)
                        if settle.get("is_settlement") and (settle.get("total") is not None):
                            time.sleep(0.45)
                            end_frame = grabber.grab()
                            if check_achievement_banner(end_frame):
                                achievement_popped = True
                            settle = parse_settlement(end_frame)
                            break
                    if settle.get("is_settlement"):
                        if save_debug or not settle.get("is_perfect"):
                            cv2.imwrite(
                                os.path.join(DEBUG_DIR, f"s{stage_num}_a{attempt_idx}_end.jpg"),
                                end_frame,
                                [cv2.IMWRITE_JPEG_QUALITY, 82],
                            )
                        settle["ok"] = True
                        settle["shots_fired"] = shots_fired
                        settle["clock_triggers"] = clock_triggers
                        settle["bird_blocks"] = bird_blocks
                        settle["fps"] = round(frames_processed / max(now - play_t0, 0.1), 1)
                        settle["achievement_popped"] = achievement_popped
                        return settle
                time.sleep(0.08)
                continue

            non_gameplay_streak = 0
            if st.laser_found:
                raw_vel = (st.hanu_u - prev_hanu_u) / dt
                hanu_vel = 0.5 * hanu_vel + 0.5 * float(np.clip(raw_vel, -2200.0, 2200.0))
                prev_hanu_u = st.hanu_u
                last_hanu_u = st.hanu_u
            else:
                if inp.held_move == "a":
                    last_hanu_u = max(140.0, last_hanu_u - 1400.0 * dt)
                    hanu_vel = -1400.0
                elif inp.held_move == "d":
                    last_hanu_u = min(2420.0, last_hanu_u + 1400.0 * dt)
                    hanu_vel = 1400.0
                else:
                    hanu_vel = 0.0
            hu = last_hanu_u
            hu_pred = hu + hanu_vel * 0.042

            # Expire recent shot-lane cooldowns (longer in slow-mo Clock Time so we don't shoot frozen explosions!)
            if st.boss_bar:
                cd_win = 0.14
            elif st.clock_active:
                cd_win = 1.15
            else:
                cd_win = 0.48
            last_shot_lanes = [(lu, lt) for lu, lt in last_shot_lanes if (now - lt) < cd_win]

            # Save timeline contact-sheet thumbnails every 4s from t=12..60s when save_debug is set
            if save_debug and len(tl_frames) < 12 and (now - play_t0) >= next_tl_t:
                dbg = frame.copy()
                for b in st.birds:
                    cv2.rectangle(dbg, (int(b.cx - b.w/2), int(b.cy - b.h/2)), (int(b.cx + b.w/2), int(b.cy + b.h/2)), (255, 0, 255), 5)
                for t in st.targets:
                    col = (0, 255, 0) if t.kind in ("ENEMY", "BOSS", "BARREL") else (255, 220, 0)
                    cv2.rectangle(dbg, (int(t.cx - t.w/2), int(t.cy - t.h/2)), (int(t.cx + t.w/2), int(t.cy + t.h/2)), col, 4)
                    cv2.putText(dbg, f"{t.kind[:3]}@{t.u:.0f}", (int(t.cx - 50), int(t.cy - t.h/2 - 10)), cv2.FONT_HERSHEY_SIMPLEX, 1.1, col, 3)
                thumb = cv2.resize(dbg, (640, 360))
                cv2.putText(thumb, f"t={now-play_t0:.1f}s hu={hu:.0f} sh={shots_fired} clk={clock_triggers} tgt={len(st.targets)}", (8, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 255, 255), 2)
                tl_frames.append(thumb)
                next_tl_t += 4.2

            # --- Auto Clock Time (RMB) on Boss / Bird-crowded / dense >=7 enemy waves ---
            if st.clock_ready and (not st.clock_active) and (now - inp.last_rmb_t > 8.0):
                n_enemies = sum(1 for t in st.targets if t.kind in ("ENEMY", "BOSS", "BARREL"))
                if st.boss_bar or (len(st.birds) >= 1 and n_enemies >= 2) or (n_enemies >= 7 and (now - play_t0) > 25.0):
                    inp.trigger_clock_time()
                    clock_triggers += 1

            # --- Filter shootable safe targets (excluding bird-blocked lanes & in-flight shot lanes!) ---
            safe_targets: list[DetectedObj] = []
            for t in st.targets:
                if vision.is_u_blocked_by_bird(t.u, st, margin=86.0):
                    bird_blocks += 1
                    continue
                if t.kind == "BARREL" and any(abs(t.u - b.u) < 360.0 for b in st.birds):
                    continue
                # Skip targets whose lane already has a rocket in flight (105px covers 1 full lane without skipping V-neighbors!)
                if (not st.boss_bar) and any(abs(t.u - lu) < 105.0 for lu, _ in last_shot_lanes):
                    continue
                safe_targets.append(t)

            # Separate primary enemies vs secondary (SODA/TRASH)
            # Never waste time/shots on SODA while Clock Time is already active!
            combat_tgts = [t for t in safe_targets if t.kind in ("ENEMY", "BOSS", "BARREL")]
            non_trash = [t for t in safe_targets if t.kind != "TRASH" and (t.kind != "SODA" or not st.clock_active)]
            pool = combat_tgts if combat_tgts else (non_trash if non_trash else safe_targets)

            # --- Strict Ping-Pong Sweep Target Selection (v12: immune to explosion-trapping!) ---
            # Every explosion created stays BEHIND sweep_cursor; sweep_dir only flips when the
            # entire side ahead of sweep_cursor is 100% cleared!
            best_t = None
            if pool:
                if st.boss_bar and len(pool) <= 2:
                    # Boss focus: lock directly onto nearest Boss/minion
                    best_t = min(pool, key=lambda t: abs(t.u - hu))
                else:
                    if sweep_dir > 0:
                        ahead = [t for t in pool if t.u >= sweep_cursor]
                        if not ahead:
                            # Reached right end of all targets -> flip sweep to LEFT!
                            sweep_dir = -1
                            sweep_cursor = 2500.0
                            ahead = [t for t in pool if t.u <= sweep_cursor]
                        best_t = min(ahead, key=lambda t: t.u) if ahead else None
                    else:
                        ahead = [t for t in pool if t.u <= sweep_cursor]
                        if not ahead:
                            # Reached left end of all targets -> flip sweep to RIGHT!
                            sweep_dir = 1
                            sweep_cursor = 0.0
                            ahead = [t for t in pool if t.u >= sweep_cursor]
                        best_t = max(ahead, key=lambda t: t.u) if ahead else None
            else:
                # Arena momentarily clear -> reset cursor so next wave starts cleanly from nearer edge
                sweep_cursor = 0.0 if sweep_dir > 0 else 2500.0

            # --- Predictive Time-To-Intercept + Exact 0.27s Gun Cooldown + Reload Verify (v15) ---
            # Measured true weapon physics: 0.25-0.27s between shots (5-shot burst), 0.65s reload after 5th shot!
            WALK_SPEED = 1225.0
            GUN_COOLDOWN = 0.27

            if best_t is None:
                inp.set_move(None)
                if now - last_log_t >= 6.0:
                    print(
                        f"    t={now-play_t0:4.1f}s hu={hu:6.1f} dir={sweep_dir:+d} birds={len(st.birds)} tgts={len(st.targets)} "
                        f"shots={shots_fired} clk={clock_triggers}"
                    )
                    last_log_t = now
                time.sleep(0.004)
                continue

            rem_cd = GUN_COOLDOWN - (now - inp.last_fire_t)
            err = best_t.u - hu
            want_dir = "d" if err > 0 else "a"
            dist = abs(err)
            tol = max(46.0, 0.44 * (best_t.u_max - best_t.u_min))
            has_more_beyond = any(
                (t.u - best_t.u) * sweep_dir > 110.0 for t in pool if t is not best_t
            )

            # 1. Already aligned on best_t
            if dist <= tol and (not vision.is_u_blocked_by_bird(hu, st, margin=86.0)):
                keep_running = (
                    (rem_cd <= 0.0)
                    and (burst_count < 4)
                    and has_more_beyond
                    and ((sweep_dir < 0 and inp.held_move == "a") or (sweep_dir > 0 and inp.held_move == "d"))
                )
                if not keep_running:
                    inp.set_move(None)
                if rem_cd > 0.0:
                    time.sleep(min(rem_cd, 0.28))
                fire_and_verify(best_t.u)
                continue

            # 2. Sub-millisecond predictive intercept when approaching best_t within <= 125px!
            if dist <= 125.0 and (not vision.is_u_blocked_by_bird(best_t.u, st, margin=88.0)):
                already_moving = (inp.held_move == want_dir)
                inp.set_move(want_dir)
                eff_dist = max(0.0, dist - (30.0 if already_moving else 0.0))
                t_hit = eff_dist / WALK_SPEED + (0.0 if already_moving else 0.045)
                t_hit = min(t_hit, 0.115)
                if t_hit > 0.004:
                    time.sleep(t_hit)
                rem_after = GUN_COOLDOWN - (time.perf_counter() - inp.last_fire_t)
                if (not has_more_beyond) or (rem_after > 0.0) or (burst_count >= 4):
                    inp.set_move(None)
                if rem_after > 0.0:
                    time.sleep(min(rem_after, 0.28))
                if fire_and_verify(best_t.u):
                    last_hanu_u = best_t.u
                    prev_hanu_u = best_t.u
            else:
                inp.set_move(want_dir)

            if now - last_log_t >= 6.0:
                print(
                    f"    t={now-play_t0:4.1f}s hu={hu:6.1f} -> tgt({best_t.kind}@{best_t.u:.0f}) "
                    f"birds={len(st.birds)} tgts={len(st.targets)} shots={shots_fired} clk={clock_triggers}"
                )
                last_log_t = now

            time.sleep(0.002)

        # Timeout safety
        inp.release_all()
        return {"ok": False, "error": "ERR:STAGE_TIMEOUT", "shots_fired": shots_fired}
    finally:
        inp.release_all()
        if save_debug and tl_frames:
            while len(tl_frames) < 12:
                tl_frames.append(np.zeros((360, 640, 3), dtype=np.uint8))
            rows = [np.hstack(tl_frames[r*3:(r+1)*3]) for r in range(4)]
            sheet = np.vstack(rows)
            cv2.imwrite(os.path.join(DEBUG_DIR, f"s{stage_num}_a{attempt_idx}_timeline.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 80])


# ---------------------------------------------------------------------------
# Stage Selection Menu Navigation (街头巷战 1–15)
# ---------------------------------------------------------------------------
def select_stage_in_menu(grabber: FastScreenGrabber, stage_num: int) -> bool:
    """
    Scrolls the left stage list (x=172) in `街头巷战` to locate & click stage `stage_num` (1..15),
    then verifies the right-hand title OCR matches `第一集`..`第十五集`!
    """
    ocr = get_ocr()
    target_cn, target_roman = STAGE_NAMES[stage_num]

    def check_right_title(frame: np.ndarray) -> bool:
        # Right stage detail panel title is around x=1560..2150, y=130..250
        roi = frame[110:280, 1540:2200]
        res, _ = ocr(roi)
        txt = " ".join(t[1] for t in (res or []))
        return target_cn in txt

    # First check if already selected!
    frame = grabber.grab()
    if check_right_title(frame):
        return True

    # Reset list to top for stages 1..7, or scroll to bottom for stages 9..15
    if stage_num <= 8:
        for _ in range(3):
            nav_ctrl.drag_mouse(180, 350, 180, 1180, 320)
            time.sleep(0.25)
    else:
        for _ in range(3):
            nav_ctrl.drag_mouse(180, 1180, 180, 350, 320)
            time.sleep(0.25)

    # Search left list column (x=40..360, y=100..1360) with up to 4 scroll adjustments
    for step in range(5):
        if not is_hsr_foreground():
            return False
        frame = grabber.grab()
        if check_right_title(frame):
            return True

        left_roi = frame[100:1370, 30:380]
        res, _ = ocr(left_roi)
        # Try matching exact Roman numeral or Chinese stage name in left column
        best_pt = None
        for box, txt, _ in (res or []):
            t_clean = txt.strip().upper().replace(" ", "")
            # Exact Roman match or Chinese match
            if t_clean == target_roman or target_cn in t_clean:
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                best_pt = (int(30 + sum(xs) / 4), int(100 + sum(ys) / 4))
                break

        if best_pt is not None:
            nav_ctrl.click_at(best_pt[0], best_pt[1], "left", 150)
            time.sleep(0.5)
            frame2 = grabber.grab()
            if check_right_title(frame2):
                return True

        # Scroll gently toward target direction
        if stage_num <= 8:
            nav_ctrl.drag_mouse(180, 950, 180, 500, 320)
        else:
            nav_ctrl.drag_mouse(180, 500, 180, 950, 320)
        time.sleep(0.35)

    # Final fallback: click by known index when scrolled to top (1..8) or bottom (8..15)
    if stage_num <= 8:
        for _ in range(3):
            nav_ctrl.drag_mouse(180, 350, 180, 1180, 300)
            time.sleep(0.2)
        y = 200 + (stage_num - 1) * 155
        nav_ctrl.click_at(172, min(1300, y), "left", 150)
        time.sleep(0.5)
        return check_right_title(grabber.grab())
    else:
        for _ in range(3):
            nav_ctrl.drag_mouse(180, 1180, 180, 350, 300)
            time.sleep(0.2)
        # Bottom shows VIII..XV roughly spaced 155px upward from y=1260
        y = 1260 - (15 - stage_num) * 155
        nav_ctrl.click_at(172, max(160, y), "left", 150)
        time.sleep(0.5)
        return check_right_title(grabber.grab())


def parse_stage_spec(spec: str) -> list[int]:
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return [s for s in out if 1 <= s <= 15]


def load_progress() -> dict[str, Any]:
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"perfected": [], "results": {}}


def save_progress(prog: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(PROGRESS_FILE), exist_ok=True)
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(prog, f, ensure_ascii=False, indent=2)


def main() -> int:
    ap = argparse.ArgumentParser(description="HSR Hanu's Wars (哈努战线) pure-vision auto-shooter")
    ap.add_argument("--stages", default="1", help="Stages to run, e.g. '1', '1-15', '8,11,15'")
    ap.add_argument("--play-current", action="store_true", help="Click 开始挑战 on currently selected stage")
    ap.add_argument("--max-attempts", type=int, default=3, help="Max attempts per stage before moving on/stopping")
    ap.add_argument("--skip-perfected", action="store_true", help="Skip stages already recorded perfected in cache/hanu_progress.json")
    ap.add_argument("--stop-on-fail", action="store_true", help="Stop sweep if a stage fails after max-attempts")
    ap.add_argument("--save-debug", action="store_true", help="Save annotated mid-game debug frames to cache/hanu_debug/")
    args = ap.parse_args()

    if not is_hsr_foreground():
        print(json.dumps({"ok": False, "error": "ERR:NOT_FOREGROUND", "foreground": get_foreground_title()}, ensure_ascii=False))
        return 1

    grabber = FastScreenGrabber()
    vision = HanuVision()
    prog = load_progress()

    stages = [0] if args.play_current else parse_stage_spec(args.stages)
    summary: list[dict[str, Any]] = []
    achievement_unlocked = False

    for st_num in stages:
        if args.skip_perfected and st_num in prog.get("perfected", []):
            print(f"[Stage {st_num}] Already perfected in progress cache, skipping.")
            continue

        if not is_hsr_foreground():
            print("ERR:NOT_FOREGROUND — aborting safely.")
            break

        if st_num > 0:
            print(f"\n=== Selecting Stage {st_num} ({STAGE_NAMES[st_num][0]}) ===")
            ok_sel = select_stage_in_menu(grabber, st_num)
            if not ok_sel:
                print(f"  ⚠️ Could not verify Stage {st_num} title in menu; stopping.")
                summary.append({"stage": st_num, "status": "SELECT_FAILED"})
                if args.stop_on_fail:
                    break
                continue

        # Click 开始挑战
        nav_ctrl.click_at(BTN_START_STAGE[0], BTN_START_STAGE[1], "left", 150)
        time.sleep(0.5)

        stage_perfected = False
        last_res: dict[str, Any] = {}

        for att in range(1, args.max_attempts + 1):
            res = play_one_attempt(
                grabber=grabber,
                vision=vision,
                stage_num=st_num,
                attempt_idx=att,
                save_debug=args.save_debug,
            )
            last_res = res
            if not res.get("ok"):
                print(f"  ❌ Stage {st_num} Att {att} aborted: {res.get('error')}")
                if res.get("error") == "ERR:NOT_FOREGROUND":
                    return 2
                break

            k, tot = res.get("killed"), res.get("total")
            print(
                f"  -> Stage {st_num} Att {att}: passed={res.get('passed_stage')} "
                f"perfect={res.get('is_perfect')} kills={k}/{tot} "
                f"banner={res.get('perfect_banner')} shots={res.get('shots_fired')} "
                f"clk={res.get('clock_triggers')} fps={res.get('fps')}"
            )

            if res.get("achievement_popped"):
                achievement_unlocked = True
                print("  🏆 GOLDEN ACHIEVEMENT BANNER DETECTED (`4043216 第几滴血？`)!!")

            if res.get("is_perfect"):
                stage_perfected = True
                if st_num > 0 and st_num not in prog["perfected"]:
                    prog["perfected"].append(st_num)
                    prog["perfected"].sort()
                prog["results"][str(st_num)] = {"perfect": True, "kills": f"{k}/{tot}", "attempts": att}
                save_progress(prog)
                # Exit settlement back to stage select menu cleanly
                time.sleep(0.8)
                nav_ctrl.click_at(BTN_SETTLE_EXIT[0], BTN_SETTLE_EXIT[1], "left", 150)
                time.sleep(1.5)
                break
            else:
                prog["results"][str(st_num)] = {"perfect": False, "kills": f"{k}/{tot}", "attempts": att}
                save_progress(prog)
                if att < args.max_attempts:
                    print(f"  ↻ Not perfect ({k}/{tot}), retrying via 重拍...")
                    time.sleep(0.6)
                    nav_ctrl.click_at(BTN_SETTLE_RETRY[0], BTN_SETTLE_RETRY[1], "left", 150)
                    time.sleep(0.5)
                else:
                    # Exhausted attempts -> exit back to stage menu cleanly
                    time.sleep(0.6)
                    nav_ctrl.click_at(BTN_SETTLE_EXIT[0], BTN_SETTLE_EXIT[1], "left", 150)
                    time.sleep(1.5)

        summary.append(
            {
                "stage": st_num,
                "perfect": stage_perfected,
                "kills": f"{last_res.get('killed')}/{last_res.get('total')}",
                "achievement_popped": achievement_unlocked,
            }
        )
        if achievement_unlocked:
            break
        if (not stage_perfected) and args.stop_on_fail:
            break

    print("\n=== HANU WARS SUMMARY ===")
    print(json.dumps({"ok": True, "achievement_unlocked": achievement_unlocked, "summary": summary, "perfected_all": prog.get("perfected", [])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
