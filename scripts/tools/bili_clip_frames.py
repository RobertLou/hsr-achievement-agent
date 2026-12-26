"""
Extract high-FPS (1-3 fps) timestamped contact sheets from a specific time range of a Bilibili video.

Complements `scripts/bili-guide.mjs` (5s/frame sprite sheets) when diagnosing millisecond-level
2D JUMP / boss / puzzle mechanics (e.g., wall-kick timing, mid-flight barrier swaps, chest prompts).
Downloads & caches a lightweight 360p MP4 (with HTTP Range resume) under `cache/bili/<bvid>/`.

Usage examples:
  python scripts/tools/bili_clip_frames.py --bvid BV1LLUUzTEpy --start 11:26 --step 0.35 --count 16
  python scripts/tools/bili_clip_frames.py --bvid BV1LLUUzTEpy --start 25:33 --end 25:48 --count 16 --out cache/bili/BV1LLUUzTEpy/clip.jpg
  python scripts/tools/bili_clip_frames.py --bvid BV1XxUDzMEq3 --page 2 --start 00:10 --step 1.0 --count 12
"""
import argparse
import json
import math
import os
import sys
import urllib.request

import cv2
from PIL import Image, ImageDraw

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"


def parse_time(val: str) -> float:
    s = val.strip()
    if ":" in s:
        parts = s.split(":")
        if len(parts) == 2:
            return int(parts[0]) * 60.0 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
    return float(s)


def fmt_time(sec: float) -> str:
    m = int(sec) // 60
    rem = sec - m * 60
    return f"{m:02d}:{rem:05.2f}"


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Referer": "https://www.bilibili.com"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_360p_cached(bvid: str, page: int = 1, qn: int = 16) -> str:
    view = fetch_json(f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}")
    if view.get("code") != 0:
        raise RuntimeError(f"view API error: {view}")
    pages = view["data"].get("pages") or []
    if page < 1 or page > len(pages):
        raise ValueError(f"page {page} out of range (1..{len(pages)})")
    cid = pages[page - 1]["cid"]

    play = fetch_json(
        f"https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}&qn={qn}&fnval=1"
    )
    if play.get("code") != 0 or not play.get("data", {}).get("durl"):
        raise RuntimeError(f"playurl API error: {play}")
    durl = play["data"]["durl"][0]
    stream_url = durl["url"]
    total_size = int(durl["size"])

    out_dir = os.path.join(ROOT_DIR, "cache", "bili", bvid)
    os.makedirs(out_dir, exist_ok=True)
    suffix = "" if page == 1 else f"_p{page}"
    mp4_path = os.path.join(out_dir, f"video_360p{suffix}.mp4")

    cur = os.path.getsize(mp4_path) if os.path.exists(mp4_path) else 0
    if cur > total_size:
        os.remove(mp4_path)
        cur = 0
    if cur < total_size:
        headers = {"User-Agent": UA, "Referer": "https://www.bilibili.com"}
        if cur > 0:
            headers["Range"] = f"bytes={cur}-"
        req = urllib.request.Request(stream_url, headers=headers)
        mode = "ab" if cur > 0 else "wb"
        with urllib.request.urlopen(req, timeout=60) as resp, open(mp4_path, mode) as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
    return mp4_path


def extract_contact_sheet(
    mp4_path: str,
    timestamps: list[float],
    out_path: str,
    cols: int = 4,
    quality: int = 90,
) -> tuple[int, tuple[int, int]]:
    cap = cv2.VideoCapture(mp4_path)
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video: {mp4_path}")
    frames = []
    try:
        for t in timestamps:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, fr = cap.read()
            if ok:
                frames.append((t, Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))))
    finally:
        cap.release()
    if not frames:
        raise RuntimeError("No frames decoded for requested timestamps")

    w, h = frames[0][1].size
    cols = max(1, min(cols, len(frames)))
    rows = math.ceil(len(frames) / cols)
    canvas = Image.new("RGB", (cols * w, rows * h), (20, 20, 20))
    draw = ImageDraw.Draw(canvas)
    for k, (t, im) in enumerate(frames):
        ox, oy = (k % cols) * w, (k // cols) * h
        canvas.paste(im, (ox, oy))
        draw.rectangle((ox, oy, ox + 115, oy + 22), fill=(0, 0, 0))
        draw.text((ox + 5, oy + 3), fmt_time(t), fill=(255, 255, 0))

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, "JPEG", quality=quality)
    return len(frames), canvas.size


def main():
    parser = argparse.ArgumentParser(description="Extract dense contact sheet from a Bilibili video clip.")
    parser.add_argument("--bvid", required=True, help="Bilibili BV id (e.g. BV1LLUUzTEpy)")
    parser.add_argument("--page", type=int, default=1, help="Multi-part video page index (1-based)")
    parser.add_argument("--start", required=True, help="Start time (MM:SS or seconds)")
    parser.add_argument("--end", help="End time (MM:SS or seconds); evenly spaced with --count")
    parser.add_argument("--step", type=float, default=1.0, help="Seconds between frames when --end is omitted")
    parser.add_argument("--count", type=int, default=16, help="Number of frames to extract")
    parser.add_argument("--cols", type=int, default=4, help="Columns in output contact sheet")
    parser.add_argument("--qn", type=int, default=16, help="Bilibili quality id (16=360p, 32=480p)")
    parser.add_argument("--out", help="Output JPG path (default: cache/bili/<bvid>/clip_<start>_<count>.jpg)")
    args = parser.parse_args()

    start_s = parse_time(args.start)
    if args.end:
        end_s = parse_time(args.end)
        if args.count <= 1:
            ts_list = [start_s]
        else:
            step = (end_s - start_s) / (args.count - 1)
            ts_list = [start_s + step * i for i in range(args.count)]
    else:
        ts_list = [start_s + args.step * i for i in range(args.count)]

    mp4_path = download_360p_cached(args.bvid, page=args.page, qn=args.qn)
    out_path = args.out or os.path.join(
        ROOT_DIR,
        "cache",
        "bili",
        args.bvid,
        f"clip_p{args.page}_{int(start_s)}s_{len(ts_list)}f.jpg",
    )
    n, size = extract_contact_sheet(mp4_path, ts_list, out_path, cols=args.cols)
    print(json.dumps({"ok": True, "frames": n, "size": f"{size[0]}x{size[1]}", "out": out_path}, ensure_ascii=False))


if __name__ == "__main__":
    main()
