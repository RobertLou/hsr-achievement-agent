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

import nav_ctrl
import observe as obs_mod
from win_capture import FastScreenGrabber, get_foreground_title, is_hsr_foreground

CACHE_PATH = os.path.join(ROOT_DIR, "cache", "teleport_cache.json")
ANCHOR_TPL_PATH = os.path.join(ROOT_DIR, "assets", "templates", "anchor_tpl.png")
DEBUG_IMG_PATH = os.path.join(ROOT_DIR, "cache", "observe", "teleport_debug.jpg")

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

# Punctuation/noise stripped during fuzzy Chinese/English OCR comparison
_STRIP_RE = re.compile(r"[\s·•・\-—_「」『』《》【】\[\]()（）<>.,，。!！?？:：'\"`~～™]+")


def norm_text(s: str) -> str:
    return _STRIP_RE.sub("", s or "").lower()


_ORDINAL_RE = re.compile(r"(其[一二三四五六七八九十]|[一二三四五六七八九十]层|\d+|东|西|南|北|上|下|中)")


def _has_ordinal_conflict(a: str, b: str) -> bool:
    """Return True if both strings carry distinct trailing/distinguishing ordinal tokens (e.g. 其一 vs 其二)."""
    oa = _ORDINAL_RE.findall(a)
    ob = _ORDINAL_RE.findall(b)
    if oa and ob and oa[-1] != ob[-1]:
        return True
    return False


def text_match_score(observed: str, target: str) -> float:
    """Return similarity score in [0.0, 1.0]; >= 0.72 is treated as a strong match."""
    a = norm_text(observed)
    b = norm_text(target)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if _has_ordinal_conflict(a, b):
        # Never confuse 阴寒狱·其一 with 阴寒狱·其二 or 1层 with 2层
        return min(0.42, difflib.SequenceMatcher(None, a, b).ratio() * 0.5)
    if b in a:
        # Reward exact substring match, slightly penalize long noisy containers
        return max(0.86, min(0.99, len(b) / max(1, len(a)) + 0.35))
    if a in b and len(a) >= max(2, len(b) - 1):
        return 0.85
    # SequenceMatcher handles 1-char OCR confusion (e.g. 阀/阁, 甜/恬)
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    # Bonus if sliding window of target length inside observed matches well
    if len(a) > len(b) >= 2:
        best_win = 0.0
        for i in range(0, len(a) - len(b) + 1):
            sub = a[i : i + len(b)]
            r = difflib.SequenceMatcher(None, sub, b).ratio()
            if r > best_win:
                best_win = r
        ratio = max(ratio, best_win)
    return round(ratio, 3)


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


