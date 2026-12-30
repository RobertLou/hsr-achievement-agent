"""
Currency Wars (货币战争 · 超频博弈 A0) local RapidOCR Boss Faction Reroll Hunter.

Zero-LLM-token state machine that loops from 本场对局首领 (or CW hub / 1-1 prep):
  BOSS_PREVIEW -> (check Card 1 / Card 2 / Card 3 OCR) -> if matched, STOP!
  Else: 下一步 -> 投资环境 确认 -> 1-1 Esc -> 放弃并结算 -> settlement -> 超频博弈 A0 开始对局 -> repeat.

Safety guardrails:
  - Uses nav_ctrl.ensure_can_control() before EVERY click/key (strict foreground lock + admin check).
  - Never clicks any UI element containing "领取".
  - Hard roll cap (--max-rolls) and wall-clock timeout (--timeout-s).

Usage:
  python scripts/tasks/cw_reroll_hunt.py --keywords 金筹,砂金,博弈资本 --cards 1,2 --max-rolls 30
  python scripts/tasks/cw_reroll_hunt.py --keywords 邪愿,莲华,极乐 --cards 1,2,3 --max-rolls 25
"""
import argparse
import json
import os
import sys
import time
import numpy as np
from PIL import ImageGrab

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TASK_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TASK_DIR)
TOOLS_DIR = os.path.join(SCRIPTS_DIR, "tools")
for p in (SCRIPTS_DIR, TOOLS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import nav_ctrl
from rapidocr_onnxruntime import RapidOCR

_OCR = None


def get_ocr():
    global _OCR
    if _OCR is None:
        _OCR = RapidOCR()
    return _OCR


def ocr_screen():
    """Capture 2560x1440 screen, downscale 2x for 3-4x faster RapidOCR, and return 2560x1440 coords."""
    im = ImageGrab.grab()
    w, h = im.size
    sw, sh = w // 2, h // 2
    small = im.resize((sw, sh))
    res, _ = get_ocr()(np.array(small))
    items = []
    for r in (res or []):
        box, txt = r[0], str(r[1]).strip()
        xs = [p[0] * 2 for p in box]
        ys = [p[1] * 2 for p in box]
        x1, x2 = int(min(xs)), int(max(xs))
        y1, y2 = int(min(ys)), int(max(ys))
        items.append((txt, (x1 + x2) // 2, (y1 + y2) // 2, x1, y1, x2, y2))
    return items


def find_box(items, substrings, min_x=0, max_x=2560, min_y=0, max_y=1440):
    for txt, cx, cy, x1, y1, x2, y2 in items:
        if "领取" in txt:
            continue
        if not (min_x <= cx <= max_x and min_y <= cy <= max_y):
            continue
        for sub in substrings:
            if sub in txt:
                return (txt, cx, cy)
    return None


def safe_click(x: int, y: int, sleep_s: float = 0.8):
    nav_ctrl.ensure_can_control()
    nav_ctrl.click_at(int(x), int(y))
    if sleep_s > 0:
        time.sleep(sleep_s)


def safe_key(k: str, sleep_s: float = 0.7):
    nav_ctrl.ensure_can_control()
    nav_ctrl.key_hold(k, 80)
    if sleep_s > 0:
        time.sleep(sleep_s)


def parse_boss_cards(items):
    """Extract Card 1 (1-6), Card 2 (2-5), Card 3 (3-x) faction strings on 本场对局首领."""
    c1, c2, c3 = [], [], []
    for txt, cx, cy, x1, y1, x2, y2 in items:
        if 915 <= cy <= 1050:
            if 180 <= cx < 570:
                c1.append(txt)
            elif 570 <= cx < 950:
                c2.append(txt)
            elif 950 <= cx < 1380:
                c3.append(txt)
    return "".join(c1), "".join(c2), "".join(c3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keywords", default="金筹,砂金,博弈资本", help="Comma-separated target faction substrings for --cards")
    ap.add_argument("--card3-keywords", default="", help="Optional comma-separated keywords that ALSO match Card 3 (3-x)")
    ap.add_argument("--cards", default="1,2", help="Allowed boss card indices for --keywords (1=1-6, 2=2-5, 3=3-x)")
    ap.add_argument("--max-rolls", type=int, default=30)
    ap.add_argument("--timeout-s", type=int, default=300)
    ap.add_argument("--dry-run", action="store_true", help="Inspect current screen once and exit")
    args = ap.parse_args()

    keywords = [k.strip() for k in args.keywords.split(",") if k.strip()]
    card3_keywords = [k.strip() for k in args.card3_keywords.split(",") if k.strip()]
    allowed_cards = {int(c.strip()) for c in args.cards.split(",") if c.strip()}

    t0 = time.time()
    rolls = 0
    unknown_streak = 0
    last_boss_sig = None
    last_state = None
    same_state_streak = 0

    def note_state(st: str):
        nonlocal last_state, same_state_streak
        if st == last_state:
            same_state_streak += 1
        else:
            last_state = st
            same_state_streak = 1
            print(f"  -> state={st}", flush=True)
        return same_state_streak

    while True:
        if time.time() - t0 > args.timeout_s:
            print(json.dumps({"status": "TIMEOUT", "rolls": rolls, "last_state": last_state}, ensure_ascii=False))
            return 2

        try:
            nav_ctrl.ensure_can_control()
        except Exception as e:
            print(json.dumps({"status": "ABORT", "error": str(e), "rolls": rolls}, ensure_ascii=False))
            return 3

        items = ocr_screen()
        all_txt = " | ".join(it[0] for it in items)

        if args.dry_run:
            c1, c2, c3 = parse_boss_cards(items)
            print(json.dumps({"c1": c1, "c2": c2, "c3": c3, "items": [(t, cx, cy) for t, cx, cy, *_ in items]}, ensure_ascii=False))
            return 0

        # 1. Boss Preview Screen (STRICTLY 本场对局首领 only — 本局奇遇 also appears on settlement!)
        if find_box(items, ["本场对局首领"]) is not None:
            unknown_streak = 0
            if note_state("BOSS_PREVIEW") >= 6:
                print(json.dumps({"status": "STUCK", "state": "BOSS_PREVIEW", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            c1, c2, c3 = parse_boss_cards(items)
            if not (c1 or c2 or c3):
                # Cards still fading in — wait before reading or clicking 下一步
                time.sleep(0.9)
                continue
            cards_map = {1: c1, 2: c2, 3: c3}
            sig = (c1, c2, c3)
            if sig != last_boss_sig:
                rolls += 1
                last_boss_sig = sig
                print(f"[Roll #{rolls:02d}] 1-6={c1 or '?'} | 2-5={c2 or '?'} | 3-x={c3 or '?'}", flush=True)

            # Check target match on allowed cards + optional card3_keywords on card 3
            for idx in sorted(allowed_cards):
                val = cards_map.get(idx, "")
                for kw in keywords:
                    if kw in val:
                        print(json.dumps({
                            "status": "MATCH_FOUND",
                            "rolls": rolls,
                            "matched_card": idx,
                            "matched_keyword": kw,
                            "cards": {"1-6": c1, "2-5": c2, "3-x": c3},
                            "elapsed_s": round(time.time() - t0, 1),
                        }, ensure_ascii=False), flush=True)
                        return 0
            if card3_keywords:
                val3 = cards_map.get(3, "")
                for kw in card3_keywords:
                    if kw in val3:
                        print(json.dumps({
                            "status": "MATCH_FOUND",
                            "rolls": rolls,
                            "matched_card": 3,
                            "matched_keyword": kw,
                            "cards": {"1-6": c1, "2-5": c2, "3-x": c3},
                            "elapsed_s": round(time.time() - t0, 1),
                        }, ensure_ascii=False), flush=True)
                        return 0

            if rolls >= args.max_rolls:
                print(json.dumps({
                    "status": "MAX_ROLLS_REACHED",
                    "rolls": rolls,
                    "cards": {"1-6": c1, "2-5": c2, "3-x": c3},
                }, ensure_ascii=False), flush=True)
                return 1

            nxt = find_box(items, ["下一步"], min_x=1500, min_y=1150)
            cx, cy = (nxt[1], nxt[2]) if nxt else (1860, 1295)
            safe_click(cx, cy, sleep_s=1.8)
            continue

        # 2. Exit Menu (放弃并结算)
        ab = find_box(items, ["放弃并结算"])
        if ab is not None:
            unknown_streak = 0
            last_boss_sig = None
            if note_state("EXIT_MENU") >= 6:
                print(json.dumps({"status": "STUCK", "state": "EXIT_MENU", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            safe_click(ab[1], ab[2], sleep_s=3.2)
            continue

        # 3. Investment Environment (投资环境 / 选择投资环境, exclude settlement summary)
        if find_box(items, ["投资环境", "选择投资"]) is not None and find_box(items, ["对局未完成", "下一页", "我的阵容"]) is None:
            unknown_streak = 0
            if note_state("INVEST_ENV") >= 6:
                print(json.dumps({"status": "STUCK", "state": "INVEST_ENV", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            # Must select one of the 3 cards first before 确认 activates!
            safe_click(1280, 620, sleep_s=0.5)
            cf = find_box(items, ["确认"], min_x=1100, min_y=1150)
            cx, cy = (cf[1], cf[2]) if cf else (1443, 1311)
            safe_click(cx, cy, sleep_s=3.5)
            continue

        # 4. Difficulty / Start Screen (开始对局)
        overclock = find_box(items, ["超频博弈", "超频博奔", "超频博"])
        standard = find_box(items, ["标准博弈", "标准博奔", "标准博"])
        start_btn = find_box(items, ["开始对局"], min_x=1700, min_y=1100)
        if start_btn is not None:
            unknown_streak = 0
            if note_state("CW_START") >= 6:
                print(json.dumps({"status": "STUCK", "state": "CW_START", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            if standard is not None and overclock is None:
                safe_key("esc", sleep_s=1.0)
                continue
            safe_click(start_btn[1], start_btn[2], sleep_s=3.5)
            continue

        # 5. Mode Select Screen (超频博 + 标准博, with 进入... button at bottom right)
        if overclock is not None and standard is not None and find_box(items, ["对局未完成", "下一页"]) is None:
            unknown_streak = 0
            if note_state("CW_MODE_SELECT") >= 6:
                print(json.dumps({"status": "STUCK", "state": "CW_MODE_SELECT", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            # Always click Overclock tab on left (x<600) first, then bottom-right Enter button
            oc_left = find_box(items, ["超频博弈", "超频博奔", "超频博"], max_x=600)
            oc_x, oc_y = (oc_left[1], oc_left[2]) if oc_left else (203, 559)
            safe_click(oc_x, oc_y, sleep_s=0.6)
            go = find_box(items, ["进入超频", "进入标准", "进入"], min_x=1600, min_y=1150)
            cx, cy = (go[1], go[2]) if go else (2183, 1279)
            safe_click(cx, cy, sleep_s=1.5)
            continue

        # 6. Currency Wars Main Hub (开始「货币战争』 / 进入超频博弈)
        enter_hub = find_box(items, ["货币战争", "开始挑战", "进入超频", "进入标准"], min_x=1600, min_y=1100)
        if enter_hub is not None:
            unknown_streak = 0
            if note_state("CW_HUB") >= 6:
                print(json.dumps({"status": "STUCK", "state": "CW_HUB", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            safe_click(enter_hub[1], enter_hub[2], sleep_s=1.5)
            continue

        # 7. Settlement / Continue screens (对局未完成 / 挑战失败 / 对局评价 / 下一页 / 点击空白处继续)
        settle = find_box(items, ["点击空白处", "对局未完成", "对局结算", "本次结算", "挑战失败", "对局评价", "下一页", "结算"], min_y=100)
        if settle is not None and find_box(items, ["出战", "购买经验"]) is None:
            unknown_streak = 0
            if note_state("SETTLEMENT") >= 10:
                print(json.dumps({"status": "STUCK", "state": "SETTLEMENT", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            cont = find_box(items, ["下一页", "下一步", "继续", "确认", "完成", "返回"], min_x=900, max_x=2400, min_y=950)
            cx, cy = (cont[1], cont[2]) if cont else (1280, 1140)
            safe_click(cx, cy, sleep_s=1.0)
            continue

        # 8. Prep Board / 1-1 Encounter / Shop popup -> dismiss modal first, then Esc to open exit menu
        # Exclude Phone Menu ("梦境护照", "开拓等级") so we never mash Esc on Phone Menu!
        if (
            find_box(items, ["出战", "购买经验", "备战", "羁绊", "特邀", "投资策略", "刷新", "1-1"]) is not None
            and find_box(items, ["梦境护照", "开拓等级", "均衡等级"]) is None
        ):
            unknown_streak = 0
            st_cnt = note_state("PREP_BOARD")
            if st_cnt >= 8:
                print(json.dumps({"status": "STUCK", "state": "PREP_BOARD", "rolls": rolls, "ocr": all_txt[:300]}, ensure_ascii=False))
                return 4
            if find_box(items, ["点击空白处"]) is not None:
                safe_click(1280, 1140, sleep_s=0.9)
            elif st_cnt % 2 == 0:
                safe_click(95, 75, sleep_s=0.9)
            else:
                safe_key("esc", sleep_s=0.9)
            continue

        # 9. Confirm abandon modal if any
        if find_box(items, ["是否放弃", "放弃当前"]) is not None:
            cf = find_box(items, ["确认", "确定"], min_y=700)
            if cf:
                unknown_streak = 0
                note_state("CONFIRM_ABANDON")
                safe_click(cf[1], cf[2], sleep_s=3.8)
                continue

        # 10. Unknown / loading transition
        unknown_streak += 1
        if unknown_streak in (4, 8):
            safe_click(1280, 1140, sleep_s=1.0)
        elif unknown_streak in (6, 10):
            safe_key("esc", sleep_s=0.9)
        elif unknown_streak >= 14:
            print(json.dumps({
                "status": "UNKNOWN_STUCK",
                "rolls": rolls,
                "ocr_sample": all_txt[:300],
            }, ensure_ascii=False), flush=True)
            return 4
        else:
            time.sleep(1.0)


if __name__ == "__main__":
    sys.exit(main())
