"""Unified 16:9 coordinate scaling, windowed-client mapping, and hard safety guardrails.

All legacy scripts were authored in 2560x1440 (16:9) reference space.
This module maps reference coordinates cleanly to ANY 16:9 resolution
(1280x720, 1920x1080, 2560x1440, 3840x2160) in both fullscreen and windowed mode,
centralizes UI layout coordinates (config/ui_layout.json), and provides:
  - Hard text blocklist to prevent accidental spending/claiming/salvaging
  - Global physical Kill Switch (F12 key or mouse slammed into top-left corner 0,0)
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
TOOLS_DIR = SCRIPT_DIR / "tools"
UI_LAYOUT_PATH = ROOT_DIR / "config" / "ui_layout.json"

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

_LAYOUT_CACHE: dict[str, Any] | None = None


class KillSwitchError(RuntimeError):
    """Raised immediately when the user triggers the global F12 or top-left corner kill switch."""


def load_ui_layout() -> dict[str, Any]:
    global _LAYOUT_CACHE
    if _LAYOUT_CACHE is None:
        if UI_LAYOUT_PATH.exists():
            try:
                _LAYOUT_CACHE = json.loads(UI_LAYOUT_PATH.read_text(encoding="utf-8"))
            except Exception:
                _LAYOUT_CACHE = {}
        else:
            _LAYOUT_CACHE = {}
    return _LAYOUT_CACHE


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
