"""
Fast game-state observer for Honkai: Star Rail (2560x1440).
Captures screen (or reads --image), estimates minimap player arrow heading,
detects F interact prompt (+ optional local RapidOCR of F prompt text),
estimates minimap displacement since last live check (stuck detection),
and outputs a compact dual-view composite image (~40-50 KB by default).

Usage:
  python scripts/observe.py --json                  # JSON-only (no image saved; fastest, zero context bloat)
  python scripts/observe.py --json --ocr            # JSON-only + force OCR on F-prompt ROI
  python scripts/observe.py                         # Compact 1046x450 q=60 composite (~45 KB) + JSON
  python scripts/observe.py --save --json           # Compact composite + JSON
  python scripts/observe.py --hq                    # High-res 1648x720 q=85 composite (when reading tiny UI)
  python scripts/observe.py --image path.png --json # Offline test on an existing screenshot
"""
import argparse
import ctypes
import json
import math
import os
import sys
import time
from PIL import Image, ImageDraw, ImageFont, ImageGrab

try:
    import cv2
    import numpy as np
except Exception:
    cv2 = None
    np = None

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import config_loader  # noqa: E402
import ui_coords  # noqa: E402

F_TEMPLATE_PATH = os.path.join(SCRIPT_DIR, "f_template.json")
ANDROID_F_TEMPLATE_PATH = os.path.join(SCRIPT_DIR, "f_template_android_a.json")
DEFAULT_OUT = os.path.join(ROOT_DIR, "cache", "observe", "latest.jpg")
ACH_CAPTURE_DIR = os.path.join(ROOT_DIR, "cache", "observe", "achievements")
LAST_MINIMAP_PATH = os.path.join(ROOT_DIR, "cache", "observe", ".last_minimap.npz")


def _is_android() -> bool:
    return config_loader.get_backend() == "android_scrcpy"


def _active_f_template_path() -> str:
    if _is_android() and os.path.exists(ANDROID_F_TEMPLATE_PATH):
        return ANDROID_F_TEMPLATE_PATH
    return F_TEMPLATE_PATH


def _scaled_roi(im: Image.Image, roi_name: str, pc_default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    w, h = im.size
    if _is_android():
        layout = ui_coords.load_ui_layout()
        ref = layout.get("reference_resolution") or [1280, 720]
        rw, rh = float(ref[0]), float(ref[1])
        rois = layout.get("rois") or {}
        raw = rois.get(roi_name)
        if isinstance(raw, (list, tuple)) and len(raw) >= 4:
            x1, y1, x2, y2 = float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3])
            return (
                int(round(x1 * w / rw)),
                int(round(y1 * h / rh)),
                int(round(x2 * w / rw)),
                int(round(y2 * h / rh)),
            )
    x1, y1, x2, y2 = pc_default
    return (
        int(round(x1 * w / 2560.0)),
        int(round(y1 * h / 1440.0)),
        int(round(x2 * w / 2560.0)),
        int(round(y2 * h / 1440.0)),
    )

try:
    ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass


