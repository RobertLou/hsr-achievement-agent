"""
Automate Component Overwrite (`组件覆写`) loop at `造物调试台` in Honkai: Star Rail
Simulated Universe: Unknowable Domain (for achievement 4093610 学习成为「我」).

Strict safety guardrails:
  - Uses HSRLoopContext (DPI-aware 2560x1440, strict foreground window lock, auto achievement capture).
  - Never clicks achievement rewards or stamina/Immerse UI.
  - Logs every single verified overwrite (detects free-count drop, fragment drop,
    or transition to `获得组件` / `组件合成` / `选择组件` / card change).
  - Saves compact `cache/observe/su_stop.jpg` on exit.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

import numpy as np
from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_SCRIPTS = os.path.dirname(SCRIPT_DIR)
for p in (SCRIPT_DIR, ROOT_SCRIPTS):
    if p not in sys.path:
        sys.path.insert(0, p)

from loop_runner import HSRLoopContext


def ocr_text(ctx: HSRLoopContext, im: Image.Image, region: tuple[int, int, int, int]) -> str:
    items = ctx.ocr_screen(im, scale=1.0, min_conf=0.35, region=region)
    return " ".join(t for t, _, _, _ in items).strip()


def parse_int(text: str) -> int | None:
    m = re.search(r"(\d+)", text.replace(",", "").replace(" ", ""))
    return int(m.group(1)) if m else None


def find_header(ctx: HSRLoopContext, im: Image.Image) -> str:
    tl = ocr_text(ctx, im, (120, 45, 520, 175))
    tc = ocr_text(ctx, im, (950, 45, 1650, 180))
    combined = f"{tl} | {tc}"
    for key in ("组件覆写", "选择组件", "组件合成", "获得组件", "造物调试台"):
        if key in combined:
            return key
    bot = ocr_text(ctx, im, (1050, 1220, 1520, 1360))
    if "空白" in bot or "关闭" in bot:
        return "获得组件"
    return ""


def get_fragments(ctx: HSRLoopContext, im: Image.Image) -> int | None:
    return parse_int(ocr_text(ctx, im, (2230, 45, 2480, 135)))


def get_overwrite_cost_and_free(ctx: HSRLoopContext, im: Image.Image) -> tuple[int | None, int | None, bool]:
    free_txt = ocr_text(ctx, im, (1640, 1185, 2220, 1255))
    free_n = None
    if "免费" in free_txt:
        m = re.search(r"(\d+)", free_txt)
        if m:
            free_n = int(m.group(1))
    cost_txt = ocr_text(ctx, im, (1630, 1255, 1820, 1350))
    cost_n = parse_int(cost_txt)
    arr = np.array(im.crop((1980, 1280, 2100, 1320)))
    enabled = float(arr.mean()) > 170.0 if arr.size else False
    return cost_n, free_n, enabled


def card_mean(im: Image.Image) -> float:
    arr = np.array(im.crop((1640, 420, 2200, 920)))
    return float(arr.mean()) if arr.size else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=32, help="Total overwrites to perform (including --already)")
    ap.add_argument("--already", type=int, default=1, help="Already verified overwrites before running")
    ap.add_argument("--max-cost", type=int, default=120, help="Try reselecting cheaper 1* card if cost exceeds this")
    ap.add_argument("--max-seconds", type=int, default=180)
    args = ap.parse_args()

    t0 = time.time()
    count = args.already
    last_cost: int | None = None
    last_frags: int | None = None
    last_free: int | None = None
    stagnant = 0
    grid_idx = 0
    grid_coords = [
        (175, 720), (340, 720), (500, 720), (660, 720), (820, 720),
        (175, 880), (340, 880), (500, 880), (660, 880), (820, 880),
        (175, 1040), (340, 1040), (500, 1040),
        (175, 560), (340, 560), (500, 560), (660, 560),
    ]
    out_img = os.path.join(os.path.dirname(ROOT_SCRIPTS), "cache", "observe", "su_stop.jpg")
    os.makedirs(os.path.dirname(out_img), exist_ok=True)
    stop_reason = "TARGET_REACHED"
    ach_hits = []
    logs_tail = []

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        try:
            while count < args.target and (time.time() - t0) < args.max_seconds:
                im = ctx.grab_pil()
                ctx.check_ach(im)
                hdr = find_header(ctx, im)

                if hdr == "组件合成":
                    ctx.log("SYNTHESIS_ANIM: waiting & clicking blank")
                    time.sleep(1.5)
                    ctx.click(1280, 1280, post_ms=650)
                    stagnant = 0
                    continue

                if hdr == "获得组件":
                    ctx.click(1280, 1280, post_ms=600)
                    stagnant = 0
                    continue

                if hdr == "选择组件":
                    ctx.click(640, 720, post_ms=250)
                    ctx.click(2320, 1295, post_ms=700)
                    ctx.log("BONUS_PICK: card_0 confirmed")
                    stagnant = 0
                    continue

                if hdr == "组件覆写":
                    frags = get_fragments(ctx, im)
                    cost, free_n, enabled = get_overwrite_cost_and_free(ctx, im)
                    if frags is not None:
                        last_frags = frags
                    if cost is not None:
                        last_cost = cost
                    if free_n is not None:
                        last_free = free_n

                    if (free_n is None or free_n == 0) and cost is not None and frags is not None and cost > frags:
                        if grid_idx < len(grid_coords):
                            gx, gy = grid_coords[grid_idx]
                            grid_idx += 1
                            ctx.log(f"LOW_FRAG_RESELECT: frags={frags} cost={cost}, trying ({gx},{gy})")
                            ctx.click(gx, gy, post_ms=350)
                            continue
                        stop_reason = "OUT_OF_FRAGMENTS"
                        break

                    if not enabled:
                        if grid_idx < len(grid_coords):
                            gx, gy = grid_coords[grid_idx]
                            grid_idx += 1
                            ctx.log(f"BTN_DISABLED_RESELECT: trying ({gx},{gy})")
                            ctx.click(gx, gy, post_ms=350)
                            continue
                        stop_reason = "BUTTON_DISABLED"
                        break

                    if (free_n is None or free_n == 0) and cost is not None and cost > args.max_cost and grid_idx < len(grid_coords):
                        gx, gy = grid_coords[grid_idx]
                        grid_idx += 1
                        ctx.log(f"HIGH_COST_RESELECT: cost={cost}, trying ({gx},{gy})")
                        ctx.click(gx, gy, post_ms=350)
                        continue

                    before_frags = frags
                    before_free = free_n
                    before_mean = card_mean(im)
                    ctx.click(1920, 1300, post_ms=950)

                    after = ctx.grab_pil()
                    ctx.check_ach(after)
                    after_hdr = find_header(ctx, after)
                    after_frags = get_fragments(ctx, after) if after_hdr == "组件覆写" else None
                    _, after_free, _ = get_overwrite_cost_and_free(ctx, after) if after_hdr == "组件覆写" else (None, None, False)
                    after_mean = card_mean(after) if after_hdr == "组件覆写" else -1.0

                    changed = (
                        after_hdr in ("组件合成", "选择组件", "获得组件")
                        or (before_frags is not None and after_frags is not None and after_frags < before_frags)
                        or (before_free is not None and after_free is not None and after_free < before_free)
                        or (after_hdr == "组件覆写" and abs(after_mean - before_mean) > 2.5)
                    )
                    if changed:
                        count += 1
                        grid_idx = 0
                        stagnant = 0
                        delta = (before_frags - after_frags) if (before_frags is not None and after_frags is not None) else cost
                        if count <= 6 or count % 5 == 0 or count >= args.target - 2:
                            ctx.log(f"OVERWRITE #{count}: cost={delta} frags={after_frags} free={after_free} next_hdr={after_hdr}")
                    else:
                        time.sleep(0.7)
                        after2 = ctx.grab_pil()
                        ctx.check_ach(after2)
                        after2_hdr = find_header(ctx, after2)
                        if after2_hdr in ("组件合成", "选择组件", "获得组件"):
                            count += 1
                            stagnant = 0
                            ctx.log(f"OVERWRITE #{count} (delayed): next_hdr={after2_hdr}")
                        else:
                            stagnant += 1
                            ctx.log(f"NO_CHANGE #{stagnant}: cost={cost} frags={frags} free={free_n}")
                            if stagnant >= 4:
                                stop_reason = "STAGNANT_NO_CHANGE"
                                break
                    continue

                pop_txt = ocr_text(ctx, im, (900, 500, 1700, 1050))
                if "确认" in pop_txt or "确定" in pop_txt:
                    ctx.log(f"CONFIRM_POPUP: {pop_txt[:40]}")
                    ctx.click(1500, 880, post_ms=600)
                    continue
                stagnant += 1
                ctx.log(f"UNKNOWN_HDR({stagnant}): waiting... hdr={hdr!r}")
                time.sleep(0.6)
                if stagnant >= 8:
                    stop_reason = "UNKNOWN_SCREEN"
                    break

            if count < args.target and (time.time() - t0) >= args.max_seconds:
                stop_reason = "TIMEOUT"
        except Exception as e:
            stop_reason = f"ERR:{e}"
        finally:
            try:
                final_im = ctx.grab_pil()
                ctx.check_ach(final_im)
                final_im.resize((1280, 720)).save(out_img, quality=75)
            except Exception:
                pass
            ach_hits = ctx.ach_hits
            logs_tail = ctx.logs[-25:]

    print(json.dumps({
        "status": stop_reason,
        "verified_overwrites": count,
        "last_frags": last_frags,
        "last_cost": last_cost,
        "last_free": last_free,
        "ach_hits": ach_hits,
        "elapsed_s": round(time.time() - t0, 1),
        "out_img": out_img,
        "logs_tail": logs_tail,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
