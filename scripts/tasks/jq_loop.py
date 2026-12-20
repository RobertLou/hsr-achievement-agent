"""Automated voice-line loop for Jiaoqiu achievements (4073505 jq / 4073402 tc).
Automatically disables auto_battle (`key:v`) and in `tc` mode enforces 1x speed (`key:b`).
"""
import subprocess, json, sys, time

mode = sys.argv[1]  # "jq" (jiaoqiu 6 turns) / "tc" (tingyun slot 1 + jiaoqiu slot 4 1x basic attacks)
max_s = int(sys.argv[2]) if len(sys.argv) > 2 else 480


def nav(*a):
    r = subprocess.run([sys.executable, "scripts/nav_ctrl.py", *a, "--observe"], capture_output=True, text=True, encoding="utf-8")
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]).get("observe", {})
    except Exception:
        return {}


def obs():
    r = subprocess.run([sys.executable, "scripts/observe.py", "--json"], capture_output=True, text=True, encoding="utf-8")
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {}


import os
JQ_SLOT = int(os.environ.get("JQ_SLOT", 4))
TY_SLOT = int(os.environ.get("TY_SLOT", 1))
t0 = time.time()
jq = 0
ty = 0
nc = 0
nul = 0
while time.time() - t0 < max_s:
    o = obs()
    c = o.get("combat") or {}
    if not c.get("in_combat"):
        nc += 1
        if nc > 12:
            print("not in combat", o.get("foreground"), flush=True)
            break
        time.sleep(2)
        continue
    nc = 0
    if c.get("auto_battle"):
        print("auto_battle=True -> key:v", flush=True)
        nav("key:v", "sleep:800")
        continue
    if mode == "tc" and c.get("speed_2x"):
        print("speed_2x=True -> key:b (enforce 1x!)", flush=True)
        nav("key:b", "sleep:800")
        continue
    if not c.get("our_turn"):
        nul = 0
        time.sleep(1.5)
        continue
    s = c.get("active_slot")
    if not s:
        nul += 1
        if nul < 3:
            time.sleep(1.0)
            continue
        s = 2
        nul = 0
    else:
        nul = 0
    if s == JQ_SLOT:
        nav("sleep:3500", "key:q", "sleep:4500")
        jq += 1
        print(f"jq attacks {jq} (ty={ty}, speed_2x={c.get('speed_2x')})", flush=True)
    elif s == TY_SLOT:
        nav("key:q", "sleep:4500")
        ty += 1
        print(f"ty attacks {ty} (jq={jq}, speed_2x={c.get('speed_2x')})", flush=True)
    else:
        nav("key:e", "sleep:1200", "click_img:410,200", "sleep:4500")
    if mode == "jq" and jq >= 7:
        print("done jq", flush=True)
        break
    if mode == "tc" and jq >= 10 and ty >= 10:
        print("done tc", flush=True)
        break
print("end", round(time.time() - t0), flush=True)

