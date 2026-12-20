"""又上骰了！战力党！ 剧情对战（再次对战→上阵卡牌）盲循环：每回合多次把骰子拖进「交换区域」刷 4055221。
用法: python scripts/tasks/dice_swap_auto.py <cycles>
坐标 (2560x1440)：骰子槽(选骰) 980/1134/1284/1434/1580,y965；确认使用 2360,1240；交换时我方骰子槽 1751/1901/2038,y912；
交换区域 1264,470；确认准备 2360,1230；战术卡商店结束购买 2381,954；剧情对话继续 1280,994。
遇到 achievement_banner 或 ERR 即停。
"""
import sys, time, subprocess, json, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NAV = os.path.join(ROOT, "scripts", "nav_ctrl.py")


def nav(*cmds, observe=False):
    args = [sys.executable, NAV, *cmds] + (["--observe"] if observe else [])
    r = subprocess.run(args, capture_output=True, text=True, cwd=ROOT)
    out = r.stdout.strip()
    if r.returncode != 0 or "NOT_FOREGROUND" in out:
        print("ABORT", out[-300:]); sys.exit(2)
    try:
        return json.loads(out)
    except Exception:
        return {}


def cycle():
    c = ["click:2381,954", "sleep:7000"]
    c += ["click:1434,970", "sleep:300", "click:1580,970", "sleep:300", "click:1284,970", "sleep:300", "click:2360,1240", "sleep:4000"]
    for _ in range(3):
        c += ["drag:1751,912,1264,470,450", "sleep:1300", "drag:1901,912,1264,470,450", "sleep:1300", "drag:2038,912,1264,470,450", "sleep:1300"]
    c += ["click:2360,1230", "sleep:9000"]
    return c


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    for i in range(n):
        res = nav(*cycle(), observe=True)
        ob = res.get("observe", {})
        print(i, ob.get("achievement_banner"), ob.get("combat", {}) and ob["combat"].get("our_turn"), flush=True)
        if ob.get("achievement_banner"):
            print("BANNER", ob["achievement_banner"]); break
