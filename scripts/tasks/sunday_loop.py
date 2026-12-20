"""Zero-steal manual loop for 4073701 (别了，七休日) on Diff I (2-man Luocha + Support Sunday).

Enforces auto_battle=False via keyboard shortcut `key:v`.
Luocha slot ONLY casts Skill `e` + confirm click (0 damage, -1 SP).
Sunday slot ONLY casts Basic Attack `q` (+1 SP, 100% of all damage).

Usage:
  python scripts/tasks/sunday_loop.py --luocha-slot 1 --sunday-slot 2 --max-s 300
"""
import argparse, json, subprocess, sys, time


def obs():
    r = subprocess.run([sys.executable, "scripts/observe.py", "--json"], capture_output=True, text=True, encoding="utf-8")
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {}


def nav(*a):
    subprocess.run([sys.executable, "scripts/nav_ctrl.py", *a], capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--luocha-slot", type=int, default=1)
    ap.add_argument("--sunday-slot", type=int, default=2)
    ap.add_argument("--max-s", type=int, default=300)
    args = ap.parse_args()

    miss = 0
    turns = 0
    t0 = time.time()
    while time.time() - t0 < args.max_s:
        o = obs()
        c = o.get("combat") or {}
        if not c.get("in_combat"):
            miss += 1
            if miss >= 5:
                print(f"out of combat after {turns} turns ({time.time()-t0:.1f}s)", flush=True)
                break
            time.sleep(1.5)
            continue
        miss = 0
        if c.get("auto_battle"):
            print("auto_battle=True -> pressing key:v to disable!", flush=True)
            nav("key:v", "sleep:800")
            continue
        if c.get("our_turn"):
            s = c.get("active_slot")
            turns += 1
            if s == args.luocha_slot:
                print(f"[#{turns}] Luocha (slot {s}) -> E heal (0 dmg)", flush=True)
                nav("key:e", "sleep:900", "click_img:410,200", "sleep:3000")
            elif s == args.sunday_slot:
                print(f"[#{turns}] Sunday (slot {s}) -> Q basic (+1 SP)", flush=True)
                nav("key:q", "sleep:3000")
            else:
                print(f"[#{turns}] ambiguous slot={s} (wait)", flush=True)
                time.sleep(1.0)
        else:
            time.sleep(1.0)


if __name__ == "__main__":
    main()
