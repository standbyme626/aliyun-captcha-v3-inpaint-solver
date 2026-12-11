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
from .vote import render_candidates, vote as vote_fn


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="solver", description="Puzzle slider captcha solver (CDP)")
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

    p = sub.add_parser("vote", help="灰度+放大+纹理/边缘投票，给出候选 x（不动手）")
    p.add_argument("--out", default="vote.png", help="候选贴图对比图")
    p.add_argument("--scale", type=int, default=4)
    p.add_argument("--topk", type=int, default=5)
    p.add_argument("--bg", default=None, help="离线：背景图路径")
    p.add_argument("--pz", default=None, help="离线：拼图条路径")

    p = sub.add_parser("solve", help="按已知目标 x 拖动")
    p.add_argument("--x", type=float, required=True, help="缺口左边缘 x（0..背景宽-拼图宽）")
    p.add_argument("--steps", type=int, default=30)
    p.add_argument("--force", action="store_true",
                   help="碎片宽度 < MIN_PUZZLE_WIDTH 时也强行拖（默认拒绝并建议刷新）")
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

    if args.cmd == "vote":
        import cv2

        from . import imaging
        from .vote import render_candidates, vote as vote_fn

        if args.bg and args.pz:
            bg_img = cv2.imread(args.bg)
            pz_img = cv2.imread(args.pz, cv2.IMREAD_UNCHANGED)
        else:
            from .solve import CaptchaSession as _CS

            _s = _CS(args.cdp, args.match)
            try:
                src = _s.sources()
            finally:
                _s.close()
            bg_img = imaging.decode(imaging.fetch_image(src["img"]))
            pz_img = imaging.decode(imaging.fetch_image(src["pz"]))
        res = vote_fn(bg_img, pz_img, scale=args.scale, topk=args.topk)
        render_candidates(bg_img, pz_img, res.candidates, args.out)
        _print(res.to_dict())
        if res.strict:
            print(f"\n可直接: python -m solver solve --x {res.candidates[0].x:.0f}", file=sys.stderr)
        elif res.consistent:
            top = res.candidates[0]
            print(
                "\n弱一致（rank=%s），拖过去大概率失败；建议刷新换图。"
                % [top.rank_gray, top.rank_texture, top.rank_edge],
                file=sys.stderr,
            )
        else:
            print("\n信号不一致，刷新换图（看 " + args.out + " 也没用）。", file=sys.stderr)
        return 0

    from .solve import CaptchaSession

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
            from .solve import MIN_PUZZLE_WIDTH, PuzzleTooSmall

            try:
                out = session.drag_to(args.x, steps=args.steps, force=args.force)
            except PuzzleTooSmall as e:
                print(f"skip: {e}", file=sys.stderr)
                print(
                    f'提示：点刷新按钮（#{session.sel["refresh"]}）换一张宽 >= {MIN_PUZZLE_WIDTH} 的图',
                    file=sys.stderr,
                )
                return 2
            _print(out)
            print(
                "注意：passed 只表示弹窗 class 含 hidden，换图瞬间也会是 true；"
                "真正的判据是 POST /api/v1/notebooks 返回 200。",
                file=sys.stderr,
            )
            return 0 if out["passed"] else 1
    finally:
        session.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
