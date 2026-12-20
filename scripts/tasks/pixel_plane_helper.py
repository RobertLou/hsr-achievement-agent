"""
Template-driven UI Finite State Machine for Honkai: Star Rail 4.3 minigame achievement:
  "全机型制霸" (4055312 — win a match with every aircraft in 像素飞机大乱斗).

Strategy verified across 3 Bilibili videos:
- Select Stage 1 ("街头比拼", 2000 pts, only 5 short auto-battle rounds).
- Cycle through aircraft slots 6 -> 1 (most players only miss Slot #6, the custom yellow/black jet!).
- In each rest shop, buy highlighted/recommended items, then click "迎战" (Battle).
- Wait silently during auto-battle until next shop or match-clear screen.

Workflow:
  1. Capture small UI button templates once in-game (works without Admin):
       python scripts/tasks/pixel_plane_helper.py --capture stage1 --rect 180,980,260,140
       python scripts/tasks/pixel_plane_helper.py --capture start_match --rect 1800,1220,420,120
       python scripts/tasks/pixel_plane_helper.py --capture battle_btn --rect 1980,1220,420,130
       python scripts/tasks/pixel_plane_helper.py --capture continue_btn --rect 980,1180,600,150
  2. Run FSM (requires Admin + 崩坏：星穹铁道 foreground):
       python scripts/tasks/pixel_plane_helper.py --run --planes 6,5,4,3,2,1
  3. Dry-run state inspector (no clicks, safe anytime):
       python scripts/tasks/pixel_plane_helper.py --inspect
"""
import argparse
import ctypes
import json
import os
import sys
import time
import cv2
import numpy as np

TOOLS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from win_capture import FastScreenGrabber, get_screen_size, is_admin, is_hsr_foreground

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TPL_DIR = os.path.join(SCRIPT_DIR, "templates", "pixel_plane")

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

# Relative coordinates (2560x1440 normalized) verified from storyboard 1_BV1xw7C6kEvr.jpg #11:
# Bottom row of 6 aircraft slots in aircraft selection screen
PLANE_SLOTS_NORM = {
    1: (0.275, 0.835),
    2: (0.360, 0.835),
    3: (0.445, 0.835),
    4: (0.530, 0.835),
    5: (0.615, 0.835),
    6: (0.700, 0.835),
}

# Relative coordinates for typical 3-4 shop item cards (to click recommended / affordable cards)
SHOP_CARDS_NORM = [
    (0.32, 0.56),
    (0.45, 0.56),
    (0.58, 0.56),
    (0.71, 0.56),
]


