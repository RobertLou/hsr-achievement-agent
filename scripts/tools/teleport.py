"""
Universal map teleportation tool for Honkai: Star Rail (scripts/tools/teleport.py).

Supports same-map, cross-submap, cross-planet, and multi-floor teleportation with:
  1. Strict foreground window lock & elevated-game admin check (via nav_ctrl.py)
  2. Automatic Star Rail Map (`M`) opening & Star Rail Map ("星轨航图") planet switching
  3. Right-side submap list OCR scrolling & selection
  4. Multi-floor detection & switching (left floor bar OCR)
  5. Solid-white Space Anchor detection (OpenCV luminance/saturation + dark-halo
     contrast + optional template matching) to ignore translucent other-floor anchors,
     challenge icons (e.g. 2D JUMP), and the blue player position arrow
  6. Overlap-popup disambiguation (when an anchor overlaps a challenge/mission icon,
     OCR the popup list near the click and click the exact anchor text!)
  7. Mandatory right-panel OCR title verification before clicking "传送" (0 mis-teleports)
  8. Automatic viewport pan/zoom sweeping when an anchor is off-screen or crowded
  9. Lightweight local hint cache (`cache/teleport_cache.json`) for fast repeat teleports
     while ALWAYS re-verifying the anchor title via OCR before clicking Teleport.

Usage examples:
  # Same submap teleport:
  python scripts/tools/teleport.py --anchor "神的甜品店"

  # Switch submap on current planet and teleport:
  python scripts/tools/teleport.py --map "点星船" --anchor "糖果动力阀"

  # Cross-planet + submap + anchor:
  python scripts/tools/teleport.py --planet "匹诺康尼" --map "黄金的时刻" --anchor "钟表小子广场"

  # Cross-planet + specific floor:
  python scripts/tools/teleport.py --planet "空间站" --map "禁闭舱段" --floor "2层" --anchor "药物制备间"

  # Inspect/debug without clicking Teleport:
  python scripts/tools/teleport.py --anchor "神的甜品店" --dry-run

  # List visible Space Anchors on the currently opened map:
  python scripts/tools/teleport.py --list-anchors
"""
from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import sys
import time
from typing import Any

import cv2
import numpy as np
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TOOLS_DIR)
ROOT_DIR = os.path.dirname(SCRIPTS_DIR)
for _p in (SCRIPTS_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import observe as obs_mod

from ui_coords import (  # noqa: E402
    has_ordinal_conflict as _has_ordinal_conflict,
    norm_text,
    text_match_score,
)

CACHE_PATH = os.path.join(ROOT_DIR, "cache", "teleport_cache.json")
ANCHOR_TPL_PATH = os.path.join(ROOT_DIR, "assets", "templates", "anchor_tpl.png")
DEBUG_IMG_PATH = os.path.join(ROOT_DIR, "cache", "observe", "teleport_debug.jpg")

#: Position change (minimap px) below which a teleport is considered to have
#: resolved in place (repeat quest-goto to the anchor the player
#: already stands on moves the character <5 px and the landing window expires).
IN_PLACE_MOVED_PX = 5.0


def hud_minimap_motion_px(im_a: Image.Image, im_b: Image.Image) -> float | None:
    """Phase-correlate the HUD minimap between two frames (pure, no disk cache).

    Mirrors ``observe.compute_minimap_motion``'s preprocessing (same minimap
    ROI, 160x160 crop, high-pass filter) but compares two explicit frames so a
    teleport can be bracketed.  Returns the moved distance in minimap px, or
    None when the minimap is unreadable in either frame or the correlation is
    too weak (camera rotated / scene changed).  Never raises.
    """
    try:
        _, iou_a = obs_mod.detect_minimap_heading(im_a)
        _, iou_b = obs_mod.detect_minimap_heading(im_b)
        if iou_a < 0.45 or iou_b < 0.45:
            return None
        crops = []
        for im in (im_a, im_b):
            mx1, my1, mx2, my2 = obs_mod._scaled_roi(im, "minimap_box", (28, 42, 348, 362))
            g = np.array(
                im.crop((mx1, my1, mx2, my2)).resize((160, 160), Image.BILINEAR).convert("L"),
                dtype=np.float32,
            )
            crops.append(g - cv2.GaussianBlur(g, (0, 0), 5.0))
        (dx, dy), response = cv2.phaseCorrelate(crops[0], crops[1])
        if response < 0.12:
            return None
        return float(math.hypot(dx, dy))
    except Exception:
        return None

# ---------------------------------------------------------------------------
# Backend adapters (capture + input)
#
# The teleport logic itself (OCR, anchor detection, floor handling) is shared;
# only screen capture and input differ per backend.  Reference coordinates in
# this file are always expressed in the 2560x1440 PC space and scaled to the
# physical screen through `TeleportRunner.px()/py()`.
# ---------------------------------------------------------------------------
#: Reference resolution that all hard-coded ROIs in this file are authored for.
REFERENCE_W = 2560
REFERENCE_H = 1440


class TeleportBackend:
    """Capture + input adapter for the teleport runner.

    Subclasses provide screen capture and input injection; the coordinate space
    is always the 2560x1440 reference space (see `TeleportRunner.px()/py()`).
    """

    name = "base"

    def screen_size(self) -> tuple[int, int]:
        """Physical screen size in pixels (w, h)."""
        raise NotImplementedError

    def grab_pil(self) -> Image.Image:
        """Capture the current screen as a PIL RGB image."""
        raise NotImplementedError

    def click(self, x: int, y: int, post_ms: int = 400) -> None:
        """Left-click at physical screen pixel (x, y)."""
        raise NotImplementedError

    def drag(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 320, post_ms: int = 300) -> None:
        """Drag from (x1, y1) to (x2, y2) in physical screen pixels."""
        raise NotImplementedError

    def key(self, combo: str, hold_ms: int = 80, post_ms: int = 350) -> None:
        """Press a key combo (win32 only; Android maps the few combos it needs)."""
        raise NotImplementedError

    def scroll_at(self, x: int, y: int, delta: int, repeats: int = 1, gap_ms: int = 70, post_ms: int = 280) -> None:
        """Scroll the wheel at physical screen pixel (x, y)."""
        raise NotImplementedError

    def open_map(self) -> None:
        """Open the in-game map."""
        raise NotImplementedError

    def ensure_safe(self) -> None:
        """Hook for backend-specific safety checks (foreground lock on Windows)."""
        return None

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


class Win32TeleportBackend(TeleportBackend):
    """Windows backend: GDI BitBlt capture + Win32 mouse/keyboard via nav_ctrl.

    Behaviour is byte-for-byte the historical one; this class only factors the
    existing calls behind the `TeleportBackend` interface.
    """

    name = "win32"

    def __init__(self):
        # Imported lazily so this module stays importable on non-Windows hosts
        # (the Android backend and the unit tests need that).
        import nav_ctrl
        from win_capture import FastScreenGrabber

        self.nav_ctrl = nav_ctrl
        self.grabber = FastScreenGrabber()
        self.sw, self.sh = self.grabber.w, self.grabber.h

    def screen_size(self) -> tuple[int, int]:
        return self.sw, self.sh

    def grab_pil(self) -> Image.Image:
        from win_capture import is_hsr_foreground
        from win_capture import get_foreground_title

        if not is_hsr_foreground():
            raise self.nav_ctrl.NavError(f"ERR:NOT_FOREGROUND:{get_foreground_title()}")
        bgr = self.grabber.grab()
        return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))

    def click(self, x: int, y: int, post_ms: int = 400) -> None:
        self.nav_ctrl.click_at(self.grabber.x + x, self.grabber.y + y, btn="left", hold_ms=65, ref_coords=False)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def drag(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 320, post_ms: int = 300) -> None:
        self.nav_ctrl.drag_mouse(
            self.grabber.x + x1, self.grabber.y + y1, self.grabber.x + x2, self.grabber.y + y2,
            dur_ms=dur_ms, ref_coords=False,
        )
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def key(self, combo: str, hold_ms: int = 80, post_ms: int = 350) -> None:
        self.nav_ctrl.key_hold(combo, hold_ms)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def scroll_at(self, x: int, y: int, delta: int, repeats: int = 1, gap_ms: int = 70, post_ms: int = 280) -> None:
        self.nav_ctrl.move_to(self.grabber.x + x, self.grabber.y + y, ref_coords=False)
        time.sleep(0.05)
        for _ in range(max(1, repeats)):
            # Re-check the foreground lock before every wheel tick (as before).
            self.ensure_safe()
            self.nav_ctrl.scroll_wheel(int(delta))
            time.sleep(gap_ms / 1000.0)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def open_map(self) -> None:
        self.nav_ctrl.key_hold("m", 80)
        time.sleep(0.95)

    def ensure_safe(self) -> None:
        self.nav_ctrl.ensure_can_control()

    def close(self) -> None:
        if getattr(self, "grabber", None):
            self.grabber.close()
            self.grabber = None


