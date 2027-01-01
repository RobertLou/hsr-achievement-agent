"""Unified 16:9 coordinate scaling, windowed-client mapping, and hard safety guardrails.

All legacy scripts were authored in 2560x1440 (16:9) reference space.
This module maps reference coordinates cleanly to ANY 16:9 resolution
(1280x720, 1920x1080, 2560x1440, 3840x2160) in both fullscreen and windowed mode,
centralizes UI layout coordinates (config/ui_layout.json), and provides:
  - Hard text blocklist to prevent accidental spending/claiming/salvaging
  - Global physical Kill Switch (F12 key or mouse slammed into top-left corner 0,0)
"""
from __future__ import annotations

import difflib
import json
import os
import pathlib
import re
import sys
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
TOOLS_DIR = SCRIPT_DIR / "tools"
UI_LAYOUT_PATH = ROOT_DIR / "config" / "ui_layout.json"
ANDROID_UI_LAYOUT_PATH = ROOT_DIR / "config" / "ui_layout_android_gamepad.json"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

REF_W = 2560
REF_H = 1440
VK_F12 = 0x7B

DEFAULT_HARD_BLOCK_TEXTS = (
    "一键领取",
    "领取全部",
    "领取沉浸",
    "沉浸奖励",
    "后备开拓力",
    "补充开拓力",
    "使用燃料",
    "星琼兑换",
    "兑换星琼",
    "跃迁10次",
    "跃迁1次",
    "消耗星琼",
    "遗器分解",
    "光锥分解",
    "光锥叠影",
    "古老梦华",
)

_LAYOUT_CACHE: dict[str, dict[str, Any]] = {}


class KillSwitchError(RuntimeError):
    """Raised immediately when the user triggers the global F12 or top-left corner kill switch."""


def get_active_layout_path() -> pathlib.Path:
    """Return layout JSON path for the active backend (default PC ui_layout.json)."""
    try:
        import config_loader

        if config_loader.get_backend() == "android_scrcpy" and ANDROID_UI_LAYOUT_PATH.exists():
            return ANDROID_UI_LAYOUT_PATH
    except Exception:
        pass
    return UI_LAYOUT_PATH


def load_ui_layout(force_path: pathlib.Path | None = None) -> dict[str, Any]:
    path = force_path if force_path is not None else get_active_layout_path()
    key = str(path)
    if key not in _LAYOUT_CACHE:
        if path.exists():
            try:
                _LAYOUT_CACHE[key] = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                _LAYOUT_CACHE[key] = {}
        else:
            _LAYOUT_CACHE[key] = {}
    return _LAYOUT_CACHE[key]


def get_hard_block_texts() -> tuple[str, ...]:
    layout = load_ui_layout()
    items = layout.get("safety_hard_block_texts")
    if isinstance(items, list) and items:
        return tuple(str(x) for x in items if str(x).strip())
    return DEFAULT_HARD_BLOCK_TEXTS


def is_blocked_text(text: str, explicit_keywords: list[str] | tuple[str, ...] | None = None) -> tuple[bool, str | None]:
    """Return (blocked, matched_term) if text matches a hard safety redline.

    Even if a caller uses broad keywords, dangerous buttons (claim all rewards,
    immersion rewards, fuel/reserve power, warp/gacha, salvage) are blocked unless
    the exact forbidden term was explicitly requested verbatim.
    """
    t = str(text or "").strip()
    if not t:
        return False, None
    kws = [str(k) for k in (explicit_keywords or [])]
    for blk in get_hard_block_texts():
        if blk in t and not any(blk in kw for kw in kws):
            return True, blk
    return False, None


def get_ui_point(name: str, default: tuple[int, int] | None = None) -> tuple[int, int]:
    pts = load_ui_layout().get("points") or {}
    val = pts.get(name)
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        return int(val[0]), int(val[1])
    if default is not None:
        return default
    raise KeyError(f"Unknown UI point: {name}")


def get_ui_roi(name: str, default: tuple[int, int, int, int] | None = None) -> tuple[int, int, int, int]:
    rois = load_ui_layout().get("rois") or {}
    val = rois.get(name)
    if isinstance(val, (list, tuple)) and len(val) >= 4:
        return int(val[0]), int(val[1]), int(val[2]), int(val[3])
    if default is not None:
        return default
    raise KeyError(f"Unknown UI ROI: {name}")


def get_game_rect() -> tuple[int, int, int, int]:
    """Return (left, top, width, height) of the active HSR game client area."""
    try:
        import config_loader

        if config_loader.get_backend() == "android_scrcpy":
            spec = config_loader.get_android_display_spec()
            m = re.fullmatch(r"\s*(\d+)x(\d+)/(\d+)\s*", spec)
            if m:
                return 0, 0, int(m.group(1)), int(m.group(2))
            return 0, 0, 1280, 720
    except Exception:
        pass
    if sys.platform != "win32":
        return 0, 0, REF_W, REF_H
    from win_capture import get_hsr_client_rect

    return get_hsr_client_rect()