class TeleportRunner:
    """Universal OCR + visual-anchor verified map teleporter."""

    def __init__(self, verbose: bool = False, offline_bgr: np.ndarray | None = None):
        self.verbose = verbose
        self.offline_bgr = offline_bgr
        if offline_bgr is not None:
            self.grabber = None
            self.sh, self.sw = offline_bgr.shape[:2]
        else:
            self.grabber = FastScreenGrabber()
            self.sw, self.sh = self.grabber.w, self.grabber.h
        self.sx = self.sw / 2560.0
        self.sy = self.sh / 1440.0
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
        if self.grabber:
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
        nav_ctrl.ensure_can_control()

    def grab_bgr(self) -> np.ndarray:
        if self.offline_bgr is not None:
            return self.offline_bgr.copy()
        if not is_hsr_foreground():
            raise nav_ctrl.NavError(f"ERR:NOT_FOREGROUND:{get_foreground_title()}")
        return self.grabber.grab()

    def grab_pil(self) -> Image.Image:
        bgr = self.grab_bgr()
        return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))

    def key(self, combo: str, hold_ms: int = 80, post_ms: int = 350):
        self.ensure_safe()
        nav_ctrl.key_hold(combo, hold_ms)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def _to_screen(self, x: int, y: int) -> tuple[int, int]:
        ox = self.grabber.x if self.grabber is not None else 0
        oy = self.grabber.y if self.grabber is not None else 0
        return ox + int(x), oy + int(y)

    def click(self, x: int, y: int, post_ms: int = 400):
        self.ensure_safe()
        sx, sy = self._to_screen(x, y)
        nav_ctrl.click_at(sx, sy, btn="left", hold_ms=65, ref_coords=False)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def drag(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 320, post_ms: int = 300):
        self.ensure_safe()
        sx1, sy1 = self._to_screen(x1, y1)
        sx2, sy2 = self._to_screen(x2, y2)
        nav_ctrl.drag_mouse(sx1, sy1, sx2, sy2, dur_ms=dur_ms, ref_coords=False)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    def scroll_at(self, x: int, y: int, delta: int, repeats: int = 1, gap_ms: int = 70, post_ms: int = 280):
        self.ensure_safe()
        sx, sy = self._to_screen(x, y)
        nav_ctrl.move_to(sx, sy, ref_coords=False)
        time.sleep(0.05)
        for _ in range(max(1, repeats)):
            self.ensure_safe()
            nav_ctrl.scroll_wheel(int(delta))
            time.sleep(gap_ms / 1000.0)
        if post_ms > 0:
            time.sleep(post_ms / 1000.0)

    # --- OCR Primitives ---

    def ocr_region(
        self,
        im: Image.Image,
        region: tuple[int, int, int, int] | None = None,
        scale: float = 1.0,
        min_conf: float = 0.40,
    ) -> list[dict[str, Any]]:
        """Run RapidOCR on region (native px) and return list of {text, cx, cy, x1, y1, x2, y2, conf}."""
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
        if scale != 1.0:
            nw = max(32, int(round(w * scale)))
            nh = max(32, int(round(h * scale)))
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
                return self.read_map_header(self.grab_pil())

            if self.is_overworld(im):
                self.log(f"Overworld detected, pressing M (attempt {attempt + 1})")
                self.key("m", hold_ms=80, post_ms=950)
            else:
                # Might be a sub-menu or dialog; try M directly first, then Esc
                self.log(f"Unknown UI state, pressing {'m' if attempt == 0 else 'esc'} (attempt {attempt + 1})")
                self.key("m" if attempt == 0 else "esc", hold_ms=80, post_ms=700)

        im = self.grab_pil()
        hdr = self.read_map_header(im)
        if not hdr["is_map"] and not hdr["is_starmap"]:
            raise RuntimeError(f"ERR:CANNOT_OPEN_MAP (tl={hdr['tl_texts']}, tr={hdr['tr_texts']})")
        return hdr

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
            items = self.ocr_region(im, self.box(10, 120, 2540, 1340), scale=0.75)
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

    def switch_submap(self, submap: str) -> bool:
        im = self.grab_pil()
        hdr = self.read_map_header(im)
        for t in hdr["tl_texts"]:
            if text_match_score(t, submap) >= 0.78:
                self.log(f"Already on target submap '{submap}' (header={t!r})")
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
                hdr_after = self.read_map_header(self.grab_pil())
                self.log(f"Header after submap click: {hdr_after['tl_texts']}")
                return True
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

    def select_floor(self, floor_name: str, floors: list[dict[str, Any]] | None = None) -> bool:
        if floors is None:
            floors = self.detect_floors(self.grab_pil())
        if not floors:
            return False
        hit, sc = self.find_best_ocr(floors, floor_name, threshold=0.65)
        if hit is not None:
            self.log(f"Switching floor to '{hit['text']}' (score={sc}) at ({hit['cx']}, {hit['cy']})")
            self.click(hit["cx"], hit["cy"], post_ms=550)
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
        title_texts = [x["text"] for x in title_items]
        is_anchor_type = any("界域锚点" in t or "锚点" in t for t in title_texts)
        return {
            "titles": title_texts,
            "is_anchor": is_anchor_type,
            "teleport_btn": tp_btn,
            "teleport_score": tp_sc,
            "btn_texts": [x["text"] for x in btn_items],
        }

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
    ap.add_argument("--offline-image", type=str, default=None, help="Run offline anchor/header/floor detection on a screenshot (canary test)")
    ap.add_argument("--verbose", "-v", action="store_true", help="Print detailed progress logs to stderr")
    args = ap.parse_args()

    if not args.list_anchors and not args.anchor and not args.offline_image:
        ap.error("Either --anchor, --list-anchors, or --offline-image is required.")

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
                    "debug_overlay": dbg,
                }
        else:
            with TeleportRunner(verbose=args.verbose) as runner:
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
