"""Grid-by-grid OCR scanner for HSR character / team selection lists (2560x1440).

Clicks each character avatar cell in the left 4x3 grid and OCRs the character name
panel on the bottom-right so an agent never misidentifies small character portraits.

Usage:
  python scripts/tools/pick_cells.py [count]
"""
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_SCRIPTS = os.path.dirname(SCRIPT_DIR)
if ROOT_SCRIPTS not in sys.path:
    sys.path.insert(0, ROOT_SCRIPTS)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from loop_runner import HSRLoopContext
from support_hunter import ocr_roi_items

ctx = HSRLoopContext()
xs = [93, 272, 451, 630]
ys = [250, 442, 634]
n = int(sys.argv[1]) if len(sys.argv) > 1 else 11
i = 0
for y in ys:
    for x in xs:
        if i >= n:
            break
        ctx.click(x, y, post_ms=700)
        im = ctx.grab_pil()
        it = ocr_roi_items(im, (1950, 1050, 2560, 1250))
        print(i, x, y, [t[0] for t in it], flush=True)
        i += 1