def get_foreground_title() -> str:
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def is_process_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def cardinal_ascii(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((deg + 22.5) // 45) % 8]


def cardinal_from_deg(deg: float) -> str:
    dirs = ["N(北)", "NE(东北)", "E(东)", "SE(东南)", "S(南)", "SW(西南)", "W(西)", "NW(西北)"]
    return dirs[int((deg + 22.5) // 45) % 8]


def _make_chevron(deg: float, size: int = 33) -> list[int]:
    im = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(im)
    cx = cy = size / 2.0
    poly = [(0.0, -11.0), (8.5, 8.5), (0.0, 4.2), (-8.5, 8.5)]
    rad = math.radians(deg)
    ca, sa = math.cos(rad), math.sin(rad)
    rot = [(cx + x * ca - y * sa, cy + x * sa + y * ca) for (x, y) in poly]
    d.polygon(rot, fill=1)
    return list(im.get_flattened_data())


_CHEVRON_TEMPLATES = None
_RAPID_OCR = None


def detect_minimap_heading(im: Image.Image) -> tuple[float, float]:
    """Return (heading_deg, iou) for player chevron (0=N, 90=E, 180=S, 270=W).
    Uses center-connected-component filtering so nearby blue anchor/map icons cannot corrupt the mask.
    """
    global _CHEVRON_TEMPLATES
    if _CHEVRON_TEMPLATES is None:
        _CHEVRON_TEMPLATES = [(deg, _make_chevron(deg, 33)) for deg in range(0, 360, 3)]

    w, h = im.size
    mx1, my1, mx2, my2 = _scaled_roi(im, "minimap_box", (28, 42, 348, 362))
    cx0, cy0 = (mx1 + mx2) / 2.0, (my1 + my2) / 2.0
    half = 16.5 * w / 1920.0
    crop = im.crop((cx0 - half, cy0 - half, cx0 + half, cy0 + half)).resize((33, 33), Image.BILINEAR)
    raw = [1 if (b > 190 and g > 140 and r < 100 and (b - r) > 100) else 0 for (r, g, b) in crop.get_flattened_data()]
    if sum(raw) < 30:
        return -1.0, 0.0

    # Keep only the 8-connected blue component touching the center 7x7 core (x,y in 13..19)
    obs = [0] * (33 * 33)
    stack = []
    for yy in range(13, 20):
        row_off = yy * 33
        for xx in range(13, 20):
            idx = row_off + xx
            if raw[idx] and not obs[idx]:
                obs[idx] = 1
                stack.append((xx, yy))
    while stack:
        x, y = stack.pop()
        for ny in (y - 1, y, y + 1):
            if 0 <= ny < 33:
                row_off = ny * 33
                for nx in (x - 1, x, x + 1):
                    if 0 <= nx < 33:
                        idx = row_off + nx
                        if raw[idx] and not obs[idx]:
                            obs[idx] = 1
                            stack.append((nx, ny))

    obs_sum = sum(obs)
    if obs_sum < 30:
        obs = raw
        obs_sum = sum(obs)

    best_deg, best_iou = 0, -1.0
    for deg, tpl in _CHEVRON_TEMPLATES:
        inter = 0
        tpl_sum = 0
        for a, b in zip(obs, tpl):
            if b:
                tpl_sum += 1
                if a:
                    inter += 1
        union = obs_sum + tpl_sum - inter
        iou = inter / max(1, union)
        if iou > best_iou:
            best_iou = iou
            best_deg = deg
    return float(best_deg), round(best_iou, 3)


def detect_minimap_camera(im: Image.Image) -> tuple[float, float]:
    """Return (camera_deg, snr) from the minimap's 90-deg pale-cyan camera view cone (r=24..74px @ 2560x1440).
    Unlike the player chevron, the camera cone rotates instantaneously on mouse movement without pressing W
    and is immune to small icons or wall collisions.
    """
    if np is None:
        return -1.0, 0.0
    w, h = im.size
    sx, sy = w / 2560.0, h / 1440.0
    mx1, my1, mx2, my2 = _scaled_roi(im, "minimap_box", (28, 42, 348, 362))
    cx, cy = (mx1 + mx2) / 2.0, (my1 + my2) / 2.0
    r_in = max(8.0, 24.0 * sx)
    r_out = max(24.0, 74.0 * sx)
    x0 = max(0, int(cx - r_out - 2))
    y0 = max(0, int(cy - r_out - 2))
    x1 = min(w, int(cx + r_out + 2))
    y1 = min(h, int(cy + r_out + 2))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return -1.0, 0.0

    patch = np.array(im.crop((x0, y0, x1, y1)), dtype=np.float32)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    dx = xx - cx
    dy = yy - cy
    rr = np.hypot(dx, dy)
    mask_ann = (rr >= r_in) & (rr <= r_out)
    if not mask_ann.any():
        return -1.0, 0.0

    ang = (np.degrees(np.arctan2(dx, -dy)) + 360.0) % 360.0
    R, G, B = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    # Translucent pale-cyan camera cone has moderate (B - R) in (8, 72];
    # reject saturated solid-blue Space Anchor / map icons where (B - R) > 72!
    diff_br = B - R
    cyan = np.clip(diff_br, 0.0, 45.0) * ((B > 90.0) & (G > 80.0) & (diff_br > 8.0) & (diff_br <= 72.0))

    bin_idx = np.clip((ang[mask_ann] // 10.0).astype(np.int32), 0, 35)
    vals = cyan[mask_ann]
    sums = np.bincount(bin_idx, weights=vals, minlength=36)
    cnts = np.bincount(bin_idx, minlength=36)
    bins = np.where(cnts > 0, sums / np.maximum(1, cnts), 0.0)

    # 90-degree (9-bin) circular MEDIAN peak search: immune to narrow 1-2 bin icon spikes!
    scores = [float(np.median([bins[(b + k) % 36] for k in range(-4, 5)])) for b in range(36)]
    best_b = int(np.argmax(scores))
    bg_med = float(np.median(bins))
    snr = round(scores[best_b] - bg_med, 2)
    if snr < 4.0:
        return -1.0, snr

    best_center = (best_b + 0.5) * 10.0
    ang_ann = ang[mask_ann]
    diff = ((ang_ann - best_center + 540.0) % 360.0) - 180.0
    w_cone = np.clip(vals - bg_med, 0.0, None) * (np.abs(diff) <= 50.0)
    rad = np.radians(ang_ann)
    sx_c = float((w_cone * np.sin(rad)).sum())
    sy_c = float((w_cone * np.cos(rad)).sum())
    if abs(sx_c) + abs(sy_c) < 1e-3:
        return -1.0, 0.0
    cam_deg = round((math.degrees(math.atan2(sx_c, sy_c)) + 360.0) % 360.0, 1)
    return cam_deg, snr


def stable_minimap_camera(read_once, tries: int = 3, tol_deg: float = 15.0, settle_s: float = 0.12) -> tuple[float, float]:
    """Read the camera view cone until two consecutive frames agree within `tol_deg`.

    `read_once()` must return ``(camera_deg, snr)``.  A single-frame read can jump
    when the cone is occluded mid-turn (e.g. 182→31→184), which made closed-loop
    steering circle forever — a frame is only accepted when the NEXT frame confirms
    it.  Returns the confirmed ``(camera_deg, snr)``, or ``(-1.0, 0.0)`` when no
    stable pair is found within `tries` reads.
    """
    prev_deg, prev_snr = read_once()
    if prev_deg < 0:
        return -1.0, 0.0
    for _ in range(max(1, tries) - 1):
        if settle_s > 0:
            time.sleep(settle_s)
        deg, snr = read_once()
        if deg < 0:
            return -1.0, 0.0
        diff = abs((deg - prev_deg + 540.0) % 360.0 - 180.0)
        if diff <= tol_deg:
            return deg, snr
        prev_deg, prev_snr = deg, snr
    return -1.0, 0.0


def detect_f_prompt(im: Image.Image) -> tuple[bool, float]:
    tpl_path = _active_f_template_path()
    if not os.path.exists(tpl_path):
        return False, 0.0
    with open(tpl_path, "r", encoding="utf-8") as f:
        tpl = json.load(f)
    w, h = im.size
    sx = w / float(tpl["ref_width"])
    sy = h / float(tpl["ref_height"])
    tol = int(tpl.get("color_tol", 32))
    pts = tpl["points"]
    hits = 0
    for x, y, ar, ag, ab in pts:
        px = min(w - 1, max(0, int(round(x * sx))))
        py = min(h - 1, max(0, int(round(y * sy))))
        r, g, b = im.getpixel((px, py))
        if abs(r - ar) <= tol and abs(g - ag) <= tol and abs(b - ab) <= tol:
            hits += 1
    ratio = hits / max(1, len(pts))
    return ratio >= float(tpl.get("threshold", 0.55)), round(ratio, 3)


def _get_ocr():
    global _RAPID_OCR
    if _RAPID_OCR is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _RAPID_OCR = RapidOCR()
        except ImportError:
            import logging
            from rapidocr import RapidOCR

            logging.getLogger("RapidOCR").setLevel(logging.ERROR)

            class _RapidOCRv3Compat:
                def __init__(self):
                    self._engine = RapidOCR()

                def __call__(self, img):
                    out = self._engine(img)
                    if out is None or not getattr(out, "txts", None):
                        return None, None
                    boxes = getattr(out, "boxes", None)
                    txts = out.txts
                    scores = getattr(out, "scores", None)
                    items = []
                    for i, txt in enumerate(txts):
                        box = boxes[i].tolist() if (boxes is not None and hasattr(boxes[i], "tolist")) else (boxes[i] if boxes is not None else [])
                        sc = float(scores[i]) if scores is not None else 1.0
                        items.append([box, str(txt), sc])
                    return items, getattr(out, "elapse", None)

            _RAPID_OCR = _RapidOCRv3Compat()
    return _RAPID_OCR


def ocr_f_prompt_text(im: Image.Image) -> str | None:
    """Run local RapidOCR on the F-prompt text strip to identify target NPC/object without viewing the image."""
    if np is None:
        return None
    try:
        ocr = _get_ocr()
        w, h = im.size
        # F-key icon sits near x~1440..1505; prompt label text sits to the right (x~1495..2130, y~760..900)
        fx1, fy1, fx2, fy2 = _scaled_roi(im, "f_prompt_3d", (1470, 760, 2130, 900))
        crop = im.crop((fx1, fy1, fx2, fy2))
        arr = np.array(crop)
        res, _ = ocr(arr)
        if not res:
            return None
        texts = [item[1].strip() for item in res if len(item) >= 3 and float(item[2]) >= 0.5 and item[1].strip()]
        return " | ".join(texts) if texts else None
    except Exception:
        return None


def detect_achievement_banner(
    im: Image.Image,
    auto_save: bool = True,
    force_ocr: bool = False,
    save_dir: str = ACH_CAPTURE_DIR,
) -> dict:
    """
    Fast 2-stage detector + auto-capture for HSR bottom-center achievement unlock toast.
    Stage 1 (<1ms NumPy): checks warm gold circular medal badge at x=[985,1115], y=[980,1100] (2560x1440).
    Stage 2 (~15ms RapidOCR, only on Stage-1 hit or force_ocr): reads exact achievement title text.
    """
    if np is None:
        return {"detected": False, "badge_score": 0.0, "text": None, "saved_path": None}

    w, h = im.size
    sx, sy = w / 2560.0, h / 1440.0

    # Stage 1: localized gold/amber circular badge on left of banner vs surrounding background
    def _gold_ratio(x1: int, y1: int, x2: int, y2: int) -> float:
        patch = np.array(im.crop((int(x1 * sx), int(y1 * sy), int(x2 * sx), int(y2 * sy))), dtype=np.int16)
        if patch.size == 0:
            return 0.0
        pr, pg, pb = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
        return float(((pr > 155) & (pg > 105) & (pb < 145) & ((pr - pb) > 42)).mean())

    badge_score = round(_gold_ratio(985, 980, 1115, 1100), 3)
    bg_left = _gold_ratio(860, 980, 980, 1100)
    bg_above = _gold_ratio(985, 880, 1115, 970)
    badge_contrast = round(badge_score - max(bg_left, bg_above), 3)

    # Check dark translucent text pill consistency (x=1120..1580, y=995..1085)
    px1, py1 = int(1120 * sx), int(995 * sy)
    px2, py2 = int(1580 * sx), int(1085 * sy)
    pill = np.array(im.crop((px1, py1, px2, py2)), dtype=np.float32)
    pill_mean = float(pill.mean()) if pill.size else 255.0
    pill_std = float(pill.std()) if pill.size else 99.0
    pill_ok = (35.0 <= pill_mean <= 185.0) and (pill_std < 68.0)

    text = None
    has_keyword = False
    if force_ocr or (badge_score >= 0.07 and badge_contrast >= 0.05 and pill_ok):
        try:
            ocr = _get_ocr()
            tx1, ty1 = int(960 * sx), int(955 * sy)
            tx2, ty2 = int(1680 * sx), int(1125 * sy)
            crop_arr = np.array(im.crop((tx1, ty1, tx2, ty2)))
            res, _ = ocr(crop_arr)
            if res:
                parts = [item[1].strip() for item in res if len(item) >= 3 and float(item[2]) >= 0.55 and item[1].strip()]
                if parts:
                    text = " | ".join(parts)
                    has_keyword = ("达成成就" in text) or ("已达成" in text)
        except Exception:
            pass

    combat_noise = ("易伤", "幸运", "暴击", "击破", "抵抗", "免疫", "冻结", "灼烧", "触电", "裂伤", "风化", "纠缠", "禁锢", "伤害")
    is_combat_noise = bool(text) and any(n in text for n in combat_noise) and not has_keyword

    detected = bool(
        has_keyword
        or (
            not is_combat_noise
            and badge_score >= 0.14
            and badge_contrast >= 0.10
            and pill_ok
            and bool(text)
            and len(text) >= 3
        )
    )

    saved_path = None
    if detected and auto_save:
        try:
            os.makedirs(save_dir, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            ms = int((time.time() % 1.0) * 1000)
            saved_path = os.path.join(save_dir, f"ach_{ts}_{ms:03d}.jpg")
            im.resize((1280, 720), Image.BICUBIC).save(saved_path, "JPEG", quality=85, optimize=True)
        except Exception:
            saved_path = None

    return {
        "detected": detected,
        "badge_score": badge_score,
        "badge_contrast": badge_contrast,
        "text": text,
        "saved_path": saved_path,
    }


def detect_combat_state(im: Image.Image, heading_iou: float = 0.0, ocr_sp: bool = True) -> dict:
    """
    Zero-latency (<5ms pure NumPy, +15ms optional SP OCR) combat HUD detector for HSR (2560x1440 scaled).
    Detects:
      - in_combat: >=2 character HP bars visible at bottom-left & overworld minimap hidden
      - our_turn: bottom-right Q (Basic) & E (Skill) circular action icons active
      - auto_battle: top-right auto-battle icon lit warm gold
      - active_slot: 1..4 currently acting character (elevated card + bright top frame)
      - ult_ready: [bool, bool, bool, bool] true 100% white-halo ready (checks top-arc glow to reject 95-98% energy!)
      - sp_count: current skill points (0..7) via pip counter + optional numeral OCR
    """
    if np is None or heading_iou >= 0.45:
        return {"in_combat": False}

    w, h = im.size
    sx, sy = w / 2560.0, h / 1440.0
    arr = np.array(im)

    # 1. Detect 4 character card HP bars (bottom-left, pitch = 305px @ 2560w)
    hp_detected = 0
    hp_med_ys: list[float | None] = []
    for s in range(4):
        x1 = int((145 + s * 305) * sx)
        x2 = int((405 + s * 305) * sx)
        y1 = int(1270 * sy)
        y2 = int(1322 * sy)
        roi = arr[y1:y2, x1:x2]
        if roi.size == 0:
            hp_med_ys.append(None)
            continue
        r = roi[:, :, 0].astype(np.int16)
        g = roi[:, :, 1].astype(np.int16)
        b = roi[:, :, 2].astype(np.int16)
        # Green/teal HP bar OR bright cyan shield bar
        hp_mask = (
            ((g > 135) & ((g - r) > 28))
            | ((b > 170) & (g > 165) & (r < 155))
        )
        row_hits = hp_mask.sum(axis=1)
        min_cols = max(8, int(35 * sx))
        valid_rows = np.where(row_hits >= min_cols)[0]
        if len(valid_rows) >= max(1, int(2 * sy)):
            hp_detected += 1
            hp_med_ys.append(float(np.median(valid_rows) + y1) / sy)
        else:
            hp_med_ys.append(None)

    if hp_detected < 2:
        return {"in_combat": False}

    # 2. Ult-ready true white-halo detection for slots 1..4 (checks both normal cy=1205 and elevated cy=1180)
    ult_ready: list[bool] = []
    ult_scores: list[dict] = []
    r_in = 42.0 * sx
    r_out = 58.0 * sx
    rad_pad = int(math.ceil(64 * sx))
    for s in range(4):
        cx = int(round((368 + s * 305) * sx))
        best = {"p90": 0.0, "ring_hi": 0.0, "top_hi": 0.0}
        for cy_ref in (1205, 1180):
            cy = int(round(cy_ref * sy))
            y0, y1 = max(0, cy - rad_pad), min(h, cy + rad_pad)
            x0, x1 = max(0, cx - rad_pad), min(w, cx + rad_pad)
            patch = arr[y0:y1, x0:x1]
            if patch.size == 0:
                continue
            yy, xx = np.ogrid[y0:y1, x0:x1]
            dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
            ring = (dist >= r_in) & (dist <= r_out)
            top_arc = ring & (yy < (cy - 10 * sy))
            if not ring.any() or not top_arc.any():
                continue
            val = patch.max(axis=2)
            p90 = float(np.percentile(val[ring], 90))
            ring_hi = float((val[ring] > 220).mean())
            top_hi = float((val[top_arc] > 220).mean())
            if (top_hi + ring_hi) > (best["top_hi"] + best["ring_hi"]):
                best = {"p90": round(p90, 1), "ring_hi": round(ring_hi, 3), "top_hi": round(top_hi, 3)}
        # Require BOTH outer halo ring AND top crescent arc to glow bright white/element (rejects 95-98% partial energy)
        is_ready = bool(best["p90"] >= 220.0 and best["ring_hi"] >= 0.14 and best["top_hi"] >= 0.14)
        ult_ready.append(is_ready)
        ult_scores.append(best)

    # 3. Our-turn detection: bottom-right Basic Attack (Q) & Skill (E) circular buttons
    qx1, qy1, qx2, qy2 = int(2125 * sx), int(1160 * sy), int(2275 * sx), int(1310 * sy)
    ex1, ey1, ex2, ey2 = int(2305 * sx), int(1060 * sy), int(2455 * sx), int(1210 * sy)
    q_roi = arr[qy1:qy2, qx1:qx2]
    e_roi = arr[ey1:ey2, ex1:ex2]
    q_val = q_roi.max(axis=2) if q_roi.size else np.zeros((1, 1))
    e_val = e_roi.max(axis=2) if e_roi.size else np.zeros((1, 1))
    q_bright = float((q_val > 195).mean())
    e_bright = float((e_val > 195).mean())
    q_std = float(q_val.std())
    e_std = float(e_val.std())
    our_turn = bool(q_std >= 26.0 and e_std >= 24.0 and q_bright >= 0.03 and e_bright >= 0.025)

    # 4. Auto-battle & 2x-speed lit detection (top-right circular toggles: speed ~2220,78; auto ~2328,78)
    ax1, ay1, ax2, ay2 = int(2280 * sx), int(30 * sy), int(2385 * sx), int(125 * sy)
    a_roi = arr[ay1:ay2, ax1:ax2]
    auto_battle = False
    if a_roi.size:
        ar, ag, ab = a_roi[:, :, 0].astype(np.int16), a_roi[:, :, 1].astype(np.int16), a_roi[:, :, 2].astype(np.int16)
        gold_auto = ((ar > 175) & (ag > 135) & (ab < 125) & ((ar - ab) > 50)).mean()
        auto_battle = bool(gold_auto >= 0.025)

    sx1, sy1, sx2, sy2 = int(2165 * sx), int(30 * sy), int(2275 * sx), int(125 * sy)
    s_roi = arr[sy1:sy2, sx1:sx2]
    speed_2x = False
    speed_gold = 0.0
    if s_roi.size:
        sr, sg, sb = s_roi[:, :, 0].astype(np.int16), s_roi[:, :, 1].astype(np.int16), s_roi[:, :, 2].astype(np.int16)
        speed_gold = float(((sr > 175) & (sg > 135) & (sb < 125) & ((sr - sb) > 50)).mean())
        speed_2x = bool(speed_gold >= 0.02)

    # 5. Active acting slot (1..4): elevated card top-frame white glow strip (y=1128..1158 @ 1440p) + HP bar lift
    active_slot = None
    if our_turn:
        elev_scores = []
        valid_ys = [y for y in hp_med_ys if y is not None]
        rest_y = float(np.percentile(valid_ys, 75)) if len(valid_ys) >= 2 else 1295.0
        for s in range(4):
            if hp_med_ys[s] is None:
                elev_scores.append(0.0)
                continue
            x1, x2 = int((130 + s * 305) * sx), int((420 + s * 305) * sx)
            y1, y2 = int(1128 * sy), int(1158 * sy)
            strip = arr[y1:y2, x1:x2]
            if strip.size:
                white_frac = float(((strip[:, :, 0] > 200) & (strip[:, :, 1] > 200) & (strip[:, :, 2] > 200)).mean())
            else:
                white_frac = 0.0
            hp_lift = max(0.0, rest_y - hp_med_ys[s]) if hp_med_ys[s] is not None else 0.0
            elev_scores.append(round(white_frac * 100.0 + hp_lift * 0.4, 2))
        best_idx = int(np.argmax(elev_scores))
        sorted_sc = sorted(elev_scores, reverse=True)
        if elev_scores[best_idx] >= 3.5 and (elev_scores[best_idx] - sorted_sc[1]) >= 2.0:
            active_slot = best_idx + 1

    # 6. Skill Points (SP count): fast diamond pip counter + optional tiny numeral OCR (supports 0..7 SP)
    sp_count = None
    if our_turn:
        # 5 standard SP diamond pips around x=1932..2092, y=1292..1314
        pip_hits = 0
        for pi in range(5):
            px = int(round((1942 + pi * 34) * sx))
            py = int(round(1300 * sy))
            pr = max(3, int(round(8 * sx)))
            patch = arr[max(0, py - pr):min(h, py + pr), max(0, px - pr):min(w, px + pr)]
            if patch.size and float((patch.max(axis=2) > 205).mean()) >= 0.18:
                pip_hits += 1
        sp_count = pip_hits

        if ocr_sp:
            try:
                ocr = _get_ocr()
                nx1, ny1, nx2, ny2 = int(1845 * sx), int(1258 * sy), int(1935 * sx), int(1342 * sy)
                ncrop = arr[ny1:ny2, nx1:nx2]
                res, _ = ocr(ncrop)
                if res:
                    for _, txt, conf in res:
                        digits = "".join(ch for ch in txt if ch.isdigit())
                        if digits and float(conf) >= 0.50:
                            val = int(digits[0])
                            if 0 <= val <= 9:
                                sp_count = val
                                break
            except Exception:
                pass

    return {
        "in_combat": True,
        "party_hp_bars": hp_detected,
        "our_turn": our_turn,
        "auto_battle": auto_battle,
        "speed_2x": speed_2x,
        "speed_gold": round(speed_gold, 4),
        "active_slot": active_slot,
        "ult_ready": ult_ready,
        "ult_scores": ult_scores,
        "sp_count": sp_count,
    }


def compute_minimap_motion(im: Image.Image, heading_iou: float, reset: bool = False) -> tuple[list[float] | None, float | None, bool | None]:
    """Compare current minimap against cached previous frame via phase correlation (masks out player arrow)."""
    if cv2 is None or np is None:
        return None, None, None
    if reset and os.path.exists(LAST_MINIMAP_PATH):
        try:
            os.remove(LAST_MINIMAP_PATH)
        except Exception:
            pass
    if heading_iou < 0.45:
        return None, None, None

    w, h = im.size
    mx1, my1, mx2, my2 = _scaled_roi(im, "minimap_box", (28, 42, 348, 362))
    mm_gray = np.array(im.crop((mx1, my1, mx2, my2)).resize((160, 160), Image.BILINEAR).convert("L"), dtype=np.float32)

    # High-pass filter + smooth cosine ring taper (avoids locking onto hard mask edges, excludes central player arrow)
    hp = mm_gray - cv2.GaussianBlur(mm_gray, (0, 0), 5.0)
    yy, xx = np.ogrid[:160, :160]
    r = np.sqrt((xx - 80.0) ** 2 + (yy - 80.0) ** 2)
    win_in = np.clip((r - 18.0) / 10.0, 0.0, 1.0)
    win_out = np.clip((68.0 - r) / 12.0, 0.0, 1.0)
    win = 0.5 * (1.0 - np.cos(np.pi * win_in)) * 0.5 * (1.0 - np.cos(np.pi * win_out))
    masked = (hp * win).astype(np.float32)

    shift_out = None
    moved_px = None
    possibly_stuck = None
    now_ts = time.time()

    if (not reset) and os.path.exists(LAST_MINIMAP_PATH):
        try:
            prev_data = np.load(LAST_MINIMAP_PATH)
            prev_ts = float(prev_data["ts"])
            prev_img = prev_data["img"]
            if (now_ts - prev_ts) <= 30.0 and prev_img.shape == masked.shape:
                (dx, dy), response = cv2.phaseCorrelate(prev_img, masked)
                if response >= 0.12:
                    shift_out = [round(float(dx), 2), round(float(dy), 2)]
                    moved_px = round(float(math.hypot(dx, dy)), 2)
                    possibly_stuck = moved_px < 1.5
        except Exception:
            pass

    try:
        os.makedirs(os.path.dirname(os.path.abspath(LAST_MINIMAP_PATH)), exist_ok=True)
        np.savez_compressed(LAST_MINIMAP_PATH, ts=np.array(now_ts), img=masked)
    except Exception:
        pass

    return shift_out, moved_px, possibly_stuck


def build_composite(
    im: Image.Image,
    heading_deg: float,
    heading_iou: float,
    has_f: bool,
    f_ratio: float,
    out_path: str,
    hq: bool = False,
    quality: int | None = None,
    f_text: str | None = None,
    moved_px: float | None = None,
    possibly_stuck: bool | None = None,
    camera_deg: float = -1.0,
    camera_snr: float = 0.0,
) -> float:
    w, h = im.size
    mx1, my1, mx2, my2 = _scaled_roi(im, "minimap_box", (28, 42, 348, 362))
    fx1, fy1, fx2, fy2 = _scaled_roi(im, "f_prompt_3d", (1410, 760, 2130, 900))

    if hq:
        mm_sz = 360
        fp_w, fp_h = 360, 120
        mv_w, mv_h = 1280, 720
        gap = 8
        font_sz, font_sm_sz = 18, 15
        arrow_len = 85
        q = quality if quality is not None else 85
    else:
        mm_sz = 240
        fp_w, fp_h = 240, 80
        mv_w, mv_h = 800, 450
        gap = 6
        font_sz, font_sm_sz = 14, 12
        arrow_len = 56
        q = quality if quality is not None else 60

    mm = im.crop((mx1, my1, mx2, my2)).resize((mm_sz, mm_sz), Image.BICUBIC)
    md = ImageDraw.Draw(mm)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", font_sz)
        font_sm = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", font_sm_sz)
    except Exception:
        font = font_sm = ImageFont.load_default()

    # Draw N/E/S/W compass ticks + detected heading vector on minimap
    mcx = mcy = mm_sz // 2
    md.text((mcx - 5, 3), "N", fill=(255, 230, 80), font=font)
    md.text((mcx - 5, mm_sz - font_sz - 4), "S", fill=(255, 230, 80), font=font)
    md.text((5, mcy - font_sz // 2), "W", fill=(255, 230, 80), font=font)
    md.text((mm_sz - font_sz - 2, mcy - font_sz // 2), "E", fill=(255, 230, 80), font=font)
    if heading_deg >= 0 and heading_iou >= 0.45:
        rad = math.radians(heading_deg)
        ex = mcx + math.sin(rad) * arrow_len
        ey = mcy - math.cos(rad) * arrow_len
        md.line([(mcx, mcy), (ex, ey)], fill=(255, 220, 40), width=3 if hq else 2)
        r_dot = 4 if hq else 3
        md.ellipse([ex - r_dot, ey - r_dot, ex + r_dot, ey + r_dot], fill=(255, 80, 80))
    if camera_deg >= 0 and camera_snr >= 4.0:
        crad = math.radians(camera_deg)
        cex = mcx + math.sin(crad) * (arrow_len + 10)
        cey = mcy - math.cos(crad) * (arrow_len + 10)
        md.line([(mcx, mcy), (cex, cey)], fill=(80, 235, 255), width=2)

    fp = im.crop((fx1, fy1, fx2, fy2)).resize((fp_w, fp_h), Image.BICUBIC)
    main_view = im.resize((mv_w, mv_h), Image.BICUBIC)

    # Overlay a subtle 2560x1440 coordinate ruler grid when in map/menu UI (heading_iou < 0.45)
    # so clicking small map anchors / UI buttons is zero-guesswork and pixel-accurate.
    if heading_iou < 0.45:
        overlay = Image.new("RGBA", (mv_w, mv_h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        try:
            gfont = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 12 if hq else 10)
        except Exception:
            gfont = ImageFont.load_default()
        for rx in range(320, 2560, 320):
            gx = int(round(rx * mv_w / 2560.0))
            od.line([(gx, 0), (gx, mv_h)], fill=(255, 255, 100, 75), width=1)
            od.rectangle([gx + 1, 1, gx + 31, 14], fill=(0, 0, 0, 145))
            od.text((gx + 2, 2), str(rx), fill=(255, 255, 120, 235), font=gfont)
        for ry in range(240, 1440, 240):
            gy = int(round(ry * mv_h / 1440.0))
            od.line([(0, gy), (mv_w, gy)], fill=(255, 255, 100, 75), width=1)
            od.rectangle([1, gy + 1, 31, gy + 14], fill=(0, 0, 0, 145))
            od.text((2, gy + 2), str(ry), fill=(255, 255, 120, 235), font=gfont)
        main_view = Image.alpha_composite(main_view.convert("RGBA"), overlay).convert("RGB")

    canvas = Image.new("RGB", (mm_sz + gap + mv_w, mv_h), (22, 24, 30))
    canvas.paste(mm, (0, 0))
    fp_y = 450 if hq else 306
    canvas.paste(fp, (0, fp_y))
    canvas.paste(main_view, (mm_sz + gap, 0))

    cd = ImageDraw.Draw(canvas)
    y0 = mm_sz + (12 if hq else 6)
    lh = 26 if hq else 19
    hd_txt = f"HDG:{heading_deg:.0f}({cardinal_ascii(heading_deg)})" if heading_deg >= 0 else "HDG:N/A"
    if camera_deg >= 0 and camera_snr >= 4.0:
        hd_txt += f" CAM:{camera_deg:.0f}({cardinal_ascii(camera_deg)})"
    cd.text((8, y0), hd_txt, fill=(255, 230, 80), font=font)

    mov_txt = f"IoU:{heading_iou:.2f}"
    if moved_px is not None:
        mov_txt += f" MV:{moved_px:.1f}px" + (" STUCK!" if possibly_stuck else "")
    cd.text((8, y0 + lh), mov_txt, fill=(255, 110, 110) if possibly_stuck else (180, 200, 220), font=font_sm)

    f_color = (80, 255, 130) if has_f else (160, 165, 175)
    cd.text((8, y0 + lh * 2), f"F: {'YES' if has_f else 'NO'} ({f_ratio*100:.0f}%)", fill=f_color, font=font)

    tip_y = fp_y + fp_h + (15 if hq else 8)
    cd.text((8, tip_y), "0=N 90=E 180=S 270=W", fill=(150, 160, 175), font=font_sm)
    cd.text((8, tip_y + (22 if hq else 16)), "turn_deg:+90 -> CW", fill=(150, 160, 175), font=font_sm)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, "JPEG", quality=q, optimize=True)
    return round(os.path.getsize(out_path) / 1024.0, 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="", help="Optional existing screenshot path instead of live capture")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Composite output path")
    parser.add_argument("--json", action="store_true", help="Print JSON only (skip saving composite unless --save/--out given)")
    parser.add_argument("--save", action="store_true", help="Force saving composite even with --json")
    parser.add_argument("--hq", action="store_true", help="Save high-res 1648x720 q=85 composite instead of compact 1046x450 q=60")
    parser.add_argument("--quality", type=int, default=None, help="Override JPEG quality (default 60 compact / 85 hq)")
    parser.add_argument("--ocr", action="store_true", help="Force RapidOCR on F-prompt ROI even when has_f_prompt is False")
    parser.add_argument("--no-ocr", action="store_true", help="Disable RapidOCR even when has_f_prompt is True")
    parser.add_argument("--no-motion", action="store_true", help="Skip minimap motion/stuck detection")
    parser.add_argument("--reset-motion", action="store_true", help="Reset cached previous minimap frame (e.g. after teleport)")
    parser.add_argument("--combat", action="store_true", help="Always include detailed combat HUD state JSON (auto-runs when minimap hidden)")
    parser.add_argument("--no-combat", action="store_true", help="Disable combat HUD state detection")
    parser.add_argument("--check-ach", action="store_true", help="Force OCR check on achievement unlock banner ROI")
    parser.add_argument("--no-ach-save", action="store_true", help="Do not auto-save screenshot when achievement banner is detected")
    args = parser.parse_args()

    android_mode = _is_android()
    if args.image:
        fg = ""
        is_game = True
        im = Image.open(args.image).convert("RGB")
    elif android_mode:
        from backends import android_scrcpy as and_b

        fg = "android_scrcpy"
        is_game = True
        im = and_b.capture_pil_image()
    else:
        fg = get_foreground_title()
        is_game = fg.strip() in ("崩坏：星穹铁道", "Honkai: Star Rail")
        try:
            tools_dir = os.path.join(SCRIPT_DIR, "tools")
            if tools_dir not in sys.path:
                sys.path.insert(0, tools_dir)
            from win_capture import get_hsr_client_rect

            gx, gy, gw, gh = get_hsr_client_rect()
            im = ImageGrab.grab(bbox=(gx, gy, gx + gw, gy + gh)).convert("RGB")
        except Exception:
            im = ImageGrab.grab().convert("RGB")

    heading_deg, heading_iou = detect_minimap_heading(im)
    camera_deg, camera_snr = detect_minimap_camera(im) if heading_iou >= 0.45 else (-1.0, 0.0)
    has_f, f_ratio = detect_f_prompt(im)

    f_text = None
    if (not args.no_ocr) and (has_f or args.ocr):
        f_text = ocr_f_prompt_text(im)

    combat_state = None
    if not args.no_combat and (args.combat or heading_iou < 0.45):
        combat_state = detect_combat_state(im, heading_iou=heading_iou, ocr_sp=(not args.no_ocr))
        if (not args.combat) and (not combat_state.get("in_combat")):
            combat_state = None

    ach_banner = detect_achievement_banner(
        im,
        auto_save=(not args.no_ach_save) and (not args.image),
        force_ocr=args.check_ach,
    )

    minimap_shift = None
    moved_px = None
    possibly_stuck = None
    if (not args.image) and (not args.no_motion):
        minimap_shift, moved_px, possibly_stuck = compute_minimap_motion(im, heading_iou, reset=args.reset_motion)

    saved_path = None
    composite_kb = None
    if (not args.json) or args.save or (args.out != DEFAULT_OUT) or args.hq:
        composite_kb = build_composite(
            im,
            heading_deg,
            heading_iou,
            has_f,
            f_ratio,
            args.out,
            hq=args.hq,
            quality=args.quality,
            f_text=f_text,
            moved_px=moved_px,
            possibly_stuck=possibly_stuck,
            camera_deg=camera_deg,
            camera_snr=camera_snr,
        )
        saved_path = args.out

    result = {
        "foreground": fg,
        "is_game": is_game,
        "is_admin": None if args.image else is_process_admin(),
        "size": f"{im.width}x{im.height}",
        "heading_deg": heading_deg,
        "heading_cardinal": cardinal_from_deg(heading_deg) if heading_deg >= 0 else None,
        "heading_iou": heading_iou,
        "camera_deg": camera_deg,
        "camera_cardinal": cardinal_from_deg(camera_deg) if camera_deg >= 0 else None,
        "camera_snr": camera_snr,
        "has_f_prompt": has_f,
        "f_match_ratio": f_ratio,
        "f_text": f_text,
        "combat": combat_state,
        "achievement_banner": ach_banner if ach_banner.get("detected") or args.check_ach else None,
        "minimap_shift_px": minimap_shift,
        "moved_px": moved_px,
        "possibly_stuck": possibly_stuck,
        "composite": saved_path,
        "composite_kb": composite_kb,
    }
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