class AndroidTeleportBackend(TeleportBackend):
    """Android `android_scrcpy` backend: virtual display capture + UHID/adb input.

    Notes:
      * The virtual display is 1280x720, so the 2560x1440 reference ROIs used by
        this file are scaled by 0.5 through `TeleportRunner.px()/py()`.
      * The in-game map is opened by tapping the minimap centre (92, 101) in
        gamepad mode - verified to open the map 100% of the time.
      * There is no mouse wheel, so list scrolling uses swipes.
    """

    name = "android_scrcpy"

    #: Minimap centre in the 1280x720 virtual display (taps here open the map).
    MINIMAP_CENTER = (92, 101)

    def __init__(self, and_b=None):
        if and_b is None:
            from backends import android_scrcpy as and_b  # type: ignore[no-redef]
        self.and_b = and_b
        self.sw, self.sh = 1280, 720

    def screen_size(self) -> tuple[int, int]:
        return self.sw, self.sh

    def grab_pil(self) -> Image.Image:
        return self.and_b.capture_pil_image()

    def click(self, x: int, y: int, post_ms: int = 400) -> None:
        self.and_b.tap(int(x), int(y))
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def drag(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 320, post_ms: int = 300) -> None:
        self.and_b.swipe(int(x1), int(y1), int(x2), int(y2), int(dur_ms))
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def key(self, combo: str, hold_ms: int = 80, post_ms: int = 350) -> None:
        # Only the combos this file needs are supported on Android:
        #   m   -> open the map (tapping the minimap centre)
        #   esc -> gamepad B (back / close the panel)
        combo = (combo or "").lower()
        if combo == "m":
            self.and_b.tap(*self.MINIMAP_CENTER)
        elif combo in ("esc", "escape"):
            self.and_b.pad_btn("b", hold_ms)
        else:
            raise NotImplementedError(f"android_scrcpy backend does not support key combo {combo!r}")
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def scroll_at(self, x: int, y: int, delta: int, repeats: int = 1, gap_ms: int = 70, post_ms: int = 280) -> None:
        # No mouse wheel on a touch device: emulate a scroll with a vertical swipe.
        dy = -140 if delta > 0 else 140
        for _ in range(max(1, repeats)):
            self.and_b.swipe(int(x), int(y - dy // 2), int(x), int(y + dy // 2), 320)
            time.sleep(gap_ms / 1000.0)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def open_map(self) -> None:
        self.and_b.tap(*self.MINIMAP_CENTER)
        time.sleep(0.95)

    def close(self) -> None:
        try:
            self.and_b.pad_reset()
        except Exception:
            pass


def make_backend(name: str = "win32", and_b=None) -> TeleportBackend:
    """Factory: build the capture/input adapter for the requested backend."""
    key = (name or "win32").strip().lower()
    if key == "win32":
        return Win32TeleportBackend()
    if key == "android_scrcpy":
        return AndroidTeleportBackend(and_b)
    raise ValueError(f"unknown teleport backend: {name!r}")

# Common planet aliases -> canonical substrings seen in Star Rail Map ("星轨航图")
PLANET_ALIASES: dict[str, list[str]] = {
    "空间站": ["空间站", "黑塔"],
    "黑塔": ["空间站", "黑塔"],
    "空间站黑塔": ["空间站", "黑塔"],
    "雅利洛": ["雅利洛", "雅利洛-VI", "贝洛伯格"],
    "贝洛伯格": ["雅利洛", "雅利洛-VI"],
    "仙舟": ["仙舟", "罗浮"],
    "罗浮": ["仙舟", "罗浮"],
    "仙舟罗浮": ["仙舟", "罗浮"],
    "匹诺康尼": ["匹诺康尼"],
    "翁法罗斯": ["翁法罗斯"],
    "二相乐园": ["二相乐园", "二相"],
    "千星城": ["千星城"],
    "星穹列车": ["星穹列车", "观景车厢", "派对车厢"],
    "列车": ["星穹列车"],
}


def planet_keywords(planet: str) -> list[str]:
    nk = norm_text(planet)
    for alias, kws in PLANET_ALIASES.items():
        if nk == norm_text(alias) or nk in norm_text(alias) or norm_text(alias) in nk:
            return list(dict.fromkeys([planet] + kws))
    return [planet]


def load_cache() -> dict[str, Any]:
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_cache(cache: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def cache_key(planet: str | None, submap: str | None, anchor: str) -> str:
    return f"{norm_text(planet or '')}|{norm_text(submap or '')}|{norm_text(anchor)}"


_CN_FLOOR_NUM = {
    "一": "1", "二": "2", "两": "2", "三": "3", "四": "4",
    "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
}
_FLOOR_RE = re.compile(r"(B\s*\d+|-\s*\d+|[一二三四五六七八九十]+|\d+)\s*层")


def parse_floor_from_texts(texts: list[str] | None) -> str | None:
    """Parse a canonical floor label (``"2层"`` / ``"-1层"``) from OCR texts.

    Returns ``None`` when no reliable floor token is present (``target_floor: null``).

    Ambiguity guard: location titles concatenate name and floor with a dash
    (``纷争荒墟-1层`` = floor 1), while basement floors use a bare dash/``B``
    (``-1层``).  A dash is only trusted as the basement marker when the character
    in front of it is NOT CJK — otherwise it is a name separator.
    """
    for t in texts or []:
        if not t:
            continue
        for m in _FLOOR_RE.finditer(t):
            tok = re.sub(r"\s+", "", m.group(1))
            basement = False
            if tok.startswith("B"):
                basement = True
                tok = tok[1:]
            elif tok.startswith("-"):
                dash_idx = m.start(1)
                prev = t[dash_idx - 1] if dash_idx > 0 else ""
                if not ("\u4e00" <= prev <= "\u9fff"):
                    basement = True
                # else: name separator (纷争荒墟-1层) — drop the dash either way.
                tok = tok[1:]
            elif t[: m.start(1)].endswith("-"):
                dash_idx = m.start(1) - 1
                prev = t[dash_idx - 1] if dash_idx > 0 else ""
                if not ("\u4e00" <= prev <= "\u9fff"):
                    basement = True
            tok = _CN_FLOOR_NUM.get(tok, tok)
            if not tok.isdigit():
                continue
            return ("-" if basement else "") + f"{int(tok)}层"
    return None


def floors_differ(a: str | None, b: str | None) -> bool:
    """True only when BOTH floors parsed and their canonical labels differ."""
    if not a or not b:
        return False
    na, nb = parse_floor_from_texts([a]), parse_floor_from_texts([b])
    if na is None or nb is None:
        return False
    return na != nb


class TeleportRunner:
    """Universal OCR + visual-anchor verified map teleporter.

    The backend (screen capture + input) is pluggable via `backend=`:
      * ``win32``          - default, unchanged historical behaviour.
      * ``android_scrcpy`` - virtual display capture + adb/UHID input.
    """

    def __init__(
        self,
        verbose: bool = False,
        offline_bgr: np.ndarray | None = None,
        backend: str = "win32",
        io: TeleportBackend | None = None,
    ):
        self.verbose = verbose
        self.offline_bgr = offline_bgr
        self.backend_name = backend
        if offline_bgr is not None:
            # Offline replay mode: no input at all, only the canned frame.
            self.io = None
            self.grabber = None
            self.sh, self.sw = offline_bgr.shape[:2]
        else:
            self.io = io if io is not None else make_backend(backend)
            self.sw, self.sh = self.io.screen_size()
            self.grabber = getattr(self.io, "grabber", None)
        self.sx = self.sw / float(REFERENCE_W)
        self.sy = self.sh / float(REFERENCE_H)
        # OCR tuning: the Android virtual display is half the reference resolution,
        # so glyphs are smaller -> up-sample before OCR and relax the conf floor.
        self.ocr_zoom = 2.0 if self.sx < 0.75 else 1.0
        self.ocr_min_conf = 0.30 if self.ocr_zoom != 1.0 else 0.40
        self.logs: list[str] = []
        self._anchor_tpl: np.ndarray | None = None
        if os.path.exists(ANCHOR_TPL_PATH):
            tpl = cv2.imread(ANCHOR_TPL_PATH, cv2.IMREAD_COLOR)
            if tpl is not None and tpl.size > 0:
                self._anchor_tpl = tpl

    def save_debug_overlay(self, bgr: np.ndarray, cands: list[dict[str, Any]], out_path: str = DEBUG_IMG_PATH) -> str:
        """Save annotated diagnostic image showing scan ROI and detected anchor candidates (SRE observability)."""
        vis = bgr.copy()
        x1, y1, x2, y2 = self.box(180, 130, 1860, 1225)
        cv2.rectangle(vis, (x1, y1), (x2, y2), (0, 255, 255), 2)
        for idx, c in enumerate(cands[:25]):
            color = (255, 180, 0) if c.get("source") == "geom_blue" else (0, 255, 0)
            cv2.circle(vis, (c["x"], c["y"]), max(16, int(round(22 * self.sx))), color, 2)
            cv2.putText(
                vis,
                f"#{idx + 1}:{c['score']:.2f}",
                (c["x"] + 18, max(20, c["y"] - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                color,
                2,
                cv2.LINE_AA,
            )
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        resized = cv2.resize(vis, (1280, 720), interpolation=cv2.INTER_AREA)
        cv2.imwrite(out_path, resized, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
        return out_path

    def close(self):
        if self.io is not None:
            # The backend owns its own grabber (win32) - do not close it twice.
            self.io.close()
            self.io = None
            self.grabber = None
        elif self.grabber:
            self.grabber.close()
            self.grabber = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self.logs.append(line)
        if self.verbose:
            print(line, file=sys.stderr)

    # --- Coordinate Scaling (2560x1440 reference -> physical pixels) ---

    def px(self, x_2k: float) -> int:
        return int(round(x_2k * self.sx))

    def py(self, y_2k: float) -> int:
        return int(round(y_2k * self.sy))

    def box(self, x1: float, y1: float, x2: float, y2: float) -> tuple[int, int, int, int]:
        return (self.px(x1), self.py(y1), self.px(x2), self.py(y2))

    # --- Safe Capture & Input Wrappers ---

    def ensure_safe(self):
        if self.io is not None:
            self.io.ensure_safe()

    def grab_bgr(self) -> np.ndarray:
        if self.offline_bgr is not None:
            return self.offline_bgr.copy()
        if self.io is None:
            raise RuntimeError("ERR:NO_BACKEND")
        pil = self.io.grab_pil()
        return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)

    def grab_pil(self) -> Image.Image:
        if self.offline_bgr is not None:
            return Image.fromarray(cv2.cvtColor(self.offline_bgr.copy(), cv2.COLOR_BGR2RGB))
        if self.io is None:
            raise RuntimeError("ERR:NO_BACKEND")
        return self.io.grab_pil()

    def key(self, combo: str, hold_ms: int = 80, post_ms: int = 350):
        self.ensure_safe()
        self.io.key(combo, hold_ms=hold_ms, post_ms=post_ms)

    def _to_screen(self, x: int, y: int) -> tuple[int, int]:
        ox = self.grabber.x if self.grabber is not None else 0
        oy = self.grabber.y if self.grabber is not None else 0
        return ox + int(x), oy + int(y)

    def click(self, x: int, y: int, post_ms: int = 400):
        self.ensure_safe()
        self.io.click(int(x), int(y), post_ms=post_ms)

    def drag(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 320, post_ms: int = 300):
        self.ensure_safe()
        self.io.drag(int(x1), int(y1), int(x2), int(y2), dur_ms=dur_ms, post_ms=post_ms)

    def scroll_at(self, x: int, y: int, delta: int, repeats: int = 1, gap_ms: int = 70, post_ms: int = 280):
        self.ensure_safe()
        self.io.scroll_at(int(x), int(y), int(delta), repeats=repeats, gap_ms=gap_ms, post_ms=post_ms)

    # --- OCR Primitives ---

    def ocr_region(
        self,
        im: Image.Image,
        region: tuple[int, int, int, int] | None = None,
        scale: float = 1.0,
        min_conf: float | None = None,
    ) -> list[dict[str, Any]]:
        """Run RapidOCR on region (native px) and return list of {text, cx, cy, x1, y1, x2, y2, conf}.

        The Android virtual display is 1280x720, i.e. half the 2560x1440 reference
        resolution, so glyphs are ~2x smaller there.  `ocr_zoom` up-samples the crop
        before OCR to recover the recognition quality, and `ocr_min_conf` relaxes the
        confidence floor accordingly (the coordinates are always mapped back to
        native pixels, so callers are unaffected).
        """
        if min_conf is None:
            min_conf = self.ocr_min_conf
        ox, oy = 0, 0
        src = im
        if region is not None:
            x1 = max(0, min(self.sw - 1, int(region[0])))
            y1 = max(0, min(self.sh - 1, int(region[1])))
            x2 = max(x1 + 1, min(self.sw, int(region[2])))
            y2 = max(y1 + 1, min(self.sh, int(region[3])))
            ox, oy = x1, y1
            src = im.crop((x1, y1, x2, y2))

        w, h = src.size
        eff_scale = scale * self.ocr_zoom
        if eff_scale != 1.0:
            nw = max(32, int(round(w * eff_scale)))
            nh = max(32, int(round(h * eff_scale)))
            arr = np.array(src.resize((nw, nh), Image.BILINEAR))
            sx, sy = w / float(nw), h / float(nh)
        else:
            arr = np.array(src)
            sx, sy = 1.0, 1.0

        ocr = obs_mod._get_ocr()
        res, _ = ocr(arr)
        out: list[dict[str, Any]] = []
        if res:
            for box, txt, conf in res:
                t = (txt or "").strip()
                c = float(conf)
                if t and c >= min_conf:
                    xs = [p[0] * sx + ox for p in box]
                    ys = [p[1] * sy + oy for p in box]
                    out.append(
                        {
                            "text": t,
                            "cx": int(round(sum(xs) / 4.0)),
                            "cy": int(round(sum(ys) / 4.0)),
                            "x1": int(round(min(xs))),
                            "y1": int(round(min(ys))),
                            "x2": int(round(max(xs))),
                            "y2": int(round(max(ys))),
                            "conf": round(c, 3),
                        }
                    )
        return out

    def find_best_ocr(
        self,
        items: list[dict[str, Any]],
        targets: str | list[str],
        threshold: float = 0.72,
    ) -> tuple[dict[str, Any] | None, float]:
        tlist = [targets] if isinstance(targets, str) else list(targets)
        best_item = None
        best_score = 0.0
        for it in items:
            for tgt in tlist:
                sc = text_match_score(it["text"], tgt)
                if sc > best_score:
                    best_score = sc
                    best_item = it
        if best_item is not None and best_score >= threshold:
            return best_item, best_score
        return None, best_score

    # --- UI State Detection ---

    def is_overworld(self, im: Image.Image) -> bool:
        deg, iou = obs_mod.detect_minimap_heading(im)
        return deg >= 0.0 and iou >= 0.25

    def read_map_header(self, im: Image.Image) -> dict[str, Any]:
        """Inspect top-left header & top-right Star Rail Map button."""
        tl = self.ocr_region(im, self.box(60, 20, 880, 210), scale=1.0)
        tr = self.ocr_region(im, self.box(1960, 140, 2500, 300), scale=1.0)
        tl_texts = [x["text"] for x in tl]
        tr_texts = [x["text"] for x in tr]

        star_btn, star_sc = self.find_best_ocr(tr, ["星轨航图"], threshold=0.65)
        back_btn, _ = self.find_best_ocr(tr, ["返回"], threshold=0.72)
        is_nav = any("导航" in t or "地图" in t for t in tl_texts) or star_btn is not None or back_btn is not None
        is_starmap = any("星轨航图" in t for t in tl_texts)

        # Heuristic: top-left usually shows "导航 / 星球" on line 1, submap name on line 2
        sorted_tl = sorted(tl, key=lambda x: (x["cy"], x["cx"]))
        submap_guess = ""
        for it in sorted_tl:
            txt = it["text"]
            if any(skip in txt for skip in ("导航", "星轨航图", "战利品", "探索", "次元扑满")):
                continue
            if len(norm_text(txt)) >= 2:
                submap_guess = txt
                # Prefer the lower line (larger cy) as submap name over planet header
        return {
            "is_map": is_nav,
            "is_starmap": is_starmap,
            "star_btn": star_btn,
            "back_btn": back_btn,
            "tl_texts": tl_texts,
            "tr_texts": tr_texts,
            "submap_guess": submap_guess,
        }

    #: Canvas-signature ROIs (2560x1440 reference): bottom zoom slider and the
    #: bottom-right round buttons.  Both exist only on the real map canvas;
    #: HUD frames are dark there, and modal dialogs dim them.
    MAP_CANVAS_REGIONS_REF = [
        (700, 1276, 1280, 1356, 0.20, 0.60),   # zoom slider: light, low-sat
        (1640, 1264, 1850, 1360, 0.35, 0.30),  # home / planet round buttons
    ]

    def _map_canvas_open(self, im: Image.Image) -> bool:
        """Re-verify the full 2D map canvas is really showing.

        Header OCR alone produced false positives (ensure_map_open "succeeded"
        on a HUD frame, then detect_player_marker ran on the minimap arrow).
        This check looks at canvas-only signatures: the zoom slider and the
        bottom-right round buttons are light, low-saturation UI on map frames,
        while HUD frames are dark there and dialogs dim them.  A detected
        floor-selector bar also counts (OCR signature, covers exotic map
        themes); 星轨航图 planet view skips the check (different canvas).
        """
        hsv = cv2.cvtColor(np.array(im.convert("RGB")), cv2.COLOR_RGB2HSV)
        s = hsv[:, :, 1].astype(float)
        v = hsv[:, :, 2].astype(float)
        for (x1, y1, x2, y2, need_light, max_sat) in self.MAP_CANVAS_REGIONS_REF:
            rx1, ry1, rx2, ry2 = self.box(x1, y1, x2, y2)
            rv, rs = v[ry1:ry2, rx1:rx2], s[ry1:ry2, rx1:rx2]
            if rv.size == 0:
                continue
            if float((rv >= 180).mean()) >= need_light and float((rs >= 60).mean()) <= max_sat:
                return True
        try:
            if self.detect_floors(im):
                return True
        except Exception:
            pass
        return False

    def ensure_map_open(self) -> dict[str, Any]:
        """Make sure the in-game Map (`M`) is open and clean (no blocking modal or 3D local room view)."""
        for attempt in range(4):
            im = self.grab_pil()
            hdr = self.read_map_header(im)
            if hdr["is_map"] or hdr["is_starmap"]:
                self.log(f"Map already open: tl={hdr['tl_texts']} tr={hdr['tr_texts']}")
                # If inside a 3D room local map (top-right shows '返回' instead of '星轨航图'), exit to full 2D map!
                if hdr.get("back_btn") is not None and hdr.get("star_btn") is None:
                    bb = hdr["back_btn"]
                    self.log(f"3D local room map detected; clicking 返回 at ({bb['cx']}, {bb['cy']})")
                    self.click(bb["cx"], bb["cy"], post_ms=750)
                    im = self.grab_pil()
                # Close any lingering right-side detail card or confirmation popup
                self._dismiss_map_popups(im)
                im2 = self.grab_pil()
                hdr2 = self.read_map_header(im2)
                # Re-verify the map canvas is really open (header OCR had false
                # positives on HUD frames).  On failure keep retrying; the map
                # must never be assumed open for the quest-goto flow.
                if hdr2["is_starmap"] or self._map_canvas_open(im2):
                    return hdr2
                self.log("Map header matched but canvas signature missing; treating as not open")
                # Canvas missing: close whatever state this is, then reopen via M.
                self.key("esc", hold_ms=80, post_ms=700)

            if self.is_overworld(im):
                self.log(f"Overworld detected, pressing M (attempt {attempt + 1})")
                self.key("m", hold_ms=80, post_ms=950)
            else:
                # Might be a sub-menu or dialog; try M directly first, then Esc
                self.log(f"Unknown UI state, pressing {'m' if attempt == 0 else 'esc'} (attempt {attempt + 1})")
                self.key("m" if attempt == 0 else "esc", hold_ms=80, post_ms=700)

        # The last key press may still be playing the map-open animation: the
        # header OCR can read almost nothing yet (e.g. real capture where it
        # read only '9' while the map was still sliding in -> false
        # ERR:CANNOT_OPEN_MAP even though the map opened right after).
        # Grab up to two final frames ~800ms apart; either one passing both the
        # header check and the canvas re-verify counts as open.
        last_hdr: dict[str, Any] | None = None
        last_reason = "unknown"
        for final in range(2):
            if final:
                time.sleep(0.8)
            im = self.grab_pil()
            last_hdr = self.read_map_header(im)
            if last_hdr["is_map"] or last_hdr["is_starmap"]:
                if last_hdr["is_starmap"] or self._map_canvas_open(im):
                    return last_hdr
                last_reason = "header matched but canvas signature missing"
            else:
                last_reason = f"tl={last_hdr['tl_texts']}, tr={last_hdr['tr_texts']}"
        raise RuntimeError(f"ERR:CANNOT_OPEN_MAP ({last_reason})")

    def _dismiss_map_popups(self, im: Image.Image):
        """Dismiss '是否传送至附近' confirmation or an already-open right detail card."""
        center_ocr = self.ocr_region(im, self.box(850, 520, 1720, 960), scale=0.8)
        cancel_btn, _ = self.find_best_ocr(center_ocr, ["取消"], threshold=0.80)
        if cancel_btn is not None:
            self.log("Dismissing centered confirmation modal via 取消")
            self.click(cancel_btn["cx"], cancel_btn["cy"], post_ms=350)
            return
        # If right panel has a visible "传送" or "追踪" button, click empty canvas to close it
        rb = self.ocr_region(im, self.box(1950, 1200, 2480, 1380), scale=1.0)
        if any(k in x["text"] for x in rb for k in ("传送", "追踪", "前往")):
            self.log("Closing existing right-side map detail panel")
            self.click(self.px(950), self.py(700), post_ms=300)

    # --- Planet Switching ("星轨航图") ---

    def switch_planet(self, planet: str) -> bool:
        kws = planet_keywords(planet)
        im = self.grab_pil()
        hdr = self.read_map_header(im)

        # Check if already on the target planet
        all_hdr = hdr["tl_texts"] + hdr["tr_texts"]
        for t in all_hdr:
            if any(text_match_score(t, kw) >= 0.72 for kw in kws):
                self.log(f"Already on target planet '{planet}' (header={t!r})")
                return True

        # Special shortcut for Astral Express when icon is on map bottom-right
        if not hdr["is_starmap"]:
            star_btn = hdr.get("star_btn")
            sx = star_btn["cx"] if star_btn else self.px(2200)
            sy = star_btn["cy"] if star_btn else self.py(215)
            self.log(f"Opening 星轨航图 at ({sx}, {sy})")
            self.click(sx, sy, post_ms=1000)

        # Search for planet name in Star Rail Map (full left/right sweep reaches far-left Herta from far-right V4.8 maps)
        drag_sweeps = [
            None,
            (self.px(1800), self.py(720), self.px(650), self.py(720)),
            (self.px(650), self.py(720), self.px(1950), self.py(720)),
            (self.px(650), self.py(720), self.px(1950), self.py(720)),
            (self.px(650), self.py(720), self.px(1950), self.py(720)),
        ]
        for idx, sweep in enumerate(drag_sweeps):
            if sweep is not None:
                self.log(f"Panning 星轨航图 sweep #{idx}")
                self.drag(*sweep, dur_ms=420, post_ms=500)
            im = self.grab_pil()
            items = self.ocr_region(im, self.box(0, 120, 2540, 1340), scale=0.75)
            hit, sc = self.find_best_ocr(items, kws, threshold=0.70)
            if hit is not None:
                self.log(f"Clicking planet '{hit['text']}' (score={sc}) at ({hit['cx']}, {hit['cy']})")
                self.click(hit["cx"], hit["cy"], post_ms=1100)
                # Confirm we entered the planet map
                im2 = self.grab_pil()
                hdr2 = self.read_map_header(im2)
                if hdr2["is_map"] and not hdr2["is_starmap"]:
                    return True
                # Some planets require clicking an "进入/查看地图" button or second click
                self.click(hit["cx"], hit["cy"], post_ms=1000)
                return True

        raise RuntimeError(f"ERR:PLANET_NOT_FOUND:{planet}")

    # --- Submap Switching (Right-Side List OCR + Scroll) ---

    def detect_selected_submap(self, im: Image.Image) -> str:
        """Read currently selected submap from the dark-highlighted row in the right list."""
        list_roi = self.box(1880, 260, 2530, 1340)
        x1, y1, x2, y2 = list_roi
        arr = np.array(im.crop(list_roi).convert("RGB"))
        items = self.ocr_region(im, list_roi, scale=1.0, min_conf=0.35)
        probe_x = max(0, min(arr.shape[1] - 1, x2 - x1 - self.px(40)))
        best = ("", 999.0)
        for it in items:
            ry = int(round(it["cy"] - y1))
            if ry < 4 or ry >= arr.shape[0] - 4:
                continue
            band = arr[max(0, ry - 6) : min(arr.shape[0], ry + 7), max(0, probe_x - 3) : probe_x + 4]
            lum = float(band.mean()) if band.size else 255.0
            if lum < 100.0 and lum < best[1]:
                best = (it["text"], lum)
        return best[0]

    def switch_submap(self, submap: str) -> bool:
        im = self.grab_pil()
        cur = self.detect_selected_submap(im)
        if text_match_score(cur, submap) >= 0.78:
            self.log(f"Already on target submap '{submap}' (selected={cur!r})")
            return True

        # Ensure right-side list is not covered by a detail card
        self._dismiss_map_popups(im)
        list_roi = self.box(1880, 260, 2530, 1340)
        scroll_x, scroll_y = self.px(2200), self.py(760)

        def _try_click_visible() -> bool:
            img = self.grab_pil()
            items = self.ocr_region(img, list_roi, scale=1.0)
            hit, sc = self.find_best_ocr(items, submap, threshold=0.76)
            if hit is not None:
                self.log(f"Clicking submap '{hit['text']}' (score={sc}) at ({hit['cx']}, {hit['cy']})")
                self.click(hit["cx"], hit["cy"], post_ms=800)
                sel = self.detect_selected_submap(self.grab_pil())
                self.log(f"Selected submap after click: {sel!r}")
                if text_match_score(sel, submap) >= 0.72:
                    return True
                # One retry click in case the first click dismissed an overlay or missed focus
                self.click(hit["cx"], hit["cy"], post_ms=900)
                sel_retry = self.detect_selected_submap(self.grab_pil())
                self.log(f"Selected submap after retry click: {sel_retry!r}")
                return text_match_score(sel_retry, submap) >= 0.72
            return False

        if _try_click_visible():
            return True

        # Scroll to top of right submap list first (wheel + drag fallback for HSR Unity scrollviews)
        self.log("Submap not immediately visible; scrolling right list to top")
        self.scroll_at(scroll_x, scroll_y, delta=480, repeats=4, gap_ms=60, post_ms=250)
        self.drag(self.px(2200), self.py(420), self.px(2200), self.py(1150), dur_ms=320, post_ms=350)
        self.drag(self.px(2200), self.py(420), self.px(2200), self.py(1150), dur_ms=320, post_ms=350)
        if _try_click_visible():
            return True

        prev_sig = ""
        stagnant = 0
        for step in range(12):
            # Prefer drag-scroll downward on right list (more reliable than wheel across HSR submap lists)
            if stagnant == 0:
                self.scroll_at(scroll_x, scroll_y, delta=-480, repeats=3, gap_ms=60, post_ms=280)
            else:
                self.drag(self.px(2200), self.py(1120), self.px(2200), self.py(440), dur_ms=340, post_ms=420)
            img = self.grab_pil()
            items = self.ocr_region(img, list_roi, scale=1.0)
            hit, sc = self.find_best_ocr(items, submap, threshold=0.76)
            if hit is not None:
                self.log(f"Found submap '{hit['text']}' on scroll #{step + 1} (score={sc})")
                self.click(hit["cx"], hit["cy"], post_ms=800)
                sel = self.detect_selected_submap(self.grab_pil())
                self.log(f"Selected submap after scroll-click: {sel!r}")
                if text_match_score(sel, submap) >= 0.72:
                    return True
            sig = "|".join(x["text"] for x in items[:6])
            if sig and sig == prev_sig:
                stagnant += 1
                if stagnant >= 2:
                    # Try one more full drag before concluding end-of-list
                    if stagnant == 2:
                        self.drag(self.px(2200), self.py(1120), self.px(2200), self.py(440), dur_ms=340, post_ms=420)
                        continue
                    break
            else:
                stagnant = 0
            prev_sig = sig

        raise RuntimeError(f"ERR:SUBMAP_NOT_FOUND:{submap}")

    # --- Multi-Floor Detection & Switching (Left Floor Bar) ---

    def detect_floors(self, im: Image.Image) -> list[dict[str, Any]]:
        """Detect floor buttons on left vertical bar or bottom horizontal bar (e.g. '3层', '2层', '1层', 'B1', 'F2')."""
        rois = [
            self.box(15, 760, 220, 1380),
            self.box(220, 1210, 1120, 1380),
        ]
        floors: list[dict[str, Any]] = []
        floor_re = re.compile(r"^([B\-]?\d+层|F\d+|B\d+|底层|上层|下层|中层|顶层|\d+F)$", re.IGNORECASE)
        for roi in rois:
            items = self.ocr_region(im, roi, scale=1.0, min_conf=0.35)
            for it in items:
                t = norm_text(it["text"]).upper()
                if floor_re.match(t) or "层" in it["text"]:
                    if all(math.hypot(it["cx"] - f["cx"], it["cy"] - f["cy"]) >= self.px(25) for f in floors):
                        floors.append(it)
        floors.sort(key=lambda x: (x["cy"], x["cx"]))
        return floors

    def detect_current_floor(self, im: Image.Image, floors: list[dict[str, Any]] | None = None) -> str:
        """Return the floor button that is currently highlighted (e.g. ``"-1层"``).

        In the HSR map the selected floor is drawn on a bright filled plate, so the
        label region around it is markedly brighter than the unselected ones.
        """
        if floors is None:
            floors = self.detect_floors(im)
        if not floors:
            return ""
        arr = np.array(im.convert("L"))
        best_name = ""
        best_lum = -1.0
        for f in floors:
            cx, cy = int(f["cx"]), int(f["cy"])
            half_w = max(10, int(round(26 * self.sx)))
            half_h = max(8, int(round(16 * self.sy)))
            x1 = max(0, cx - half_w)
            x2 = min(arr.shape[1], cx + half_w)
            y1 = max(0, cy - half_h)
            y2 = min(arr.shape[0], cy + half_h)
            if x2 <= x1 or y2 <= y1:
                continue
            lum = float(arr[y1:y2, x1:x2].mean())
            if lum > best_lum:
                best_lum = lum
                best_name = str(f["text"]).strip()
        return best_name

    def select_floor(self, floor_name: str, floors: list[dict[str, Any]] | None = None) -> bool:
        if floors is None:
            floors = self.detect_floors(self.grab_pil())
        if not floors:
            return False
        hit, sc = self.find_best_ocr(floors, floor_name, threshold=0.65)
        if hit is not None:
            self.log(f"Switching floor to '{hit['text']}' (score={sc}) at ({hit['cx']}, {hit['cy']})")
            # HSR floor buttons ignore plain SetCursorPos clicks in windowed mode; a 0-px drag works.
            self.drag(hit["cx"], hit["cy"], hit["cx"], hit["cy"], dur_ms=80, post_ms=650)
            return True
        return False

    # --- Solid-White Space Anchor Detector (OpenCV Geometry + Optional Template) ---

    def detect_solid_white_anchors(self, bgr: np.ndarray) -> list[dict[str, Any]]:
        """
        Detect solid bright-white or bright cyan-blue Space Anchor icons on the map canvas.

        Naturally filters out:
          - Translucent anchors on other floors (too dim / low core luminance)
          - Bottom zoom slider & floor UI bar (y > 1225 excluded)
          - Yellow/red/pink mission or challenge badges
        """
        x1, y1, x2, y2 = self.box(180, 130, 1860, 1225)
        canvas = bgr[y1:y2, x1:x2]
        if canvas.size == 0:
            return []

        hsv = cv2.cvtColor(canvas, cv2.COLOR_BGR2HSV)
        h_ch, s_ch, v_ch = cv2.split(hsv)

        # Mask 1: classic bright neutral-white Space Anchor (Herta/Jarilo/Luofu/Penacony)
        white_mask = (v_ch >= 220) & (s_ch <= 48)
        # Mask 2: bright cyan/sky-blue Space Anchor (e.g. Erxiang Paradise / World's End Tavern)
        # OpenCV H in [0..179]; cyan/sky-blue spans roughly [88..118]
        blue_anchor_mask = (h_ch >= 88) & (h_ch <= 118) & (s_ch >= 45) & (s_ch <= 215) & (v_ch >= 190)

        combined_mask = (white_mask | blue_anchor_mask).astype(np.uint8) * 255
        # Remove 1px noise while keeping crisp diamond/star silhouette
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        white_clean = cv2.morphologyEx(combined_mask, cv2.MORPH_OPEN, kernel)
        white_clean = cv2.morphologyEx(white_clean, cv2.MORPH_CLOSE, kernel)

        num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(white_clean, connectivity=8)

        scale_area = self.sx * self.sy
        min_area = max(35, int(round(100 * scale_area)))
        max_area = max(400, int(round(2200 * scale_area)))
        min_dim = max(8, int(round(14 * min(self.sx, self.sy))))
        max_dim = max(36, int(round(72 * max(self.sx, self.sy))))

        candidates: list[dict[str, Any]] = []
        ch, cw = canvas.shape[:2]

        for i in range(1, num_labels):
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            area = int(stats[i, cv2.CC_STAT_AREA])
            if not (min_area <= area <= max_area):
                continue
            if not (min_dim <= bw <= max_dim and min_dim <= bh <= max_dim):
                continue
            aspect = bw / float(max(1, bh))
            # Space anchors are vertical diamond/pin icons (aspect ~0.42..1.45)
            if not (0.42 <= aspect <= 1.45):
                continue
            fill = area / float(max(1, bw * bh))
            if not (0.18 <= fill <= 0.82):
                continue

            cx_local = int(round(centroids[i][0]))
            cy_local = int(round(centroids[i][1]))

            # Exclude HUD corners (top-left exploration counters, bottom-right quick bar)
            gx = x1 + cx_local
            gy = y1 + cy_local
            if gx < self.px(520) and gy < self.py(260):
                continue
            if gx > self.px(1640) and gy > self.py(1180):
                continue

            # Check local ring around icon: real anchors sit on a darker high-contrast outline/map bg
            r_in = max(bw, bh) // 2 + 2
            r_out = r_in + max(6, int(round(12 * self.sx)))
            rx1 = max(0, cx_local - r_out)
            ry1 = max(0, cy_local - r_out)
            rx2 = min(cw, cx_local + r_out)
            ry2 = min(ch, cy_local + r_out)
            ring_v = v_ch[ry1:ry2, rx1:rx2]
            ring_h = h_ch[ry1:ry2, rx1:rx2]
            ring_s = s_ch[ry1:ry2, rx1:rx2]
            if ring_v.size == 0:
                continue

            # Reject warm colorful badges (yellow/orange/red/magenta mission/challenge icons)
            warm_sat_ratio = float(np.mean((ring_s > 110) & ((ring_h < 80) | (ring_h > 130))))
            if warm_sat_ratio > 0.35:
                continue

            # Distinguish blue Space Anchors (work even on bright/white map backgrounds like Qianxing City)
            # from plain white map labels (which still need darker surrounding contrast)
            bx = int(stats[i, cv2.CC_STAT_LEFT])
            by = int(stats[i, cv2.CC_STAT_TOP])
            comp_mask = labels[by : by + bh, bx : bx + bw] == i
            blue_core_ratio = float(np.mean(blue_anchor_mask[by : by + bh, bx : bx + bw][comp_mask]))
            is_blue_anchor = blue_core_ratio >= 0.28

            # Contrast check: pure-white anchors need dark outline/bg; blue anchors stand out on both dark & light bg
            dark_ratio = float(np.mean(ring_v < 175))
            if (not is_blue_anchor) and dark_ratio < 0.12:
                continue

            # Symmetry check: anchors are horizontally symmetric
            comp_patch = comp_mask.astype(np.uint8)
            flipped = cv2.flip(comp_patch, 1)
            sym = float(np.sum(comp_patch & flipped)) / float(max(1, np.sum(comp_patch | flipped)))
            if sym < 0.45:
                continue

            color_bonus = 0.20 if is_blue_anchor else 0.0
            score = round(
                sym * 0.50 + min(1.0, dark_ratio * 1.4) * 0.25 + (1.0 - warm_sat_ratio) * 0.10 + color_bonus,
                3,
            )
            candidates.append(
                {
                    "x": gx,
                    "y": gy,
                    "w": bw,
                    "h": bh,
                    "area": area,
                    "sym": round(sym, 3),
                    "score": score,
                    "source": "geom_blue" if is_blue_anchor else "geom_white",
                }
            )

        # Optional template-matching booster if we already learned an exact anchor patch
        if self._anchor_tpl is not None:
            th, tw = self._anchor_tpl.shape[:2]
            if ch > th and cw > tw:
                res = cv2.matchTemplate(canvas, self._anchor_tpl, cv2.TM_CCOEFF_NORMED)
                ys, xs = np.where(res >= 0.74)
                for ty, tx in zip(ys.tolist(), xs.tolist()):
                    gx = x1 + tx + tw // 2
                    gy = y1 + ty + th // 2
                    sc = float(res[ty, tx])
                    candidates.append(
                        {
                            "x": gx,
                            "y": gy,
                            "w": tw,
                            "h": th,
                            "area": tw * th,
                            "sym": 1.0,
                            "score": round(0.8 + sc * 0.5, 3),
                            "source": "tpl",
                        }
                    )

        # Non-maximum suppression (keep highest-scoring point within 28px radius)
        candidates.sort(key=lambda c: c["score"], reverse=True)
        min_dist = max(18, int(round(28 * min(self.sx, self.sy))))
        kept: list[dict[str, Any]] = []
        for c in candidates:
            if all(math.hypot(c["x"] - k["x"], c["y"] - k["y"]) >= min_dist for k in kept):
                kept.append(c)
        return kept

    def _maybe_learn_anchor_template(self, pre_click_bgr: np.ndarray, cx: int, cy: int):
        """Save a clean 40x46 template around a verified Space Anchor once."""
        if self._anchor_tpl is not None:
            return
        half_w = int(round(20 * self.sx))
        half_h = int(round(23 * self.sy))
        x1, y1 = max(0, cx - half_w), max(0, cy - half_h)
        x2, y2 = min(self.sw, cx + half_w), min(self.sh, cy + half_h)
        patch = pre_click_bgr[y1:y2, x1:x2]
        if patch.shape[0] >= 24 and patch.shape[1] >= 20:
            os.makedirs(os.path.dirname(ANCHOR_TPL_PATH), exist_ok=True)
            cv2.imwrite(ANCHOR_TPL_PATH, patch)
            self._anchor_tpl = patch
            self.log(f"Learned anchor template at {ANCHOR_TPL_PATH}")

    # --- Inspect Right Panel & Overlap Disambiguation Popup ---

    def read_right_panel(self, im: Image.Image) -> dict[str, Any]:
        """Read title (top header line ONLY, excluding flavor description) and action button ('传送')."""
        # Restrict title OCR to top header band (y=115..255) so flavor text mentioning other landmarks never false-matches
        title_items = self.ocr_region(im, self.box(1760, 115, 2540, 255), scale=1.0)
        title_items.sort(key=lambda x: (x["cy"], x["cx"]))
        btn_items = self.ocr_region(im, self.box(1860, 1180, 2530, 1410), scale=1.0, min_conf=0.30)

        tp_btn, tp_sc = self.find_best_ocr(btn_items, ["传送"], threshold=0.72)
        goto_btn, goto_sc = self.find_best_ocr(btn_items, ["前往"], threshold=0.72)
        stop_btn, stop_sc = self.find_best_ocr(btn_items, ["停止追踪"], threshold=0.72)
        title_texts = [x["text"] for x in title_items]
        is_anchor_type = any("界域锚点" in t or "锚点" in t for t in title_texts)
        return {
            "titles": title_texts,
            "is_anchor": is_anchor_type,
            "teleport_btn": tp_btn,
            "teleport_score": tp_sc,
            "btn_texts": [x["text"] for x in btn_items],
            # Quest-tracking panel buttons (quest-goto teleport flow):
            "goto_btn": goto_btn,
            "goto_score": goto_sc,
            "stop_btn": stop_btn,
            "stop_score": stop_sc,
        }

    def _poll_quest_panel(
        self,
        max_s: float = 2.5,
        interval_s: float = 0.5,
    ) -> dict[str, Any]:
        """Poll read_right_panel until the quest card's 前往 button shows up.

        Clicking the gold quest diamond switches the right panel from the
        submap list to the quest detail card, and that switch can take well
        over 550ms on real devices (a single read at
        post_ms=550 still saw the stale 星轨航图 subdomain list -> false
        PANEL_NOT_QUEST -> the esc retry closed the whole map).  Poll instead:
        the first frame the quest card (goto_btn) is on, return it; when the
        deadline passes without it, return the last (stale/wrong) panel and
        let the caller classify it.
        """
        deadline = time.monotonic() + max_s
        panel: dict[str, Any] = {}
        while True:
            panel = self.read_right_panel(self.grab_pil())
            if panel.get("goto_btn") is not None or time.monotonic() >= deadline:
                return panel
            time.sleep(interval_s)

    def click_and_inspect_candidate(
        self,
        cx: int,
        cy: int,
        target_anchor: str | None = None,
    ) -> dict[str, Any]:
        """
        Click a candidate icon, handle overlap disambiguation list if shown,
        and read the resulting right-side detail panel.
        """
        pre_bgr = self.grab_bgr()
        self.click(cx, cy, post_ms=420)
        im = self.grab_pil()

        # Check right panel first; guard against accidentally entering a 3D map cube view ("规则说明")
        tr_guard = self.ocr_region(im, self.box(2100, 30, 2540, 160), scale=1.0)
        if any("规则说明" in x["text"] for x in tr_guard):
            self.log("Accidentally entered 3D map view (规则说明); pressing Esc to return to 2D map")
            self.key("esc", hold_ms=80, post_ms=500)
            return {"matched": False, "score": 0.0, "title": "", "panel": {"titles": [], "is_anchor": False, "teleport_btn": None, "teleport_score": 0.0, "btn_texts": []}}

        panel = self.read_right_panel(im)
        if panel["teleport_btn"] is not None or panel["titles"]:
            if target_anchor:
                best_t, best_sc = self._match_panel_title(panel["titles"], target_anchor)
                if best_t is not None and panel["teleport_btn"] is not None:
                    self._maybe_learn_anchor_template(pre_bgr, cx, cy)
                    return {"matched": True, "score": best_sc, "title": best_t, "panel": panel}

        # Check if clicking opened an overlap multi-select popup near (cx, cy)!
        if target_anchor:
            pop_roi = (
                max(0, cx - self.px(320)),
                max(0, cy - self.py(260)),
                min(self.sw, cx + self.px(520)),
                min(self.sh, cy + self.py(260)),
            )
            pop_items = self.ocr_region(im, pop_roi, scale=1.0)
            pop_hit, pop_sc = self.find_best_ocr(pop_items, target_anchor, threshold=0.74)
            if pop_hit is not None:
                self.log(
                    f"Overlap popup hit '{pop_hit['text']}' (score={pop_sc}) at ({pop_hit['cx']}, {pop_hit['cy']})"
                )
                self.click(pop_hit["cx"], pop_hit["cy"], post_ms=450)
                im2 = self.grab_pil()
                panel2 = self.read_right_panel(im2)
                best_t2, best_sc2 = self._match_panel_title(panel2["titles"], target_anchor)
                if best_t2 is not None and panel2["teleport_btn"] is not None:
                    return {"matched": True, "score": best_sc2, "title": best_t2, "panel": panel2}
                panel = panel2

        best_t, best_sc = (
            self._match_panel_title(panel["titles"], target_anchor) if target_anchor else (None, 0.0)
        )
        return {
            "matched": bool(target_anchor and best_t is not None and panel["teleport_btn"] is not None),
            "score": best_sc,
            "title": best_t or (panel["titles"][0] if panel["titles"] else ""),
            "panel": panel,
        }

    def _match_panel_title(self, titles: list[str], target: str) -> tuple[str | None, float]:
        best_t = None
        best_sc = 0.0
        for t in titles:
            if any(skip in t for skip in ("界域锚点", "传送", "追踪", "探索进度")):
                continue
            sc = text_match_score(t, target)
            if sc > best_sc:
                best_sc = sc
                best_t = t
        if best_t is not None and best_sc >= 0.72:
            return best_t, best_sc
        return None, best_sc

    # --- Map Viewport Sweeping & Anchor Search ---

    def _search_current_view(
        self,
        target_anchor: str,
        hint_pos: tuple[float, float] | None = None,
        max_clicks: int = 8,
        deadline: float | None = None,
    ) -> dict[str, Any] | None:
        if deadline and time.time() >= deadline:
            return None
        bgr = self.grab_bgr()
        cands = self.detect_solid_white_anchors(bgr)
        self.log(f"Detected {len(cands)} solid-white anchor candidates in current view")
        if not cands:
            return None

        # If we have a cached normalized hint (rx, ry), test nearest candidates first
        if hint_pos is not None:
            hx, hy = hint_pos[0] * self.sw, hint_pos[1] * self.sh
            cands.sort(key=lambda c: math.hypot(c["x"] - hx, c["y"] - hy))

        for idx, c in enumerate(cands[:max_clicks]):
            if deadline and time.time() >= deadline:
                self.log("Search deadline reached inside current view")
                return None
            self.log(f"Testing candidate #{idx + 1} at ({c['x']}, {c['y']}) score={c['score']} src={c['source']}")
            res = self.click_and_inspect_candidate(c["x"], c["y"], target_anchor=target_anchor)
            self.log(f"  -> titles={res['panel']['titles']} tp={res['panel']['teleport_btn'] is not None}")
            if res["matched"]:
                res["anchor_xy"] = (c["x"], c["y"])
                return res
        return None

    def _pan_map(self, direction: str):
        """Pan the map canvas so the named region ('north'/'south'/'west'/'east') moves toward center."""
        cx, cy = self.px(1020), self.py(720)
        dx = self.px(540)
        dy = self.py(460)
        # Dragging map DOWN brings NORTHERN areas into view, etc.
        if direction == "north":
            self.drag(cx, cy - dy // 2, cx, cy + dy // 2, dur_ms=340, post_ms=320)
        elif direction == "south":
            self.drag(cx, cy + dy // 2, cx, cy - dy // 2, dur_ms=340, post_ms=320)
        elif direction == "west":
            self.drag(cx - dx // 2, cy, cx + dx // 2, cy, dur_ms=340, post_ms=320)
        elif direction == "east":
            self.drag(cx + dx // 2, cy, cx - dx // 2, cy, dur_ms=340, post_ms=320)
        elif direction == "nw":
            self.drag(cx - dx // 2, cy - dy // 2, cx + dx // 2, cy + dy // 2, dur_ms=360, post_ms=320)
        elif direction == "ne":
            self.drag(cx + dx // 2, cy - dy // 2, cx - dx // 2, cy + dy // 2, dur_ms=360, post_ms=320)
        elif direction == "sw":
            self.drag(cx - dx // 2, cy + dy // 2, cx + dx // 2, cy - dy // 2, dur_ms=360, post_ms=320)
        elif direction == "se":
            self.drag(cx + dx // 2, cy + dy // 2, cx - dx // 2, cy - dy // 2, dur_ms=360, post_ms=320)

    def _zoom_map(self, delta: int, repeats: int = 3):
        self.scroll_at(self.px(1020), self.py(720), delta=delta, repeats=repeats, gap_ms=60, post_ms=320)

    def find_anchor_on_current_floor(
        self,
        target_anchor: str,
        cached_hint: dict[str, Any] | None = None,
        deadline: float | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """Search current floor with optional cached pan hint, then zoom/pan sweep."""
        hint_pos = None
        if cached_hint and isinstance(cached_hint.get("rel_xy"), list) and len(cached_hint["rel_xy"]) == 2:
            hint_pos = (float(cached_hint["rel_xy"][0]), float(cached_hint["rel_xy"][1]))

        # Pass 0: cached pan hint if available
        cached_pan = cached_hint.get("pan", "center") if cached_hint else "center"
        if cached_pan != "center":
            self.log(f"Applying cached pan hint: {cached_pan}")
            self._zoom_map(delta=240, repeats=2)
            self._pan_map(cached_pan)
            hit = self._search_current_view(target_anchor, hint_pos=hint_pos, deadline=deadline)
            if hit is not None:
                return hit, cached_pan

        # Pass 1: current viewport as-is
        hit = self._search_current_view(target_anchor, hint_pos=hint_pos, deadline=deadline)
        if hit is not None:
            return hit, "center"

        if deadline and time.time() >= deadline:
            return None, "timeout"

        # Pass 2: zoom out via '-' button / wheel so huge maps (like Qianxing City) show edge anchors
        self.log("Zooming out to overview for full-map anchor sweep")
        self._zoom_map(delta=-360, repeats=4)
        hit = self._search_current_view(target_anchor, deadline=deadline)
        if hit is not None:
            return hit, "overview"

        if deadline and time.time() >= deadline:
            return None, "timeout"

        # Pass 3: zoom in slightly (separates crowded icons) & symmetric return-to-center quadrant sweep
        self.log("Zooming in slightly and sweeping symmetric north/south/west/east quadrants")
        self._zoom_map(delta=240, repeats=2)
        sweep_plan = [
            ("north", ["north"], ["south"]),
            ("south", ["south"], ["north"]),
            ("west", ["west"], ["east"]),
            ("east", ["east"], ["west"]),
            ("nw", ["nw"], ["se"]),
            ("ne", ["ne"], ["sw"]),
        ]
        for label, go_moves, back_moves in sweep_plan:
            if deadline and time.time() >= deadline:
                return None, "timeout"
            for mv in go_moves:
                self._pan_map(mv)
            hit = self._search_current_view(target_anchor, deadline=deadline)
            if hit is not None:
                return hit, label
            for mv in back_moves:
                self._pan_map(mv)

        return None, "none"

    # --- Wait for Teleport Loading Completion ---

    def wait_for_overworld_landing(self, timeout_s: float = 16.0) -> dict[str, Any]:
        t0 = time.time()
        saw_loading = False
        while (time.time() - t0) < timeout_s:
            time.sleep(0.4)
            im = self.grab_pil()
            deg, iou = obs_mod.detect_minimap_heading(im)
            if deg >= 0.0 and iou >= 0.25:
                # Confirm stable frame (not fading out of map)
                hdr = self.read_map_header(im)
                if not hdr["is_map"] and not hdr["is_starmap"]:
                    time.sleep(0.6)
                    im_final = self.grab_pil()
                    f_deg, f_iou = obs_mod.detect_minimap_heading(im_final)
                    # Reset observe.py motion reference frame after teleport
                    try:
                        obs_mod.compute_minimap_motion(im_final, f_iou, reset=True)
                    except Exception:
                        pass
                    return {
                        "landed": True,
                        "wait_s": round(time.time() - t0, 2),
                        "saw_loading": saw_loading,
                        "heading_deg": round(f_deg, 1),
                        "heading_iou": round(f_iou, 3),
                    }
            else:
                saw_loading = True
        return {"landed": False, "wait_s": round(time.time() - t0, 2), "saw_loading": saw_loading}

    def _in_place_confirmed(self, pre_player_xy, pre_im) -> dict[str, Any] | None:
        """Decide whether a failed teleport actually resolved in place.

        A repeat teleport to the anchor the player already stands on moves the
        character <IN_PLACE_MOVED_PX px and the landing window expires without a
        fresh loading screen (second quest-goto to the same anchor).
        That is success-in-place, not LANDING_NOT_CONFIRMED.  Either check
        confirms it:
          - the big map is still open: blue player marker vs ``pre_player_xy``;
          - the overworld HUD is visible: phase-correlate the minimap against
            ``pre_im`` (the HUD frame captured before the map was opened).
        Returns ``{"moved_px", "how"}`` or None.  Never raises.
        """
        try:
            im_now = self.grab_pil()
            hdr = self.read_map_header(im_now)
            if hdr.get("is_map") or hdr.get("is_starmap"):
                xy = self.detect_player_marker(self.grab_bgr())
                if pre_player_xy and xy:
                    moved = float(math.hypot(xy[0] - pre_player_xy[0], xy[1] - pre_player_xy[1]))
                    if moved < IN_PLACE_MOVED_PX:
                        return {"moved_px": round(moved, 1), "how": "map_player"}
                return None
            if pre_im is not None:
                moved = hud_minimap_motion_px(pre_im, im_now)
                if moved is not None and moved < IN_PLACE_MOVED_PX:
                    return {"moved_px": round(moved, 1), "how": "hud_minimap"}
        except Exception:
            return None
        return None

    # --- Main Public Flows ---

    def list_visible_anchors(self) -> dict[str, Any]:
        """Open map (if needed), detect all visible solid-white anchors, and OCR their names."""
        hdr = self.ensure_map_open()
        bgr = self.grab_bgr()
        cands = self.detect_solid_white_anchors(bgr)
        results: list[dict[str, Any]] = []
        for c in cands[:20]:
            res = self.click_and_inspect_candidate(c["x"], c["y"], target_anchor=None)
            panel = res["panel"]
            if panel["teleport_btn"] is not None:
                # Pick first non-boilerplate line as name
                name = next(
                    (t for t in panel["titles"] if t and "界域锚点" not in t and "探索进度" not in t),
                    panel["titles"][0] if panel["titles"] else "",
                )
                results.append(
                    {
                        "name": name,
                        "x": c["x"],
                        "y": c["y"],
                        "is_anchor": panel["is_anchor"],
                        "titles": panel["titles"],
                    }
                )
        return {
            "ok": True,
            "submap": hdr["submap_guess"],
            "header": hdr["tl_texts"],
            "candidates_found": len(cands),
            "anchors": results,
        }

    def teleport_to_nearest_anchor(
        self,
        floor: str | None = None,
        timeout_s: float = 40.0,
    ) -> dict[str, Any]:
        """Teleport to the nearest realm anchor (界域锚点) on the current map.

        Used as the stuck-recovery escape hatch: when the character is wedged in a
        wall on a multi-floor map (e.g. Amphoreus), hopping back to the closest
        anchor puts us on solid ground with a fresh route to plan.

        Returns a dict with ``ok``, ``anchor`` (the anchor name) and ``floor``.
        """
        t_start = time.time()
        result: dict[str, Any] = {"ok": False, "anchor": None, "floor": floor or ""}
        # HUD frame before the map opens: bracket for the in-place landing check.
        pre_im = self.grab_pil()

        hdr = self.ensure_map_open()
        result["submap"] = hdr.get("submap_guess") or ""

        # Optionally switch to a specific floor first.
        if floor:
            floors = self.detect_floors(self.grab_pil())
            if floors and self.select_floor(floor, floors):
                result["floor"] = floor
                time.sleep(0.6)

        # Find the anchors visible in the current viewport and pick the closest one
        # to the player marker (the player is drawn on the map as a blue arrow).
        bgr = self.grab_bgr()
        cands = self.detect_solid_white_anchors(bgr)
        if not cands:
            result["reason"] = "NO_ANCHOR_CANDIDATES"
            return result

        player_xy = self.detect_player_marker(bgr)
        result["player_xy"] = list(player_xy) if player_xy else None
        result["candidates_found"] = len(cands)

        # The player arrow is blue and can be mistaken for a blue anchor icon;
        # drop any candidate that sits on the player marker.
        if player_xy:
            px, py = player_xy
            cands = [
                c for c in cands
                if math.hypot(c["x"] - px, c["y"] - py) > max(18.0, 12.0 * self.sx)
            ]
        result["anchor_candidates"] = len(cands)
        if not cands:
            result["reason"] = "NO_ANCHOR_CANDIDATES"
            return result

        # Prefer anchors whose right-hand panel reports 界域锚点 (realm anchor).
        ranked = sorted(
            cands,
            key=lambda c: (math.hypot(c["x"] - player_xy[0], c["y"] - player_xy[1]) if player_xy else 0.0),
        )

        best = None
        for cand in ranked[:6]:
            if time.time() - t_start > timeout_s:
                break
            insp = self.click_and_inspect_candidate(cand["x"], cand["y"], target_anchor=None)
            panel = insp["panel"]
            if panel.get("teleport_btn") is None:
                continue
            name = next(
                (t for t in panel["titles"] if t and "界域锚点" not in t and "探索进度" not in t),
                panel["titles"][0] if panel["titles"] else "",
            )
            if panel.get("is_anchor") or not best:
                best = {"name": name, "cand": cand, "panel": panel}
            if panel.get("is_anchor"):
                break
        if best is None:
            result["reason"] = "NO_ANCHOR_WITH_TELEPORT_BUTTON"
            return result

        result["anchor"] = best["name"]
        tp_btn = best["panel"]["teleport_btn"]
        tp_x = tp_btn["cx"] if tp_btn else self.px(2200)
        tp_y = tp_btn["cy"] if tp_btn else self.py(1295)
        self.log(f"Teleporting to nearest anchor '{best['name']}' via 传送 at ({tp_x}, {tp_y})")
        self.click(tp_x, tp_y, post_ms=700)
        landing = self.wait_for_overworld_landing(timeout_s=16.0)
        result["ok"] = bool(landing.get("landed"))
        result["landing"] = landing
        result["elapsed_s"] = round(time.time() - t_start, 2)
        if not result["ok"]:
            in_place = self._in_place_confirmed(result.get("player_xy"), pre_im)
            if in_place:
                # Already standing on this anchor: position barely moved and no
                # fresh loading screen — success-in-place, not a failure.
                result["ok"] = True
                result["reason"] = "OK_IN_PLACE"
                result["landing"]["in_place"] = in_place
            else:
                result["reason"] = "LANDING_NOT_CONFIRMED"
        return result

    #: Vertical band (2560x1440 reference) in which the submap-list panel and
    #: its selected row live; used by _detect_submap_panel_left.
    SUBMAP_PANEL_BAND_REF = (260, 1290)
    #: Horizontal margin (reference px) the selected dark row may fall short of
    #: the right screen edge (screen-edge vignette interrupts the dark run).
    SUBMAP_PANEL_RIGHT_MARGIN_REF = 70

    def _detect_submap_panel_left(self, im: Image.Image) -> int | None:
        """Detect the left edge (native px) of the right submap-list panel.

        The panel width varies with its content (~866 @720p with rows
        expanded vs ~949 collapsed), so a fixed exclusion line (862 @720p)
        could mask a real quest diamond near the edge (e.g. (880,126)).
        Signature used here: the selected submap row is a dark bar whose left
        end sits at the panel's left edge and which runs almost to the right
        screen border.  Rows are accepted only when their longest dark run is
        long enough and reaches the right margin; the strip right of the
        candidate edge must be panel-like (predominantly light), which rejects
        dark HUD scenes and dialogs that also contain long dark bars.

        Returns the native x of the panel edge, or None when no panel is
        detected (HUD frame, dialog overlay) - callers then skip the exclusion
        instead of using a stale fixed line.
        """
        v = cv2.cvtColor(np.array(im.convert("RGB")), cv2.COLOR_RGB2HSV)[:, :, 2]
        h_px, w_px = v.shape
        y_top, y_bot = self.py(self.SUBMAP_PANEL_BAND_REF[0]), self.py(self.SUBMAP_PANEL_BAND_REF[1])
        x_left = self.px(1280)
        min_run = self.px(560)
        right_margin = self.px(self.SUBMAP_PANEL_RIGHT_MARGIN_REF)
        if y_bot - y_top < 20 or w_px - x_left < 60:
            return None
        band = (v[y_top:y_bot, x_left:] < 80).astype(np.uint8)
        starts: list[int] = []
        for row in band:
            d = np.diff(np.concatenate(([0], row, [0])))
            s_idx = np.flatnonzero(d == 1)
            e_idx = np.flatnonzero(d == -1)
            if s_idx.size == 0:
                continue
            lens = e_idx - s_idx
            k = int(np.argmax(lens))
            if lens[k] >= min_run and x_left + int(e_idx[k]) >= w_px - right_margin:
                starts.append(x_left + int(s_idx[k]))
        need_rows = max(8, int(18 * self.sy))
        if len(starts) < need_rows:
            return None
        xs = np.asarray(starts)
        x_edge = int(np.median(xs))
        if x_edge < x_left or x_edge > w_px - self.px(120):
            return None
        # Cluster consistency: most accepted rows must agree on the edge.
        if int(xs[np.abs(xs - x_edge) <= self.px(12)].size) < need_rows:
            return None
        # The strip right of the edge must look like panel rows (light bg).
        strip = v[y_top:y_bot, min(w_px - 1, x_edge + self.px(20)): w_px - self.px(12)]
        if strip.size == 0 or float((strip > 170).mean()) < 0.40:
            return None
        return x_edge

    def _find_gold_quest_candidates(
        self,
        im: Image.Image,
        player_xy: tuple[float, float] | None = None,
    ) -> list[dict[str, Any]]:
        """Return gold quest-diamond candidates on the big map, nearest first.

        Each candidate is ``{"x", "y", "area", "dist"}``.  Blobs inside the
        minimap box and the right-side submap list panel are excluded so the mini
        quest marker and the panel's gold UI never win this race.
        """
        x1, y1, x2, y2 = self.box(180, 130, 1860, 1225)
        if x2 - x1 < 40 or y2 - y1 < 40:
            return []
        rgb = np.array(im.crop((x1, y1, x2, y2)).convert("RGB"))
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        mask = ((h >= 15) & (h <= 45) & (s >= 85) & (v >= 160)).astype(np.uint8)
        # Exclude the minimap area: its quest marker must never win this race.
        try:
            mx1, my1, mx2, my2 = obs_mod._scaled_roi(im, "minimap_box", (28, 42, 348, 362))
            m = 10
            mask[max(0, my1 - m - y1):max(0, my2 + m - y1), max(0, mx1 - m - x1):max(0, mx2 + m - x1)] = 0
        except Exception:
            pass
        # Exclude the right-side submap list panel (its gold chevrons/diamond
        # icons are UI, not the map quest marker).  The panel's left edge moves
        # with its content (~866 @720p expanded vs ~949 collapsed), so it
        # is detected per frame; when no panel is detected (HUD frame, dialog)
        # no exclusion is applied rather than a stale fixed line.
        panel_x = self._detect_submap_panel_left(im)
        if panel_x is not None:
            line = panel_x - self.px(16)
            pl = line - x1
            if 0 < pl < mask.shape[1]:
                mask[:, pl:] = 0
        num, labels, stats, cents = cv2.connectedComponentsWithStats(mask, connectivity=8)
        min_area = max(24, int(80 * self.sx * self.sy))
        max_side = int(60 * self.sx) + 8
        cands: list[dict[str, Any]] = []
        for i in range(1, num):
            area = int(stats[i, cv2.CC_STAT_AREA])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            if area < min_area or area > 4000:
                continue
            if bw > max_side or bh > max_side:
                continue
            cx = x1 + int(round(cents[i][0]))
            cy = y1 + int(round(cents[i][1]))
            dist = math.hypot(cx - player_xy[0], cy - player_xy[1]) if player_xy else float(area)
            cands.append({"x": cx, "y": cy, "area": area, "dist": dist})
        # Nearest to the player wins (largest area as tie-break / no-player fallback).
        cands.sort(key=lambda c: (c["dist"], -c["area"]))
        return cands

    def find_gold_quest_diamond(
        self,
        im: Image.Image,
        player_xy: tuple[float, float] | None = None,
    ) -> dict[str, Any]:
        """Find the golden quest-tracking diamond on the big map canvas.

        HSV gate (measured on Amphoreus 720p): H 15-45, S>=85, V>=160; among the
        surviving blobs we take the one nearest to the blue player arrow.  Blobs
        inside the minimap box and the right-side submap list panel are excluded.

        The diamond is drawn even when the quest lies on ANOTHER floor (faded), so
        clicking it + 前往 is inherently cross-floor capable.

        Returns ``{"found": bool, "x": int, "y": int, "area": int}``.
        """
        out: dict[str, Any] = {"found": False, "x": -1, "y": -1, "area": 0}
        cands = self._find_gold_quest_candidates(im, player_xy)
        if not cands:
            return out
        c = cands[0]
        out.update(found=True, x=c["x"], y=c["y"], area=c["area"])
        return out

    #: 「是否传送至附近？」confirm dialog ROI at 2560x1440 reference scale
    #: (measured at 720p: dialog text (636,350), 确认 (792,448), 取消 (513,447)).
    CONFIRM_DIALOG_REF_BOX = (900, 600, 2120, 1060)
    #: Fallback confirm-button coords (reference scale) when OCR misses the button row.
    CONFIRM_BTN_REF = (1584, 896)

    def _find_confirm_dialog(self, timeout_s: float = 3.0) -> dict[str, Any] | None:
        """Wait ≤`timeout_s` for the 是否传送至附近？ dialog; return its confirm button.

        Returns ``None`` when no dialog showed up (some quests teleport directly).
        """
        t0 = time.time()
        dlg = self.box(*self.CONFIRM_DIALOG_REF_BOX)
        while time.time() - t0 < timeout_s:
            im = self.grab_pil()
            items = self.ocr_region(im, dlg, scale=1.0)
            hit, _sc = self.find_best_ocr(items, ["是否传送至附近"], threshold=0.70)
            if hit is not None:
                # The dialog's confirm button reads 确认 (some variants 传送); NEVER 取消.
                btn, bsc = self.find_best_ocr(items, ["确认", "传送"], threshold=0.72)
                if btn is not None:
                    self.log(f"Confirm dialog found; clicking '{btn['text']}' (score={bsc}) at ({btn['cx']}, {btn['cy']})")
                    return btn
                self.log(f"Confirm dialog found but button OCR empty; using fallback ({self.CONFIRM_BTN_REF})")
                return {"text": "确认(fallback)", "cx": self.px(self.CONFIRM_BTN_REF[0]), "cy": self.py(self.CONFIRM_BTN_REF[1]), "score": 0.0}
            time.sleep(0.4)
        return None

    def teleport_via_quest_goto(self, timeout_s: float = 30.0) -> dict[str, Any]:
        """Teleport to the tracked quest via the map gold diamond (前往 flow).

        Verified cross-floor flow (720p coords):
          open map -> HSV gold diamond nearest player -> click -> right panel shows
          前往 (1177,646) + 停止追踪 (1027,647) -> click 前往 -> ≤3s
          是否传送至附近？ dialog -> click 确认 (792,448) -> landing ≤8s.

        If a clicked candidate opens a non-quest panel (PANEL_NOT_QUEST /
        PANEL_NO_GOTO_BUTTON / PANEL_IS_ANCHOR_NOT_QUEST), the panel is closed with
        Esc and the next nearest gold candidate is tried (≤3 candidates, ≤4 clicks).

        Edge diamonds: the FIRST click on a diamond
        near the map-canvas edge only re-centers the view — the diamond MOVES to
        the new centre (e.g. (880,126) -> (507,355) @720p) and no quest card
        opens.  Esc with no panel open closes the whole map, so instead the
        diamond is re-detected on the current frame and clicked at its NEW
        position; Esc is only pressed when no candidate is visible any more.

        Never silently succeeds: every failure carries an explicit ``reason``.
        Returns ``{"ok", "quest_xy", "target_floor", "confirmed", "landing", "reason"}``.
        """
        t_start = time.time()
        res: dict[str, Any] = {
            "ok": False,
            "quest_xy": None,
            "target_floor": None,
            "confirmed": False,
            "reason": "UNKNOWN",
        }
        deadline = t_start + max(10.0, float(timeout_s))
        # HUD frame before the map opens: bracket for the in-place landing check.
        pre_im = self.grab_pil()

        hdr = self.ensure_map_open()
        res["submap"] = hdr.get("submap_guess") or ""

        bgr = self.grab_bgr()
        player = self.detect_player_marker(bgr)
        res["player_xy"] = list(player) if player else None
        cands = self._find_gold_quest_candidates(self.grab_pil(), player_xy=player)
        if not cands:
            res["reason"] = "NO_GOLD_QUEST_DIAMOND"
            return res

        # Click candidates nearest-first (≤3 candidates, ≤4 clicks total).  A
        # gold candidate can be a wrong panel (a submap-list chevron, a
        # challenge icon, ...); on a non-quest panel press Esc to close it and
        # try the next candidate before failing.  EXCEPTION (edge diamonds,
        # near the canvas edge): the first click on a diamond near the canvas
        # edge only re-centers the view — the diamond MOVES to the new centre
        # and no card opens.  Esc with no panel open would close the whole
        # map, so instead re-detect the diamond on the current frame and
        # re-click it at its NEW position.
        goto = None
        panel = None
        clicks_left = 4
        for idx, cand in enumerate(cands[:3]):
            if clicks_left <= 0:
                break
            xy = (cand["x"], cand["y"])
            res["quest_xy"] = [xy[0], xy[1]]
            while True:
                self.log(
                    f"Gold quest diamond candidate #{idx + 1} at ({xy[0]}, {xy[1]}) "
                    f"area={cand['area']}; clicking it (click budget left: {clicks_left})"
                )
                self.click(xy[0], xy[1], post_ms=550)
                clicks_left -= 1
                panel = self._poll_quest_panel(max_s=2.5, interval_s=0.5)
                res["panel_titles"] = panel.get("titles") or []
                res["target_floor"] = parse_floor_from_texts(res["panel_titles"])
                goto = panel.get("goto_btn")
                if goto is not None:
                    break
                # Distinguish wrong-panel flavours for easier RCA.
                if panel.get("stop_btn") is not None:
                    res["reason"] = "PANEL_NO_GOTO_BUTTON"
                elif panel.get("teleport_btn") is not None:
                    res["reason"] = "PANEL_IS_ANCHOR_NOT_QUEST"
                else:
                    res["reason"] = "PANEL_NOT_QUEST"
                # The view may have re-centered (edge-diamond first click): the
                # diamond now sits somewhere else on the map canvas.  Re-detect
                # it (the player arrow is re-detected too — both moved with the
                # view) and re-click the NEW position instead of pressing Esc.
                re_player = self.detect_player_marker(self.grab_bgr())
                re_cands = self._find_gold_quest_candidates(self.grab_pil(), player_xy=re_player)
                moved = next(
                    (c for c in re_cands
                     if math.hypot(c["x"] - xy[0], c["y"] - xy[1]) > self.px(40)),
                    None,
                )
                if moved is not None and clicks_left > 0:
                    self.log(
                        f"View re-centered, no quest card: diamond moved to "
                        f"({moved['x']}, {moved['y']}); re-clicking it (no Esc)"
                    )
                    xy = (moved["x"], moved["y"])
                    res["quest_xy"] = [xy[0], xy[1]]
                    continue
                self.log(f"Wrong panel ({res['reason']}); pressing Esc to close and trying the next candidate")
                self.key("esc", hold_ms=80, post_ms=450)
                break
            if goto is not None:
                break

        if goto is None:
            # All candidates failed; res["reason"] holds the last flavour.
            return res

        self.log(f"Clicking 前往 at ({goto['cx']}, {goto['cy']}) (score={panel.get('goto_score')})")
        self.click(goto["cx"], goto["cy"], post_ms=650)

        confirm = self._find_confirm_dialog(timeout_s=3.0)
        if confirm is not None:
            res["confirmed"] = True
            self.click(confirm["cx"], confirm["cy"], post_ms=700)
        else:
            # No dialog: either the teleport fired directly or nothing happened;
            # the landing check below decides.
            self.log("No 是否传送至附近？ dialog within 3s; waiting for landing anyway")

        landing = self.wait_for_overworld_landing(timeout_s=min(8.0, max(2.0, deadline - time.time())))
        res["landing"] = landing
        res["elapsed_s"] = round(time.time() - t_start, 2)
        if landing.get("landed"):
            res["ok"] = True
            res["reason"] = "OK"
        elif not res["confirmed"]:
            res["reason"] = "CONFIRM_DIALOG_NOT_FOUND"
        else:
            res["reason"] = "LANDING_NOT_CONFIRMED"
        if not res["ok"]:
            in_place = self._in_place_confirmed(res.get("player_xy"), pre_im)
            if in_place:
                # Repeat teleport to the anchor we already stand on: position
                # barely moved (<5 px) and the landing window expired on an
                # unchanged scene — success-in-place, not a failure
                # (prevents false LANDING_NOT_CONFIRMED).
                res["ok"] = True
                res["reason"] = "OK_IN_PLACE"
                res["landing"]["in_place"] = in_place
        return res

    def detect_player_marker(self, bgr: np.ndarray) -> tuple[float, float] | None:
        """Locate the blue player arrow on the big map, if visible.

        Returns (x, y) in native pixels or None.  Used to rank anchors by distance.
        """
        x1, y1, x2, y2 = self.box(180, 130, 1860, 1225)
        canvas = bgr[y1:y2, x1:x2]
        if canvas.size == 0:
            return None
        hsv = cv2.cvtColor(canvas, cv2.COLOR_BGR2HSV)
        h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        # The player arrow is a saturated blue/cyan glyph (H ~ 95-115 in OpenCV).
        # The realm-anchor (界域锚点) icon shares this hue band but is a HOLLOW
        # ring whose centre collapses to near-white, so it must be rejected below.
        mask = ((h >= 88) & (h <= 122) & (s >= 90) & (v >= 120)).astype(np.uint8)
        # Exclude the HUD minimap area: on HUD frames (big map NOT open) the
        # crop contains the minimap, whose solid player arrow (95,102)@720p is
        # the most compact solid blue blob and wins the race (e.g.
        # player_xy=[95,102]).  Mirrors the gold-diamond detector's
        # minimap exclusion.
        try:
            probe = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            mx1, my1, mx2, my2 = obs_mod._scaled_roi(probe, "minimap_box", (28, 42, 348, 362))
            m = self.px(10)
            mask[max(0, my1 - m - y1):max(0, my2 + m - y1), max(0, mx1 - m - x1):max(0, mx2 + m - x1)] = 0
        except Exception:
            pass
        num, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
        best = None
        for i in range(1, num):
            area = int(stats[i, cv2.CC_STAT_AREA])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            if area < 12 or area > 900:
                continue
            if bw > 60 or bh > 60:
                continue
            # Solid vs hollow: the player arrow's centre is saturated blue, while
            # the anchor ring's centre stays white.  Sample the central ~50% of
            # the bounding box and reject a low median saturation (measured:
            # arrow ~203-211, anchor ~85-141).
            bx = int(stats[i, cv2.CC_STAT_LEFT])
            by = int(stats[i, cv2.CC_STAT_TOP])
            cw = max(2, int(bw * 0.5))
            ch = max(2, int(bh * 0.5))
            cx0 = max(0, bx + (bw - cw) // 2)
            cy0 = max(0, by + (bh - ch) // 2)
            cx1 = min(mask.shape[1], cx0 + cw)
            cy1 = min(mask.shape[0], cy0 + ch)
            core = s[cy0:cy1, cx0:cx1]
            if core.size == 0:
                continue
            if float(np.median(core)) < 175:
                continue
            cx = x1 + int(round(centroids[i][0]))
            cy = y1 + int(round(centroids[i][1]))
            # Prefer the most compact solid blob.
            score = area - 2 * (bw + bh)
            if best is None or score > best[0]:
                best = (score, cx, cy)
        return (best[1], best[2]) if best else None

    def teleport(
        self,
        anchor: str,
        planet: str | None = None,
        submap: str | None = None,
        floor: str | None = None,
        dry_run: bool = False,
        no_cache: bool = False,
        timeout_s: float = 55.0,
    ) -> dict[str, Any]:
        t_start = time.time()
        deadline = t_start + max(15.0, float(timeout_s))
        cache = {} if no_cache else load_cache()
        ckey = cache_key(planet, submap, anchor)
        cached_hint = cache.get(ckey)

        self.ensure_safe()
        hdr = self.ensure_map_open()

        if planet:
            self.switch_planet(planet)
        if submap:
            self.switch_submap(submap)

        # Floor handling
        floors = self.detect_floors(self.grab_pil())
        used_floor = floor or (cached_hint.get("floor") if cached_hint else None)
        tried_floors: set[str] = set()

        hit: dict[str, Any] | None = None
        used_pan = "center"

        if used_floor and floors:
            if self.select_floor(used_floor, floors):
                tried_floors.add(norm_text(used_floor))
                hit, used_pan = self.find_anchor_on_current_floor(anchor, cached_hint=cached_hint, deadline=deadline)

        if hit is None and time.time() < deadline:
            hit, used_pan = self.find_anchor_on_current_floor(anchor, cached_hint=cached_hint, deadline=deadline)

        # If still not found and map has multiple floors, sweep every remaining floor
        if hit is None and floors and not floor and time.time() < deadline:
            for fl in floors:
                if time.time() >= deadline:
                    break
                fl_name = fl["text"]
                if norm_text(fl_name) in tried_floors:
                    continue
                self.log(f"Sweeping remaining floor '{fl_name}'")
                self.click(fl["cx"], fl["cy"], post_ms=550)
                tried_floors.add(norm_text(fl_name))
                hit, used_pan = self.find_anchor_on_current_floor(anchor, cached_hint=None, deadline=deadline)
                if hit is not None:
                    used_floor = fl_name
                    break

        if hit is None:
            debug_path = ""
            try:
                bgr_fail = self.grab_bgr()
                cands_fail = self.detect_solid_white_anchors(bgr_fail)
                debug_path = self.save_debug_overlay(bgr_fail, cands_fail)
            except Exception:
                pass
            raise RuntimeError(
                f"ERR:ANCHOR_NOT_FOUND (planet={planet}, map={submap}, floor={floor}, anchor={anchor}, debug={debug_path})"
            )

        # Save lightweight hint cache (always OCR-verified on reuse)
        ax, ay = hit["anchor_xy"]
        cache[ckey] = {
            "planet": planet or "",
            "map": submap or "",
            "anchor": hit["title"],
            "floor": used_floor or "",
            "pan": used_pan,
            "rel_xy": [round(ax / float(self.sw), 4), round(ay / float(self.sh), 4)],
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            save_cache(cache)
        except Exception:
            pass

        tp_btn = hit["panel"]["teleport_btn"]
        tp_x = tp_btn["cx"] if tp_btn else self.px(2200)
        tp_y = tp_btn["cy"] if tp_btn else self.py(1295)

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "matched_title": hit["title"],
                "match_score": hit["score"],
                "anchor_xy": [ax, ay],
                "teleport_btn_xy": [tp_x, tp_y],
                "floor": used_floor or "",
                "pan": used_pan,
                "elapsed_s": round(time.time() - t_start, 2),
            }

        self.log(f"Verified anchor '{hit['title']}' (score={hit['score']}); clicking 传送 at ({tp_x}, {tp_y})")
        self.click(tp_x, tp_y, post_ms=700)
        landing = self.wait_for_overworld_landing(timeout_s=16.0)

        return {
            "ok": bool(landing.get("landed")),
            "planet": planet or "",
            "map": submap or "",
            "floor": used_floor or "",
            "anchor": hit["title"],
            "match_score": hit["score"],
            "pan": used_pan,
            "cached_used": cached_hint is not None,
            "landing": landing,
            "elapsed_s": round(time.time() - t_start, 2),
        }


def teleport_to_nearest_anchor(
    backend: str = "win32",
    floor: str | None = None,
    and_b=None,
    timeout_s: float = 40.0,
) -> dict[str, Any]:
    """Programmatic entry point: teleport to the nearest realm anchor.

    Args:
        backend:  ``"win32"`` (default) or ``"android_scrcpy"``.
        floor:    optional floor button text to switch to first (e.g. ``"-1层"``).
        and_b:    injected ``backends.android_scrcpy`` module (optional, for tests).
        timeout_s: max seconds spent hunting for the anchor.

    Returns:
        ``{"ok": bool, "anchor": str|None, "floor": str, "landing": {...}}``
    """
    try:
        with TeleportRunner(backend=backend, io=make_backend(backend, and_b) if backend == "android_scrcpy" else None) as runner:
            return runner.teleport_to_nearest_anchor(floor=floor, timeout_s=timeout_s)
    except Exception as exc:
        return {"ok": False, "anchor": None, "floor": floor or "", "reason": f"EXC:{exc}"}


def teleport_via_quest_goto(
    backend: str = "win32",
    and_b=None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Programmatic entry point: teleport to the tracked quest via map 前往 flow.

    Cross-floor capable: the gold diamond is clicked on whatever floor page the map
    currently shows, and 前往 teleports to the quest's real location.

    Args:
        backend:  ``"win32"`` (default) or ``"android_scrcpy"``.
        and_b:    injected ``backends.android_scrcpy`` module (optional, for tests).
        timeout_s: overall budget; landing verification itself is capped at ≤8s.

    Returns:
        ``{"ok": bool, "quest_xy": [x, y]|None, "target_floor": str|None,
          "confirmed": bool, "landing": {...}, "reason": str}``
    """
    try:
        with TeleportRunner(backend=backend, io=make_backend(backend, and_b) if backend == "android_scrcpy" else None) as runner:
            return runner.teleport_via_quest_goto(timeout_s=timeout_s)
    except Exception as exc:
        return {
            "ok": False,
            "quest_xy": None,
            "target_floor": None,
            "confirmed": False,
            "reason": f"EXC:{exc}",
        }


def main() -> int:
    ap = argparse.ArgumentParser(description="Universal OCR + vision-verified map teleporter for HSR.")
    ap.add_argument("--planet", "-p", type=str, default=None, help="Target planet (e.g. 二相乐园, 匹诺康尼, 仙舟「罗浮」)")
    ap.add_argument("--map", "-m", dest="submap", type=str, default=None, help="Target submap (e.g. 点星船, 禁闭舱段)")
    ap.add_argument("--floor", "-f", type=str, default=None, help="Target floor button text (e.g. 2层, 1层)")
    ap.add_argument("--anchor", "-a", type=str, default=None, help="Target Space Anchor name (e.g. 神的甜品店)")
    ap.add_argument("--dry-run", action="store_true", help="Locate & verify anchor via OCR without clicking Teleport")
    ap.add_argument("--no-cache", action="store_true", help="Ignore local teleport_cache.json hints")
    ap.add_argument("--timeout", type=float, default=55.0, help="Max total search seconds before failing fast (default: 55)")
    ap.add_argument("--list-anchors", action="store_true", help="Scan & print visible Space Anchors on current map")
    ap.add_argument("--nearest-anchor", action="store_true", help="Teleport to the nearest realm anchor on the current map")
    ap.add_argument("--quest-goto", action="store_true", help="Teleport to the tracked quest via map gold diamond 前往 flow")
    ap.add_argument("--backend", type=str, default="win32", choices=["win32", "android_scrcpy"],
                    help="Capture/input backend (default: win32)")
    ap.add_argument("--offline-image", type=str, default=None, help="Run offline anchor/header/floor detection on a screenshot (canary test)")
    ap.add_argument("--verbose", "-v", action="store_true", help="Print detailed progress logs to stderr")
    args = ap.parse_args()

    if not args.list_anchors and not args.anchor and not args.offline_image and not args.nearest_anchor and not args.quest_goto:
        ap.error("Either --anchor, --list-anchors, --nearest-anchor, --quest-goto, or --offline-image is required.")

    try:
        if args.offline_image:
            raw_bytes = np.fromfile(args.offline_image, dtype=np.uint8)
            bgr = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR) if raw_bytes.size else None
            if bgr is None:
                raise RuntimeError(f"ERR:CANNOT_READ_IMAGE:{args.offline_image}")
            with TeleportRunner(verbose=args.verbose, offline_bgr=bgr) as runner:
                im = runner.grab_pil()
                hdr = runner.read_map_header(im)
                floors = runner.detect_floors(im)
                cands = runner.detect_solid_white_anchors(bgr)
                dbg = runner.save_debug_overlay(bgr, cands)
                res = {
                    "ok": True,
                    "offline": True,
                    "image": args.offline_image,
                    "size": [runner.sw, runner.sh],
                    "header": hdr["tl_texts"],
                    "floors": [f["text"] for f in floors],
                    "candidates_count": len(cands),
                    "candidates": cands[:15],
                    "player_marker": runner.detect_player_marker(bgr),
                    "debug_overlay": dbg,
                }
        elif args.quest_goto:
            res = teleport_via_quest_goto(backend=args.backend)
        elif args.nearest_anchor:
            res = teleport_to_nearest_anchor(backend=args.backend, floor=args.floor)
        else:
            with TeleportRunner(verbose=args.verbose, backend=args.backend) as runner:
                if args.list_anchors:
                    res = runner.list_visible_anchors()
                else:
                    res = runner.teleport(
                        anchor=args.anchor,
                        planet=args.planet,
                        submap=args.submap,
                        floor=args.floor,
                        dry_run=args.dry_run,
                        no_cache=args.no_cache,
                        timeout_s=args.timeout,
                    )
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
