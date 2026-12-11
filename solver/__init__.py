"""阿里云验证码 V3 INPAINTING 拼图求解（CDP 版）。

`vote` 只依赖 numpy/opencv，可以在没有 websocket-client 的环境里单独用；
`CaptchaSession` 才需要 websocket-client（延迟导入，避免离线工具被拖累）。
"""

from .mapping import calibrate, drag_for, puzzle_left
from .vote import Candidate, VoteResult, render_candidates, vote

__all__ = [
    "MIN_PUZZLE_WIDTH",
    "PuzzleTooSmall",
    "CaptchaSession",
    "InspectResult",
    "State",
    "drag_for",
    "puzzle_left",
    "calibrate",
    "vote",
    "render_candidates",
    "Candidate",
    "VoteResult",
]
__version__ = "0.4.0"


def __getattr__(name):
    if name in {"CaptchaSession", "InspectResult", "State", "MIN_PUZZLE_WIDTH", "PuzzleTooSmall"}:
        from . import solve

        return getattr(solve, name)
    raise AttributeError(name)
