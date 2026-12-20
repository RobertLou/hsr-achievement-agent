import ctypes
import json
import os
import subprocess
import sys
import time
import numpy as np
from PIL import ImageGrab
from rapidocr_onnxruntime import RapidOCR

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ctypes.windll.user32.SetProcessDPIAware()
ocr = RapidOCR()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAV = os.path.join(ROOT, "scripts", "nav_ctrl.py")
OBS = os.path.join(ROOT, "scripts", "observe.py")


def nav_click(x: int, y: int, sleep_ms: int = 800):
    args = ["python", NAV, f"click:{int(x)},{int(y)}", f"sleep:{sleep_ms}"]
    res = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    out = res.stdout.strip()
    if res.returncode != 0 or "ERR:NOT_FOREGROUND" in out:
        raise RuntimeError(f"NAV_FAIL: rc={res.returncode} out={out} err={res.stderr.strip()}")
    return out


def nav_drag(x1: int, y1: int, x2: int, y2: int, dur_ms: int = 550, sleep_ms: int = 700):
    args = ["python", NAV, f"drag:{int(x1)},{int(y1)},{int(x2)},{int(y2)},{int(dur_ms)}", f"sleep:{sleep_ms}"]
    res = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    out = res.stdout.strip()
    if res.returncode != 0 or "ERR:NOT_FOREGROUND" in out:
        raise RuntimeError(f"NAV_FAIL: rc={res.returncode} out={out} err={res.stderr.strip()}")
    return out


def scan_screen():
    im = ImageGrab.grab()
    w, h = im.size
    small = im.resize((1280, 720))
    sx, sy = w / 1280.0, h / 720.0
    res, _ = ocr(np.array(small))
    items = []
    if res:
        for box, txt, conf in res:
            if float(conf) >= 0.40 and txt.strip():
                cx = int((sum(p[0] for p in box) / 4.0) * sx)
                cy = int((sum(p[1] for p in box) / 4.0) * sy)
                items.append((txt.strip(), cx, cy))
    return items


