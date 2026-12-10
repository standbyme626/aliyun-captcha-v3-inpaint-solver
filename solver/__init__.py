"""阿里云验证码 V3 INPAINTING 拼图求解（CDP 版）。"""

from .mapping import calibrate, drag_for, puzzle_left
from .solve import CaptchaSession, InspectResult, State

__all__ = [
    "CaptchaSession",
    "InspectResult",
    "State",
    "drag_for",
    "puzzle_left",
    "calibrate",
]
__version__ = "0.2.0"
