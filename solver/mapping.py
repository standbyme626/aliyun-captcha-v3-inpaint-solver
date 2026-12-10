"""滑块位移 ↔ 拼图位移 的二次映射。

实测（阿里云验证码 2.0 V3 INPAINTING）：

    drag = 200  →  puzzle.style.left = 157.396px
    0.00355×200² + 0.0770×200 = 142 + 15.4 = 157.4   ✅

公式来自公开项目 xaoLiu1222/aliyun-captcha-v3-inpainting-solver 的拟合值，
本仓库在魔搭（ModelScope DSW）启动验证上复现并验证到 0.004px 误差。

注意：不同站点/不同版本可能用不同的 A/B。请先用一次拖动标定：
拖 100px，读 puzzle.left，解 A、B（两个未知数，拖两次即可）。
"""

from __future__ import annotations

import math

# 阿里云 V3 INPAINTING 默认拟合系数
A = 0.00355
B = 0.0770


def puzzle_left(drag: float, a: float = A, b: float = B) -> float:
    """已知滑块位移，算拼图位移。"""
    return a * drag * drag + b * drag


def drag_for(target_x: float, a: float = A, b: float = B) -> float:
    """已知目标拼图位移（= 缺口左边缘 x），反解滑块位移。"""
    if target_x <= 0:
        return 0.0
    return (-b + math.sqrt(b * b + 4 * a * target_x)) / (2 * a)


def calibrate(d1: float, left1: float, d2: float, left2: float) -> tuple[float, float]:
    """用两次实测（drag → puzzle.left）标定 A、B。

    a*d1² + b*d1 = left1
    a*d2² + b*d2 = left2
    """
    det = d1 * d1 * d2 - d2 * d2 * d1
    if abs(det) < 1e-9:
        raise ValueError("两次拖动的距离不能相同")
    a = (left1 * d2 - left2 * d1) / det
    b = (left2 * d1 * d1 - left1 * d2 * d2) / det
    return a, b