def click_xy(x: int, y: int, hold_ms: int = 60):
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    time.sleep(0.04)
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(hold_ms / 1000.0)
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def load_templates() -> dict[str, np.ndarray]:
    tpls = {}
    if not os.path.isdir(TPL_DIR):
        return tpls
    for fn in os.listdir(TPL_DIR):
        if fn.lower().endswith(".png"):
            name = os.path.splitext(fn)[0]
            img = cv2.imdecode(np.fromfile(os.path.join(TPL_DIR, fn), dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                tpls[name] = img
    return tpls


def match_template(screen_bgr: np.ndarray, tpl_bgr: np.ndarray, threshold: float = 0.80):
    res = cv2.matchTemplate(screen_bgr, tpl_bgr, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if max_val >= threshold:
        th, tw = tpl_bgr.shape[:2]
        return float(max_val), (max_loc[0] + tw // 2, max_loc[1] + th // 2)
    return float(max_val), None


def capture_template(name: str, rect_str: str):
    x, y, w, h = [int(v.strip()) for v in rect_str.split(",")]
    os.makedirs(TPL_DIR, exist_ok=True)
    with FastScreenGrabber((x, y, w, h)) as grabber:
        crop = grabber.grab()
    out = os.path.join(TPL_DIR, f"{name}.png")
    ok, buf = cv2.imencode(".png", crop)
    if ok:
        buf.tofile(out)
    print(f"CAPTURED template '{name}' -> {out} ({w}x{h})")


def inspect_once():
    tpls = load_templates()
    with FastScreenGrabber() as grabber:
        screen = grabber.grab()
    scores = {}
    for name, tpl in tpls.items():
        val, center = match_template(screen, tpl, threshold=0.78)
        scores[name] = {"score": round(val, 3), "matched_center": center}
    print(json.dumps({
        "is_admin": is_admin(),
        "is_hsr_foreground": is_hsr_foreground(),
        "screen_size": list(get_screen_size()),
        "templates_loaded": list(tpls.keys()),
        "matches": scores,
    }, ensure_ascii=False, indent=2))


def run_fsm(planes: list[int], threshold: float, max_minutes: float):
    if not is_admin():
        raise RuntimeError("ERR:NOT_ADMIN — --run requires Administrator privileges for StarRail input.")
    tpls = load_templates()
    required = {"stage1", "start_match", "battle_btn", "continue_btn"}
    missing = required - set(tpls.keys())
    if missing:
        raise RuntimeError(f"Missing templates in {TPL_DIR}: {sorted(missing)}. Capture them with --capture first.")

    sw, sh = get_screen_size()
    queue = list(planes)
    current_plane = queue.pop(0)
    t0 = time.perf_counter()
    print(f"Starting Pixel Plane FSM | plane_queue={[current_plane] + queue} | max={max_minutes}m")

    with FastScreenGrabber() as grabber:
        while time.perf_counter() - t0 < max_minutes * 60.0:
            if not is_hsr_foreground():
                time.sleep(0.5)
                continue

            screen = grabber.grab()
            m_stage = match_template(screen, tpls["stage1"], threshold)
            m_start = match_template(screen, tpls["start_match"], threshold)
            m_battle = match_template(screen, tpls["battle_btn"], threshold)
            m_cont = match_template(screen, tpls["continue_btn"], threshold)

            if m_cont[1]:
                print(f"[DONE/NEXT] Clicking continue ({m_cont[0]:.2f}) | finished plane #{current_plane}")
                click_xy(*m_cont[1])
                time.sleep(1.5)
                if not queue:
                    print("ALL_PLANES_COMPLETED")
                    return
                current_plane = queue.pop(0)
                print(f"Advancing to next plane #{current_plane}")
            elif m_start[1]:
                px_n, py_n = PLANE_SLOTS_NORM[current_plane]
                print(f"[SELECT_PLANE] Selecting plane #{current_plane} then clicking start ({m_start[0]:.2f})")
                click_xy(int(sw * px_n), int(sh * py_n))
                time.sleep(0.4)
                click_xy(*m_start[1])
                time.sleep(1.8)
            elif m_stage[1]:
                print(f"[STAGE_MAP] Clicking Stage 1 街头比拼 ({m_stage[0]:.2f})")
                click_xy(*m_stage[1])
                time.sleep(0.8)
            elif m_battle[1]:
                print(f"[SHOP] Buying recommended cards & launching battle ({m_battle[0]:.2f})")
                if "rec_badge" in tpls:
                    res = cv2.matchTemplate(screen, tpls["rec_badge"], cv2.TM_CCOEFF_NORMED)
                    ys, xs = np.where(res >= threshold)
                    clicked = []
                    for y, x in zip(ys, xs):
                        if all(abs(x - cx) > 90 for cx, _ in clicked):
                            click_xy(int(x + 30), int(y + 60))
                            clicked.append((x, y))
                            time.sleep(0.35)
                else:
                    for cx_n, cy_n in SHOP_CARDS_NORM[:2]:
                        click_xy(int(sw * cx_n), int(sh * cy_n))
                        time.sleep(0.3)
                time.sleep(0.3)
                click_xy(*m_battle[1])
                time.sleep(2.5)
            else:
                # Auto-battle or transition in progress
                time.sleep(1.5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", default="", help="Capture named template (stage1/start_match/battle_btn/continue_btn/rec_badge)")
    parser.add_argument("--rect", default="", help="x,y,w,h rectangle for --capture")
    parser.add_argument("--inspect", action="store_true", help="Print live template match scores without clicking")
    parser.add_argument("--run", action="store_true", help="Run the FSM loop")
    parser.add_argument("--planes", default="6,5,4,3,2,1", help="Comma-separated plane slots 1..6 to clear")
    parser.add_argument("--threshold", type=float, default=0.80, help="Template match confidence threshold")
    parser.add_argument("--max-minutes", type=float, default=20.0, help="Safety timeout")
    args = parser.parse_args()

    if args.capture:
        if not args.rect:
            raise SystemExit("--rect x,y,w,h is required with --capture")
        capture_template(args.capture, args.rect)
    elif args.inspect:
        inspect_once()
    elif args.run:
        planes = [int(v.strip()) for v in args.planes.split(",") if v.strip()]
        run_fsm(planes, args.threshold, args.max_minutes)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
