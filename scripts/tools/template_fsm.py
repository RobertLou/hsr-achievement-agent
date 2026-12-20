"""
45-line reference template for writing custom HSR minigame micro-state-machines
(e.g. 又上骰了！战力党！, 美梦往事, 宇宙家装指南, 模拟宇宙事件连点).

Copy this file to scripts/tasks/<name>_auto.py, customize RULES, and run:
  python scripts/tasks/<name>_auto.py
"""
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from loop_runner import OCRRule, find_text, run_ocr_fsm


def click_matched(keywords, x_range=None, y_range=None, post_ms=800, label="CLICK"):
    def _act(ctx, items, _txt, _im):
        hit = find_text(items, keywords, x_range=x_range, y_range=y_range)
        if hit:
            t, cx, cy, _ = hit
            ctx.log(f"{label}: {t!r} -> ({cx},{cy})")
            ctx.click(cx, cy, post_ms=post_ms)
        return None
    return _act


RULES = [
    # 1. Stop cleanly once returned to lobby
    OCRRule(
        name="lobby_exit",
        match=lambda items, txt, _: ("开始挑战" in txt or "进入关卡" in txt) and "结算" not in txt,
        action=lambda ctx, *_: "STOP:BACK_IN_LOBBY",
    ),
    # 2. Dismiss popups / blank-area modals
    OCRRule(
        name="dismiss_modal",
        match=lambda items, txt, _: any(k in txt for k in ("点击空白处", "点击继续", "点击屏幕")),
        action=click_matched(["点击空白处", "点击继续", "点击屏幕"], post_ms=650, label="DISMISS"),
    ),
    # 3. Confirm settlement / next step buttons
    OCRRule(
        name="confirm_btn",
        match=lambda items, txt, _: find_text(items, ["确认", "继续", "下一步", "结束回合"], y_range=(900, 1400)) is not None,
        action=click_matched(["确认", "继续", "下一步", "结束回合"], y_range=(900, 1400), post_ms=900, label="CONFIRM"),
    ),
]


if __name__ == "__main__":
    result = run_ocr_fsm(RULES, max_steps=160, max_seconds=240, max_unknown=8, stop_on_ach=False)
    print(json.dumps(result, ensure_ascii=False, indent=2))
