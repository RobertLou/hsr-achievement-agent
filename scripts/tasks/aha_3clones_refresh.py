"""Zero-token local Trial-Refresh hunter for 4055701 (3 Aha clones at Star-Catching Ship).

3-Layer Detection (zero false-negatives):
1. F-prompt detection (`has_f_prompt` + `旁听` in `f_text`).
2. RapidOCR on storefront/bubble ROI (`x=850..1850, y=200..850`) for `"阿哈"`.
3. Storefront window-occlusion check (3 tall red/white NPCs blocking the bright yellow glass window).

Usage:
    python scripts/tasks/aha_3clones_refresh.py --max-rounds 30 --target 旁听
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from tools.win_capture import FastScreenGrabber, is_hsr_foreground  # noqa: E402

NAV = [sys.executable, str(ROOT / "scripts" / "nav_ctrl.py")]
OBS = [sys.executable, str(ROOT / "scripts" / "observe.py")]


def run_nav(*args: str) -> dict:
    proc = subprocess.run(NAV + list(args), capture_output=True, text=True, cwd=str(ROOT))
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or "ERR:NOT_FOREGROUND" in out:
        raise RuntimeError(f"nav_ctrl failed (rc={proc.returncode}): {out or proc.stderr}")
    try:
        return json.loads(out.splitlines()[-1])
    except Exception:
        return {"raw": out}


def observe(save: bool = False) -> dict:
    cmd = OBS + (["--save", "--json"] if save else ["--json"])
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        raise RuntimeError(f"observe failed: {out or proc.stderr}")
    data = json.loads(out.splitlines()[-1])
    if not data.get("is_game"):
        raise RuntimeError(f"ERR:NOT_FOREGROUND ({data.get('foreground')})")
    return data


def grab_window_roi(grabber: FastScreenGrabber) -> tuple[np.ndarray, float, float]:
    """Capture game window and return (bubble_roi_bgr, yellow_frac, dark_frac) in storefront zone."""
    if not is_hsr_foreground():
        raise RuntimeError("ERR:NOT_FOREGROUND")
    arr = grabber.grab()  # (H, W, 3) BGR
    h, w = arr.shape[:2]
    x1, x2 = int(w * 0.37), int(w * 0.68)
    y1, y2 = int(h * 0.22), int(h * 0.48)
    win = arr[y1:y2, x1:x2]
    b = win[:, :, 0].astype(np.int16)
    g = win[:, :, 1].astype(np.int16)
    r = win[:, :, 2].astype(np.int16)
    yellow_frac = float(np.mean((r > 180) & (g > 150)))
    dark_frac = float(np.mean((r < 120) | ((r > 140) & (g < 80) & (b < 90))))
    bubble = arr[int(h * 0.14):int(h * 0.58), int(w * 0.32):int(w * 0.72)]
    return bubble, yellow_frac, dark_frac


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-rounds", type=int, default=30)
    ap.add_argument("--target", type=str, default="旁听")
    ap.add_argument("--trial-wait-ms", type=int, default=8000)
    ap.add_argument("--exit-wait-ms", type=int, default=5500)
    args = ap.parse_args()

    from rapidocr_onnxruntime import RapidOCR

    ocr = RapidOCR()
    grabber = FastScreenGrabber()

    def check_hit(round_idx: int, base_yellow: float | None = None) -> tuple[bool, dict]:
        obs = observe(save=False)
        ft = obs.get("f_text") or ""
        bubble_bgr, yfrac, dfrac = grab_window_roi(grabber)
        res, _ = ocr(bubble_bgr)
        texts = [item[1] for item in (res or []) if len(item) >= 2]
        joined = " ".join(texts)

        hit_reason = None
        if obs.get("has_f_prompt") and args.target in ft:
            hit_reason = f"f_prompt:{ft}"
        elif "阿哈" in joined:
            hit_reason = f"ocr_aha:{joined}"
        elif base_yellow is not None and (base_yellow - yfrac) > 0.07:
            hit_reason = f"window_occluded:yellow={yfrac:.3f}(base={base_yellow:.3f}),dark={dfrac:.3f}"

        info = {
            "round": round_idx,
            "heading_deg": obs.get("heading_deg"),
            "has_f_prompt": obs.get("has_f_prompt"),
            "f_text": ft,
            "yellow_frac": round(yfrac, 3),
            "dark_frac": round(dfrac, 3),
            "ocr_hits": [t for t in texts if any(k in t for k in ("阿哈", "旁听", "她"))],
            "hit_reason": hit_reason,
        }
        return hit_reason is not None, info

    hit, info0 = check_hit(0)
    base_yellow = info0["yellow_frac"]
    print(json.dumps(info0, ensure_ascii=False), flush=True)
    if hit:
        observe(save=True)
        return 0

    for r in range(1, args.max_rounds + 1):
        # Open F1 & scroll to 锋芒崭露
        run_nav(
            "key:f1,80", "sleep:800",
            "drag:220,1050,220,350,400", "sleep:400",
            "click:220,1170", "sleep:600",
        )
        # Enter Trial
        run_nav("click:2240,1300", f"sleep:{args.trial_wait_ms}")
        # Verify we actually entered Trial (heading_deg should be != 105 or -1)
        mid = observe(save=False)
        entered = (mid.get("heading_deg", 105.0) != info0.get("heading_deg")) or (mid.get("heading_deg", -1.0) < 0)

        # Close tutorial popup (if any) & open exit dialog -> confirm exit
        run_nav("key:esc,80", "sleep:700", "key:esc,80", "sleep:700", "click:1580,860", f"sleep:{args.exit_wait_ms}")
        # Exit F1 back to overworld
        run_nav("key:esc,80", "sleep:1200")

        # Ensure back in overworld
        post = observe(save=False)
        if post.get("heading_deg", -1.0) < 0:
            run_nav("key:esc,80", "sleep:900")

        hit, info = check_hit(r, base_yellow=base_yellow)
        info["entered_trial"] = entered
        print(json.dumps(info, ensure_ascii=False), flush=True)
        if hit:
            observe(save=True)
            return 0
        time.sleep(0.2)

    print(json.dumps({"hit": False, "rounds": args.max_rounds}, ensure_ascii=False), flush=True)
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
