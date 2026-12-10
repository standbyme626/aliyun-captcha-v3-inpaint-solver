#!/usr/bin/env python3
"""离线生成对照图：已有 background.png + puzzle.png 时不需要浏览器。

    python tools/make_check_image.py \
        --bg inpainted_with_mask.png \
        --pz bitwise_and_result.png \
        --out check.png \
        --piece-scale 8 --band-scale 6

输出是一张"左边拼图放大、右边背景对位带放大并带 20px 标尺"的图，
拿来判断"这块内容属于背景里哪个物体"。
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solver import imaging  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bg", required=True, help="背景图（inpainted_with_mask.png）")
    ap.add_argument("--pz", required=True, help="拼图条（bitwise_and_result.png）")
    ap.add_argument("--out", default="check.png")
    ap.add_argument("--piece-scale", type=int, default=8)
    ap.add_argument("--band-scale", type=int, default=6)
    ap.add_argument("--pad", type=int, default=18)
    args = ap.parse_args()

    with open(args.bg, "rb") as f:
        bg = f.read()
    with open(args.pz, "rb") as f:
        pz = f.read()
    info = imaging.make_check_image(
        bg, pz, args.out, args.piece_scale, args.band_scale, args.pad
    )
    print(
        f"puzzle {info.width}x{info.height} | content {info.content_w}x{info.content_h} "
        f"@ y={info.y0}..{info.y1 - 1} -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