def main():
    t0 = time.time()
    ach_seen = False
    champion_seen = False
    logs = []
    step = 0
    unknown_streak = 0
    sell_slots = [1030, 1150, 1270, 1390, 1510, 1630]
    sell_idx = 0

    while step < 180 and (time.time() - t0) < 180:
        step += 1
        items = scan_screen()
        all_txt = " | ".join(t for t, _, _ in items)

        if "全机型制霸" in all_txt or "达成成就" in all_txt:
            ach_seen = True
            logs.append(f"[{step}] ACHIEVEMENT_POPUP: {all_txt[:220]}")

        if "最终生还" in all_txt:
            champion_seen = True
            logs.append(f"[{step}] CHAMPION_SEEN: {all_txt[:220]}")

        top_title = " ".join(t for t, cx, cy in items if cx < 600 and cy < 200)
        br_btns = [(t, cx, cy) for t, cx, cy in items if cx > 2100 and cy > 1180]
        br_txt = " ".join(t for t, _, _ in br_btns)
        cont_btns = [(t, cx, cy) for t, cx, cy in items if cx > 1750 and 1080 < cy < 1250]
        cont_txt = " ".join(t for t, _, _ in cont_btns)
        center_big = " ".join(t for t, cx, cy in items if 650 < cx < 1900 and cy < 340)
        mid_res = " ".join(t for t, cx, cy in items if cx > 1500 and cy < 350)

        # Activity main lobby check (stop cleanly once back in lobby)
        if ("开始挑战" in all_txt or "开始游戏" in all_txt) and "当前区段" not in all_txt and "最终" not in all_txt and "结算" not in all_txt:
            logs.append(f"[{step}] BACK_IN_LOBBY: {all_txt[:220]}")
            break

        # Click blank / upgrade success modal
        blank_btns = [(t, cx, cy) for t, cx, cy in items if "点击空白处" in t or "点击继续" in t or "点击屏幕" in t]
        if blank_btns or "升级成功" in all_txt:
            bx, by = (blank_btns[0][1], blank_btns[0][2]) if blank_btns else (700, 1380)
            logs.append(f"[{step}] DISMISS_MODAL -> click ({bx},{by})")
            nav_click(bx, by, 900)
            unknown_streak = 0
            continue

        # Segment transition button: 进入下一区段
        next_seg = [(t, cx, cy) for t, cx, cy in items if "进入下一区段" in t or "下一区段" in t]
        if next_seg:
            _, cx, cy = next_seg[0]
            logs.append(f"[{step}] NEXT_SEG -> click ({cx},{cy})")
            nav_click(cx, cy, 1800)
            unknown_streak = 0
            continue

        if "继续推进" in cont_txt or "大获全胜" in mid_res or "遗憾落败" in mid_res:
            logs.append(f"[{step}] BATTLE_RESULT ({top_title}): {mid_res} -> click cont (2060,1170)")
            nav_click(2060, 1170, 1400)
            unknown_streak = 0
            continue

        # Inventory full when acquiring equipment: drag a bottom slot to bottom-right sell area (2320,1270)
        if "容量已满" in all_txt or "出售一件装备" in all_txt:
            sx = sell_slots[sell_idx % len(sell_slots)]
            sell_idx += 1
            logs.append(f"[{step}] FULL_INVENTORY ({top_title}): drag ({sx},1270)->(2320,1270) to sell")
            nav_drag(sx, 1270, 2320, 1270, 550, 800)
            unknown_streak = 0
            continue

        if "确认" in br_txt or "获取装备" in center_big:
            logs.append(f"[{step}] CONFIRM ({top_title}): {center_big} | {br_txt} -> click (2320,1270)")
            nav_click(2320, 1270, 1400)
            unknown_streak = 0
            continue

        if ("提示" in all_txt and "确认" in all_txt and "取消" in all_txt) or "装备容量未满" in all_txt or "是否开始战斗" in all_txt or "是否继续推进" in all_txt:
            conf = [(t, cx, cy) for t, cx, cy in items if "确认" in t and 750 < cy < 1000]
            cx, cy = (conf[0][1], conf[0][2]) if conf else (1680, 880)
            logs.append(f"[{step}] CONFIRM_PROMPT ({all_txt[:80]}) -> click ({cx},{cy})")
            nav_click(cx, cy, 2000)
            unknown_streak = 0
            continue

        if "迎战" in br_txt or "突袭节点" in top_title:
            logs.append(f"[{step}] START_COMBAT ({top_title}) -> click (2320,1270)")
            nav_click(2320, 1270, 1800)
            unknown_streak = 0
            continue

        if "售货站台" in top_title:
            if "10/10" in all_txt or "容量已满" in all_txt:
                logs.append(f"[{step}] SHOP_FULL ({top_title}): inventory 10/10, skip buying & advance")
            else:
                logs.append(f"[{step}] SHOP ({top_title}): buy mid/left/right (+dismiss) & advance")
                for bx in (1710, 1190, 2230):
                    nav_click(bx, 880, 400)
                    nav_click(700, 1380, 250)
            nav_click(2320, 1270, 1400)
            unknown_streak = 0
            continue

        if "站台" in top_title or "推进" in br_txt:
            up_btns = [(t, cx, cy) for t, cx, cy in items if any(k in t for k in ("升级", "强化", "维修", "领取", "购买")) and cx > 900 and 350 < cy < 1150]
            if up_btns:
                _, ux, uy = up_btns[0]
                logs.append(f"[{step}] STATION_ACTION ({top_title}): click ({ux},{uy}) & advance")
                nav_click(ux, uy, 600)
                nav_click(700, 1380, 300)
            else:
                logs.append(f"[{step}] STATION_ADVANCE ({top_title}) -> click (2320,1270)")
            nav_click(2320, 1270, 1400)
            unknown_streak = 0
            continue

        if "休整节点" in top_title:
            cards = [(t, cx, cy) for t, cx, cy in items if cx > 1400 and 240 < cy < 1000]
            target = None
            for kw in ["售货站台", "突发事件", "补给站台", "商店", "站台"]:
                for t, cx, cy in cards:
                    if kw in t:
                        target = (t, cx, 560)
                        break
                if target:
                    break
            if not target and cards:
                t, cx, cy = cards[0]
                target = (t, cx, 560)
            if target:
                logs.append(f"[{step}] REST_NODE ({top_title}): pick {target}")
                nav_click(target[1], target[2], 1400)
            else:
                logs.append(f"[{step}] REST_NODE fallback (2000,560)")
                nav_click(2000, 560, 1400)
            unknown_streak = 0
            continue

        if "突发事件" in top_title:
            opts = [(t, cx, cy) for t, cx, cy in items if cx > 1450 and 400 < cy < 1040]
            chosen = None
            for kw in ["拾取装备", "装备", "金币", "最大生命", "护盾", "强化", "升级"]:
                for t, cx, cy in opts:
                    if kw in t:
                        chosen = (t, max(1650, min(2200, cx)), max(500, min(920, cy)))
                        break
                if chosen:
                    break
            if not chosen and opts:
                t, cx, cy = opts[0]
                chosen = (t, 1850, max(500, min(920, cy)))
            if chosen:
                logs.append(f"[{step}] EVENT ({top_title}): pick {chosen}")
                nav_click(chosen[1], chosen[2], 1400)
            else:
                logs.append(f"[{step}] EVENT fallback (1800,740)")
                nav_click(1800, 740, 1400)
            unknown_streak = 0
            continue

        # End-of-match settlement screens (e.g. 最终生还 / 排名 / 结算确认)
        if champion_seen or "最终排名" in all_txt or "积分" in all_txt or "结算" in all_txt:
            btns = [(t, cx, cy) for t, cx, cy in items if ("确认" in t or "继续" in t or "返回" in t or "确定" in t) and cy > 900]
            if btns:
                t, cx, cy = btns[0]
                logs.append(f"[{step}] SETTLEMENT_BTN: {t} -> click ({cx},{cy})")
                nav_click(cx, cy, 1500)
                unknown_streak = 0
                continue

        if br_btns:
            logs.append(f"[{step}] GENERIC_BR: {br_txt} -> click (2320,1270)")
            nav_click(2320, 1270, 1400)
            unknown_streak = 0
            continue

        # Combat detection
        if "/" in all_txt and ("图例" in all_txt or "100" in all_txt or "300" in all_txt or "700" in all_txt or "0" in all_txt):
            unknown_streak = 0
            time.sleep(3.5)
            continue

        unknown_streak += 1
        logs.append(f"[{step}] UNKNOWN ({unknown_streak}): {all_txt[:200]}")
        if unknown_streak >= 6:
            logs.append(f"[{step}] BREAK_ON_UNKNOWN")
            break
        time.sleep(3.0)

    subprocess.run(["python", OBS, "--save", "--json"], cwd=ROOT, capture_output=True)
    print(json.dumps({"steps": step, "elapsed_s": round(time.time() - t0, 1), "ach_seen": ach_seen, "champion_seen": champion_seen, "logs": logs[-40:]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
