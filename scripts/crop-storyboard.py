"""
Crop Bilibili videoshot sprite sheets into a compact, timestamp-labeled contact sheet.
Usage:
  python crop-storyboard.py <meta.json> <output.jpg> [--max-frames 15] [--cols 3]

meta.json format:
{
  "sheets": ["path/to/sheet0.jpg", ...],
  "img_x_len": 10,
  "img_y_len": 10,
  "img_x_size": 480,
  "img_y_size": 270,
  "timestamps": [0, 5, 11, ...]
}
"""
import argparse
import json
import math
import os
from PIL import Image, ImageDraw, ImageFont


def fmt_time(sec: int) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("meta_json")
    parser.add_argument("output_jpg")
    parser.add_argument("--max-frames", type=int, default=15)
    parser.add_argument("--cols", type=int, default=3)
    args = parser.parse_args()

    with open(args.meta_json, "r", encoding="utf-8") as f:
        meta = json.load(f)

    sheets = [Image.open(p).convert("RGB") for p in meta["sheets"] if os.path.exists(p)]
    if not sheets:
        raise SystemExit("No sprite sheets found.")

    x_len = int(meta.get("img_x_len") or 10)
    y_len = int(meta.get("img_y_len") or 10)
    w = int(meta.get("img_x_size") or (sheets[0].width // x_len))
    h = int(meta.get("img_y_size") or (sheets[0].height // y_len))
    timestamps = meta.get("timestamps") or []

    per_sheet = x_len * y_len
    total_frames = len(timestamps) if timestamps else per_sheet * len(sheets)

    # Extract non-empty frames with timestamps
    extracted = []
    for idx in range(total_frames):
        s_idx = idx // per_sheet
        if s_idx >= len(sheets):
            break
        in_sheet = idx % per_sheet
        r = in_sheet // x_len
        c = in_sheet % x_len
        box = (c * w, r * h, (c + 1) * w, (r + 1) * h)
        sheet = sheets[s_idx]
        if box[2] > sheet.width or box[3] > sheet.height:
            continue
        frame = sheet.crop(box)
        # Skip completely black trailing cells if timestamps weren't exact
        extrema = frame.getextrema()
        if all(hi < 6 for (_, hi) in extrema):
            continue
        ts = timestamps[idx] if idx < len(timestamps) else idx
        extracted.append((ts, frame))

    if not extracted:
        raise SystemExit("No valid frames extracted.")

    # Evenly sample if more than max_frames
    if len(extracted) > args.max_frames:
        step = (len(extracted) - 1) / (args.max_frames - 1)
        sampled = [extracted[round(i * step)] for i in range(args.max_frames)]
    else:
        sampled = extracted

    cols = min(args.cols, len(sampled))
    rows = math.ceil(len(sampled) / cols)
    pad = 6
    canvas_w = cols * w + (cols + 1) * pad
    canvas_h = rows * h + (rows + 1) * pad
    canvas = Image.new("RGB", (canvas_w, canvas_h), (24, 24, 28))
    draw = ImageDraw.Draw(canvas)

    try:
        font = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 22)
    except Exception:
        font = ImageFont.load_default()

    for i, (ts, frame) in enumerate(sampled):
        r = i // cols
        c = i % cols
        x = pad + c * (w + pad)
        y = pad + r * (h + pad)
        canvas.paste(frame, (x, y))
        label = f"#{i + 1} {fmt_time(ts)}"
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.rectangle([x + 6, y + 6, x + 16 + tw, y + 14 + th], fill=(0, 0, 0))
        draw.text((x + 11, y + 9), label, fill=(255, 224, 80), font=font)

    os.makedirs(os.path.dirname(os.path.abspath(args.output_jpg)), exist_ok=True)
    canvas.save(args.output_jpg, "JPEG", quality=90)
    print(f"OK frames={len(sampled)}/{len(extracted)} size={canvas_w}x{canvas_h} out={args.output_jpg}")


if __name__ == "__main__":
    main()