def check_aspect_16_9(width: int, height: int, tol: float = 0.03) -> tuple[bool, float]:
    if height <= 0:
        return False, 0.0
    ratio = width / float(height)
    target = 16.0 / 9.0
    return abs(ratio - target) <= tol, round(ratio, 4)


def ref_to_client(rx: float, ry: float, width: int, height: int) -> tuple[int, int]:
    """Scale 2560x1440 reference pixel coordinates to game-client pixel coordinates."""
    cx = int(round(rx * width / float(REF_W)))
    cy = int(round(ry * height / float(REF_H)))
    return max(0, min(width - 1, cx)), max(0, min(height - 1, cy))


def ref_to_screen(
    rx: float,
    ry: float,
    rect: tuple[int, int, int, int] | None = None,
) -> tuple[int, int]:
    """Scale 2560x1440 reference pixel coordinates to physical desktop screen coordinates."""
    gx, gy, gw, gh = rect if rect is not None else get_game_rect()
    cx, cy = ref_to_client(rx, ry, gw, gh)
    return gx + cx, gy + cy


def client_to_ref(cx: float, cy: float, width: int, height: int) -> tuple[int, int]:
    """Convert game-client pixel coordinates back into 2560x1440 reference space."""
    if width <= 0 or height <= 0:
        return int(round(cx)), int(round(cy))
    return int(round(cx * REF_W / float(width))), int(round(cy * REF_H / float(height)))


def ref_box_to_client(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    """Scale a (x1, y1, x2, y2) reference box into game-client pixel bounds."""
    cx1 = max(0, min(width - 1, int(round(x1 * width / float(REF_W)))))
    cy1 = max(0, min(height - 1, int(round(y1 * height / float(REF_H)))))
    cx2 = max(cx1 + 1, min(width, int(round(x2 * width / float(REF_W)))))
    cy2 = max(cy1 + 1, min(height, int(round(y2 * height / float(REF_H)))))
    return cx1, cy1, cx2, cy2


def check_kill_switch(check_corner: bool = True) -> None:
    """Abort immediately if F12 is pressed or cursor is slammed into top-left corner (0..4, 0..4)."""
    if sys.platform != "win32":
        return
    if os.environ.get("HSR_DISABLE_KILL_SWITCH") == "1":
        return
    from win_capture import get_cursor_pos, is_vk_down

    if is_vk_down(VK_F12):
        raise KillSwitchError("ERR:KILL_SWITCH_TRIGGERED:F12_PRESSED")
    if check_corner and os.environ.get("HSR_DISABLE_CORNER_FAILSAFE") != "1":
        cx, cy = get_cursor_pos()
        if 0 <= cx <= 4 and 0 <= cy <= 4:
            raise KillSwitchError(f"ERR:KILL_SWITCH_TRIGGERED:TOP_LEFT_CORNER({cx},{cy})")


# ---------------------------------------------------------------------------
# Pure-stdlib UI text matching & counter parsing helpers (shared across tools
# and runnable in zero-dependency CI environments such as ubuntu-latest).
# ---------------------------------------------------------------------------
_STRIP_RE = re.compile(r"[\s·•・\-—_「」『』《》【】\[\]()（）<>.,，。!！?？:：'\"`~～™]+")
_ORDINAL_RE = re.compile(r"(其[一二三四五六七八九十]|[一二三四五六七八九十]层|\d+|东|西|南|北|上|下|中)")


def norm_text(s: str) -> str:
    return _STRIP_RE.sub("", s or "").lower()


def has_ordinal_conflict(a: str, b: str) -> bool:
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
    if has_ordinal_conflict(a, b):
        # Never confuse 阴寒狱·其一 with 阴寒狱·其二 or 1层 with 2层
        return min(0.42, difflib.SequenceMatcher(None, a, b).ratio() * 0.5)
    if b in a:
        return max(0.86, min(0.99, len(b) / max(1, len(a)) + 0.35))
    if a in b and len(a) >= max(2, len(b) - 1):
        return 0.85
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    if len(a) > len(b) >= 2:
        best_win = 0.0
        for i in range(0, len(a) - len(b) + 1):
            sub = a[i : i + len(b)]
            r = difflib.SequenceMatcher(None, sub, b).ratio()
            if r > best_win:
                best_win = r
        ratio = max(ratio, best_win)
    return round(ratio, 3)


def parse_indoor_chest_counter(header: list[str], controls: list[str]) -> tuple[int, int] | None:
    """Only accept one explicit fraction in the navigation header of a 3D map."""
    if "导航" not in header or "返回" not in controls or not any(t.endswith("规则说明") for t in controls):
        return None
    fractions = [m for t in header if (m := re.fullmatch(r"(\d{1,3})\s*[/／]\s*(\d{1,3})", t))]
    if len(fractions) != 1:
        return None
    current, total = map(int, fractions[0].groups())
    if 0 <= current <= total and total > 0:
        return current, total
    return None


def parse_chest_counter_tokens(raw_texts: list[str]) -> tuple[int, int] | None:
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
