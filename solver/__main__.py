"""命令行入口。

    python -m solver state   --cdp http://127.0.0.1:9222
    python -m solver inspect --out check.png
    python -m solver solve   --x 70

设计上把"看图判断 x"留在人/VLM 手里：INPAINTING 版本的缺口被生成模型补平，
没有可编程的确定解（见 docs/findings.md 的 9 组失败实验）。
"""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .mapping import drag_for, puzzle_left
from .solve import CaptchaSession


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="solver", description="Aliyun Captcha V3 INPAINTING solver (CDP)")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--cdp", default="http://127.0.0.1:9222", help="Chrome DevTools HTTP 端点")
    ap.add_argument("--match", default=None, help="按 URL 子串选 tab")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("state", help="只读验证码当前状态")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("inspect", help="取图 + 生成对照图（给人/VLM 判断 x）")
    p.add_argument("--out", default="check.png")
    p.add_argument("--piece-scale", type=int, default=8)
    p.add_argument("--band-scale", type=int, default=6)

    p = sub.add_parser("solve", help="按已知目标 x 拖动")
    p.add_argument("--x", type=float, required=True, help="缺口左边缘 x（0..背景宽-拼图宽）")
    p.add_argument("--steps", type=int, default=30)
    p.add_argument("--reverse-x", action="store_true", help="把 x 当作 puzzle.left 反查 drag（调试用）")

    p = sub.add_parser("mapping", help="查看/反解映射")
    p.add_argument("--drag", type=float, default=None)
    p.add_argument("--x", type=float, default=None)

    args = ap.parse_args(argv)

    if args.cmd == "mapping":
        out = {}
        if args.drag is not None:
            out["drag"] = args.drag
            out["puzzle_left"] = round(puzzle_left(args.drag), 3)
        if args.x is not None:
            out["x"] = args.x
            out["drag"] = round(drag_for(args.x), 3)
        _print(out or {"hint": "use --drag or --x"})
        return 0

    session = CaptchaSession(args.cdp, args.match)
    try:
        if args.cmd == "state":
            _print(session.state().to_dict())

        elif args.cmd == "inspect":
            res = session.inspect(args.out, args.piece_scale, args.band_scale)
            _print(res.to_dict())
            print(f"\n对照图已生成: {res.check_image}", file=sys.stderr)
            print("看这张图，判断拼图内容属于背景里哪个物体，取它的左缘 x。", file=sys.stderr)

        elif args.cmd == "solve":
            out = session.drag_to(args.x, steps=args.steps)
            _print(out)
            return 0 if out["passed"] else 1
    finally:
        session.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
