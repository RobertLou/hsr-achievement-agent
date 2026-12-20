"""Loop 美梦往事 总集篇 sessions (6 acts each) until achievement banner (>=3 sixes in one round).
Start on the 《美梦往事》 main menu (after 'start editing' dialogue)."""
import sys, os, time, argparse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from loop_runner import HSRLoopContext

DICE = [(1120, 1320), (1225, 1290), (1335, 1290), (1440, 1320)]
CONT = (2254, 1310)
ZONGJI = (2093, 1040)
START = (1958, 1197)
EXIT = (1280, 1144)

ap = argparse.ArgumentParser()
ap.add_argument("--sessions", type=int, default=10)
a = ap.parse_args()


def banner(ctx):
    r = ctx.check_ach(ctx.grab_pil())
    return r if r.get("detected") else None


with HSRLoopContext() as ctx:
    for s in range(a.sessions):
        ctx.click(*ZONGJI, post_ms=2000)
        ctx.click(*START, post_ms=8500)
        for i in range(6):
            for x, y in DICE:
                ctx.click(x, y, post_ms=300)
            b = banner(ctx)
            ctx.click(*CONT, post_ms=400)
            for _ in range(4):
                time.sleep(0.6)
                b = b or banner(ctx)
            if b:
                ctx.log(f"BANNER s{s+1} r{i+1}: {b.get('text')}")
                print("BANNER", b.get("text"), flush=True)
                sys.exit(0)
        time.sleep(3)
        b = banner(ctx)
        ctx.click(*EXIT, post_ms=3500)
        print(f"session {s+1} done", flush=True)
        if b:
            print("BANNER", b.get("text"), flush=True)
            sys.exit(0)
