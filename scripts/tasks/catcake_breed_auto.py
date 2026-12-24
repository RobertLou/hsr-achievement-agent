"""
Fast automated Life Oven (生命烘焙箱) breeder for 4052914 「午夜的孩子」 (3x 垃圾糕).

Precondition:
  - Game is inside 禁闭舱段 2层 「异宠拾遗 · 造物培育」 screen with both ordinary
    parents already loaded matching 垃圾糕 traits (灰壳 + 黑馅 + 目标花纹).

Verified 2560x1440 coordinates (2026-12-15 live test):
  - 开始培育: (1680, 1100)
  - 是否继续培育 确认: (1530, 880)
  - 发生突变: 垃圾材料槽 (990, 560), 忽略 (950, 1245), 投喂 (1620, 1245)
  - 收下造物: (1480, 1250)

Usage:
  python scripts/tasks/catcake_breed_auto.py --rounds 25 --goal 2
  python scripts/tasks/catcake_breed_auto.py --rounds 25 --goal 2 --feed-all-mutations
"""
import argparse
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from loop_runner import HSRLoopContext, find_text


def run_breeder(rounds: int = 25, goal: int = 2, feed_all: bool = False, max_seconds: int = 240) -> dict:
    t0 = time.time()
    completed = 0
    mutations_seen = 0
    mutations_fed = 0
    trash_cakes_gained = 0
    creations: list[str] = []
    stopped = "MAX_ROUNDS"

    with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
        ctx.ensure_safe()
        for r in range(1, rounds + 1):
            if (time.time() - t0) >= max_seconds:
                stopped = "MAX_SECONDS"
                break

            # 1. Click 开始培育
            ctx.click(1680, 1100, post_ms=900)

            # 2. Check if "继续培育" / "确认" modal appeared
            im = ctx.grab_pil()
            items = ctx.ocr_screen(im, scale=0.5, min_conf=0.45)
            all_txt = " | ".join(t for t, _, _, _ in items)
            if "继续培育" in all_txt or "确认" in all_txt:
                conf = find_text(items, ["确认"], x_range=(1300, 1800), y_range=(750, 1020))
                cx, cy = (conf[1], conf[2]) if conf else (1530, 880)
                ctx.click(cx, cy, post_ms=3600)
            elif "上限" in all_txt or "已满" in all_txt:
                stopped = "INVENTORY_FULL"
                ctx.log(f"Round {r}: inventory full -> {all_txt[:140]}")
                break
            else:
                time.sleep(3.4)

            # 3. Poll until either 发生突变 or 收下造物 appears (up to 8s)
            round_done = False
            for _ in range(12):
                im = ctx.grab_pil()
                items = ctx.ocr_screen(im, scale=0.5, min_conf=0.45)
                all_txt = " | ".join(t for t, _, _, _ in items)

                if "发生突变" in all_txt or "投喂" in all_txt:
                    mutations_seen += 1
                    # Detect Trash Bag (垃圾) by keyword or exact stack count (464/463/462/461)
                    mat = find_text(items, ["垃圾", "464", "463", "462", "461"], x_range=(450, 2100), y_range=(350, 1080))
                    is_trash = mat is not None or any(k in all_txt for k in ("垃圾", "纸袋", "垃圾桶", "废", "臭"))
                    ctx.log(f"R{r} MUTATION (is_trash={is_trash}, mat={mat}): {all_txt[:180]}")
                    if is_trash or feed_all:
                        mutations_fed += 1
                        if mat is not None:
                            ctx.click(mat[1], max(360, mat[2] - 55), post_ms=500)
                        feed_btn = find_text(items, ["投喂"], y_range=(1210, 1360))
                        fx, fy = (feed_btn[1], feed_btn[2]) if feed_btn else (1550, 1280)
                        ctx.click(fx, fy, post_ms=3600)
                    else:
                        ign = find_text(items, ["忽略"], y_range=(1210, 1360))
                        ix, iy = (ign[1], ign[2]) if ign else (950, 1245)
                        ctx.click(ix, iy, post_ms=2400)
                    continue

                recv = find_text(items, ["收下造物", "收下"], y_range=(1100, 1380))
                if recv or "新造物" in all_txt or "培育完成" in all_txt:
                    got_trash = "垃圾糕" in all_txt
                    if got_trash:
                        trash_cakes_gained += 1
                    # Extract creation name heuristic
                    creations.append("垃圾糕" if got_trash else all_txt[:60])
                    ctx.log(f"R{r} RESULT (trash={got_trash}, total_new={trash_cakes_gained}): {all_txt[:140]}")
                    rx, ry = (recv[1], recv[2]) if recv else (1480, 1250)
                    ctx.click(rx, ry, post_ms=1100)
                    # Extra click in case of rare-creation popup animation
                    if got_trash:
                        time.sleep(0.5)
                        im2 = ctx.grab_pil()
                        items2 = ctx.ocr_screen(im2, scale=0.5, min_conf=0.45)
                        r2 = find_text(items2, ["收下造物", "确认", "点击空白处"])
                        if r2:
                            ctx.click(r2[1], r2[2], post_ms=800)
                    completed += 1
                    round_done = True
                    break

                time.sleep(0.65)

            if not round_done:
                ctx.log(f"R{r}: timeout waiting for result -> {all_txt[:140]}")
                stopped = "ROUND_TIMEOUT"
                break

            if trash_cakes_gained >= goal:
                stopped = "GOAL_REACHED"
                break

        return {
            "ok": True,
            "stopped": stopped,
            "rounds_completed": completed,
            "mutations_seen": mutations_seen,
            "mutations_fed": mutations_fed,
            "trash_cakes_gained": trash_cakes_gained,
            "elapsed_s": round(time.time() - t0, 1),
            "logs": ctx.logs[-30:],
        }


def main():
    p = argparse.ArgumentParser(description="Automated Life Oven breeder for 垃圾糕 (4052914 午夜的孩子)")
    p.add_argument("--rounds", type=int, default=25, help="Max breeding rounds")
    p.add_argument("--goal", type=int, default=2, help="Stop once N new 垃圾糕 are bred")
    p.add_argument("--feed-all-mutations", action="store_true", help="Feed any mutation even if OCR misses 垃圾 keyword")
    p.add_argument("--max-seconds", type=int, default=240)
    args = p.parse_args()
    try:
        res = run_breeder(
            rounds=args.rounds,
            goal=args.goal,
            feed_all=args.feed_all_mutations,
            max_seconds=args.max_seconds,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
