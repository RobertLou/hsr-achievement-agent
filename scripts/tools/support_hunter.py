"""
High-speed local RapidOCR hunter for HSR Support (支援) character list.

Because the left Support list cards only show Player Name + Signature + Portrait
(NOT the character's Chinese name), `--scan-mode right` (default) clicks each
row slot in the left list and runs RapidOCR on the right-side character detail
panel where the character's full Chinese name is displayed.

Supports both unfiltered full-batch scanning and filtered (筛选) scanning.
Stops immediately when any target character name matches on screen, leaving
that exact Support character selected and ready to click 「入队」.

Usage (while the Difficulty VI Support panel is open):
    python scripts/tools/support_hunter.py --targets 星期日,椒丘,波提欧,千冶 --max-refreshes 40
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_SCRIPTS = os.path.dirname(SCRIPT_DIR)
if ROOT_SCRIPTS not in sys.path:
    sys.path.insert(0, ROOT_SCRIPTS)

import numpy as np
from loop_runner import HSRLoopContext
import observe as obs_mod


def ocr_roi_items(im, roi: tuple[int, int, int, int]) -> list[tuple[str, int, int, float]]:
    """Run RapidOCR on roi=(x1,y1,x2,y2) and return [(text, cx, cy, score), ...] in full-screen coords."""
    x1, y1, x2, y2 = roi
    crop = im.crop((x1, y1, x2, y2))
    ocr = obs_mod._get_ocr()
    res, _ = ocr(np.array(crop))
    items: list[tuple[str, int, int, float]] = []
    if not res:
        return items
    for box, text, score in res:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        cx = int(x1 + sum(xs) / len(xs))
        cy = int(y1 + sum(ys) / len(ys))
        items.append((str(text).strip(), cx, cy, float(score)))
    return items


def find_target(items: list[tuple[str, int, int, float]], targets: list[str]):
    for text, cx, cy, score in items:
        norm = text.replace(" ", "").replace("·", "").replace("•", "")
        for t in targets:
            tn = t.replace(" ", "").replace("·", "").replace("•", "")
            if tn and tn in norm:
                return {"target": t, "text": text, "x": cx, "y": cy, "score": round(score, 3)}
    return None


def find_refresh_btn(im, fallback=(500, 1310)) -> tuple[int, int]:
    items = ocr_roi_items(im, (40, 1180, 1150, 1435))
    for text, cx, cy, _ in items:
        if "刷新" in text:
            return (cx, cy)
    return fallback


FILTER_PRESETS = {
    "fire_nihility": {
        "attr": (1560, 515),  # 火
        "drag": (1280, 880, 1280, 450, 500),
        "path": (940, 720),   # 虚无
    },
    "imag_harmony": {
        "attr": (940, 760),   # 虚数
        "drag": (1280, 880, 1280, 450, 500),
        "path": (1560, 640),  # 同谐
    },
    "phys_hunt": {
        "attr": (940, 515),   # 物理
        "drag": None,
        "path": (1560, 935),  # 巡猎
    },
    "destr": {
        "attr": None,
        "drag": None,
        "path": (940, 935),   # 毁灭
    },
    "fire_destr": {
        "attr": (1560, 515),  # 火
        "drag": None,
        "path": (940, 935),   # 毁灭（精准锁定火+毁灭，仅流萤/虎克/千冶·刃！）
    },
}


def row_is_friend(im, ry: int) -> bool:
    """Fast 2ms check for the bright green '好友' badge at top-right of card row ry (x=670..755, y=ry-80..ry-25)."""
    y1 = max(230, ry - 85)
    y2 = max(y1 + 10, ry - 20)
    crop = np.array(im.crop((670, y1, 755, y2)))
    # Green badge has high G compared to R and B (roughly RGB ~(120..185, 200..255, 80..150))
    r = crop[:, :, 0].astype(np.int16)
    g = crop[:, :, 1].astype(np.int16)
    b = crop[:, :, 2].astype(np.int16)
    green_mask = (g >= 170) & ((g - r) >= 25) & ((g - b) >= 40)
    return float(np.mean(green_mask)) >= 0.08


def apply_filter_preset(ctx: HSRLoopContext, preset_name: str) -> bool:
    """Open 筛选规则 at (115,1310), clear all (does not close modal), select Element+Path, and confirm."""
    cfg = FILTER_PRESETS[preset_name]
    ctx.click(115, 1310, post_ms=550)
    ctx.click(1000, 1075, post_ms=350)  # 全部清除
    if cfg["attr"] is not None:
        ctx.click(cfg["attr"][0], cfg["attr"][1], post_ms=260)
    if cfg["drag"] is not None:
        x1, y1, x2, y2, dur = cfg["drag"]
        ctx.drag(x1, y1, x2, y2, dur_ms=dur, post_ms=380)
    if cfg["path"] is not None:
        ctx.click(cfg["path"][0], cfg["path"][1], post_ms=260)
    ctx.click(1560, 1075, post_ms=520)  # 确认
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Fast right-panel OCR hunter for HSR Support character list")
    ap.add_argument("--targets", default="星期日,椒丘,波提欧,千冶", help="Comma-separated character name substrings")
    ap.add_argument("--max-refreshes", type=int, default=40, help="Max refresh clicks before stopping")
    ap.add_argument("--drags-per-refresh", type=int, default=1, help="Downward drags per refresh (stranger section)")
    ap.add_argument("--cooldown-s", type=float, default=3.2, help="Seconds to wait after clicking Refresh")
    ap.add_argument("--row-x", type=int, default=360, help="X coordinate to click Support cards in left list")
    ap.add_argument("--row-ys", default="340,515,690,865,1040", help="Comma-separated Y coordinates of card rows")
    ap.add_argument("--skip-friends-top", action="store_true", help="Drag past friends first on every refresh")
    ap.add_argument("--drag-to-strangers", action="store_true", help="Automatically drag past ALL green-badge 好友 cards to scan the Stranger section on every refresh")
    ap.add_argument("--scan-friends-too", action="store_true", help="Also click/OCR green-badge friend cards instead of skipping them (useful after Path+Element filter)")
    ap.add_argument("--max-friend-drags", type=int, default=6, help="Max drags when skipping past friends")
    ap.add_argument("--right-roi", default="900,760,2550,1245", help="x1,y1,x2,y2 covering BOTH Quick-Setup circles (y=780..1010) and 3D-preview name plate (y=1080..1230)")
    ap.add_argument(
        "--filter-each-refresh",
        choices=sorted(FILTER_PRESETS.keys()),
        default=None,
        help="Re-apply this Path+Element filter preset AFTER every Refresh click (crucial because HSR Refresh resets/re-pulls unfiltered pool)",
    )
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    row_ys = [int(v) for v in args.row_ys.split(",") if v.strip()]
    right_roi = tuple(int(v) for v in args.right_roi.split(","))

    t0 = time.time()
    seen_sample: list[str] = []
    seen_set: set[str] = set()

    with HSRLoopContext(check_foreground=True, auto_save_ach=False) as ctx:
        ctx.ensure_safe()
        im0 = ctx.grab_pil()
        # Guard: if currently on 「角色列表」 tab instead of 「支援角色」 tab, switch automatically!
        top_items = ocr_roi_items(im0, (40, 40, 1050, 240))
        bot_items = ocr_roi_items(im0, (40, 1180, 1150, 1435))
        has_refresh = any("刷新" in t for t, _, _, _ in bot_items)
        support_tab_item = next(((t, cx, cy) for t, cx, cy, _ in top_items if "支援" in t), None)
        has_charlist_tab = any("角色列表" in t or "自有" in t for t, _, _, _ in top_items)
        # Only click the Support tab if we clearly see BOTH tabs (i.e. inside Echo/Calyx support picker)
        # AND we do NOT already see the bottom Refresh button!
        if not has_refresh and support_tab_item is not None and has_charlist_tab:
            t_txt, tx, ty = support_tab_item
            ctx.log(f"GUARD: Not on 支援角色 tab (no 刷新列表 found); clicking OCR '{t_txt}' at ({tx}, {ty}) to switch!")
            ctx.click(tx, ty, post_ms=900)
            im0 = ctx.grab_pil()
        refresh_xy = find_refresh_btn(im0)
        ctx.log(
            f"START support_hunter(v3) targets={targets} filter_each={args.filter_each_refresh} "
            f"max_refreshes={args.max_refreshes} refresh_xy={refresh_xy} row_ys={row_ys}"
        )

        filter_ok_count = 0
        strangers_clicked = 0
        for r in range(args.max_refreshes + 1):
            ctx.ensure_safe()
            if args.filter_each_refresh:
                if apply_filter_preset(ctx, args.filter_each_refresh):
                    filter_ok_count += 1
            if args.drag_to_strangers:
                # Drag down past all green-badge 好友 cards until at least bottom rows are non-friends
                for _ in range(args.max_friend_drags):
                    im_chk = ctx.grab_pil()
                    if not all(row_is_friend(im_chk, ry) for ry in row_ys):
                        break
                    ctx.drag(400, 1080, 400, 260, dur_ms=420, post_ms=300)
            elif args.skip_friends_top:
                ctx.drag(400, 960, 400, 260, dur_ms=420, post_ms=320)

            for page in range(args.drags_per_refresh + 1):
                im_page = ctx.grab_pil()
                for ry in row_ys:
                    ctx.ensure_safe()
                    if args.drag_to_strangers and (not args.scan_friends_too) and row_is_friend(im_page, ry):
                        continue
                    strangers_clicked += 1
                    ctx.click(args.row_x, ry, post_ms=260)
                    im = ctx.grab_pil()
                    items = ocr_roi_items(im, right_roi)
                    header = " | ".join(t for t, _, _, _ in items[:6])
                    if header and header not in seen_set and len(seen_sample) < 30:
                        seen_set.add(header)
                        seen_sample.append(f"r{r}:{header}")

                    hit = find_target(items, targets)
                    if hit:
                        out_path = os.path.join(os.path.dirname(ROOT_SCRIPTS), "cache", "observe", "support_hit.jpg")
                        os.makedirs(os.path.dirname(out_path), exist_ok=True)
                        im.resize((1280, 720)).save(out_path, quality=75)
                        res = {
                            "found": True,
                            "refresh": r,
                            "page": page,
                            "row_click": [args.row_x, ry],
                            "elapsed_s": round(time.time() - t0, 1),
                            **hit,
                            "screenshot": out_path,
                        }
                        print(json.dumps(res, ensure_ascii=False))
                        return 0

                if page < args.drags_per_refresh:
                    ctx.drag(400, 1060, 400, 260, dur_ms=420, post_ms=320)

            if r >= args.max_refreshes:
                break

            ctx.log(f"Refresh #{r + 1}/{args.max_refreshes} clicking {refresh_xy}")
            ctx.click(refresh_xy[0], refresh_xy[1], post_ms=int(args.cooldown_s * 1000))

    res = {
        "found": False,
        "refreshes_done": args.max_refreshes,
        "elapsed_s": round(time.time() - t0, 1),
        "targets": targets,
        "filter_each_refresh": args.filter_each_refresh,
        "filter_ok_count": filter_ok_count,
        "strangers_clicked": strangers_clicked,
        "sample_seen": seen_sample,
    }
    print(json.dumps(res, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    sys.exit(main())

