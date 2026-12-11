"""取图、量拼图、生成"人/VLM 可直接判断"的对照图。

背景图（inpainted_with_mask.png）已经用生成模型把缺口补平，
任何基于模板匹配/边缘检测的自动定位都会失效（见 docs/findings.md）。
所以本模块只做三件事：把图取下来、量出拼图的可见范围、拼一张够大的对照图。
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np
import requests


@dataclass
class PuzzleInfo:
    width: int
    height: int
    y0: int
    y1: int
    content_w: int
    content_h: int


def fetch_image(src: str) -> bytes:
    """src 可能是 data URL，也可能是 CDN 直链；两种都直接拿下。"""
    if not src:
        raise ValueError("empty src")
    if src.startswith("data:"):
        return base64.b64decode(src.split(",", 1)[1])
    r = requests.get(src, timeout=20)
    r.raise_for_status()
    return r.content


def decode(png: bytes) -> np.ndarray:
    arr = np.frombuffer(png, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError("cannot decode image")
    return img


def alpha_bbox(pz: np.ndarray, thresh: int = 10) -> PuzzleInfo:
    """拼图条通常是 RGBA：只有缺口那一块不透明，其余透明。"""
    h, w = pz.shape[:2]
    if pz.shape[2] == 4:
        ys, xs = np.where(pz[:, :, 3] > thresh)
    else:  # 万一是不带 alpha 的，退化处理
        gray = cv2.cvtColor(pz, cv2.COLOR_BGR2GRAY)
        ys, xs = np.where(gray > thresh)
    if len(ys) == 0:
        raise ValueError("puzzle has no visible pixels")
    return PuzzleInfo(
        width=w,
        height=h,
        y0=int(ys.min()),
        y1=int(ys.max()) + 1,
        content_w=int(xs.max() - xs.min() + 1),
        content_h=int(ys.max() - ys.min() + 1),
    )


def cut_piece(pz: np.ndarray, info: PuzzleInfo) -> np.ndarray:
    """把拼图条的可见部分抠出来，透明区用黑底（便于观察形状）。"""
    crop = pz[info.y0 : info.y1, :, :3]
    if pz.shape[2] == 4:
        a = pz[info.y0 : info.y1, :, 3:4].astype(np.float32) / 255.0
        return (crop.astype(np.float32) * a).astype(np.uint8)
    return crop


def make_check_image(
    bg_png: bytes,
    pz_png: bytes,
    out_path: str,
    piece_scale: int = 8,
    band_scale: int = 6,
    pad: int = 18,
    ruler_every: int = 20,
) -> PuzzleInfo:
    """生成对照图：左=拼图内容放大，右=背景对应高度带放大并画标尺。

    这张图是给"看得懂图的东西"用的（人眼或多模态模型）：
    左边告诉你缺的是个什么物体，右边告诉你这个物体在画面里落在哪。
    实测比"把拼图贴到 12 个候选位置看哪个自然"准得多。
    """
    bg = decode(bg_png)
    pz = decode(pz_png)
    info = alpha_bbox(pz)

    piece = cut_piece(pz, info)
    piece_big = cv2.resize(
        piece, None, fx=piece_scale, fy=piece_scale, interpolation=cv2.INTER_NEAREST
    )

    lo = max(0, info.y0 - pad)
    hi = min(bg.shape[0], info.y1 + pad)
    band = bg[lo:hi, :]
    band_big = cv2.resize(band, None, fx=band_scale, fy=band_scale, interpolation=cv2.INTER_NEAREST)

    for x in range(0, bg.shape[1], ruler_every):
        px = x * band_scale
        cv2.line(band_big, (px, 0), (px, band_big.shape[0]), (0, 0, 255), 1)
        cv2.putText(
            band_big,
            str(x),
            (px + 2, 13),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.38,
            (0, 0, 255),
            1,
        )

    h = max(piece_big.shape[0], band_big.shape[0])
    w = piece_big.shape[1] + 20 + band_big.shape[1]
    canvas = np.full((h, w, 3), 40, np.uint8)
    # cut_piece() 保留 alpha 通道，这里落到底图时必须裁成 BGR，否则 RGBA 赋给 3 通道会 ValueError
    canvas[: piece_big.shape[0], : piece_big.shape[1]] = piece_big[:, :, :3]
    canvas[: band_big.shape[0], piece_big.shape[1] + 20 :] = band_big[:, :, :3]

    cv2.imwrite(out_path, canvas)
    return info


def annotate_result(bg_png: bytes, pz_png: bytes, x: int, out_path: str) -> None:
    """把拼图贴到某个 x，画一张"贴上去之后长什么样"的图，便于复盘。"""
    bg = decode(bg_png).copy()
    pz = decode(pz_png)
    info = alpha_bbox(pz)
    h, w = info.content_h, info.content_w
    piece = pz[info.y0 : info.y1, :, :3].astype(np.float32)
    if pz.shape[2] == 4:
        a = pz[info.y0 : info.y1, :, 3:4].astype(np.float32) / 255.0
    else:
        a = np.ones((h, w, 1), np.float32)
    x = max(0, min(bg.shape[1] - w, x))
    roi = bg[info.y0 : info.y1, x : x + w].astype(np.float32)
    bg[info.y0 : info.y1, x : x + w] = (piece * a + roi * (1 - a)).astype(np.uint8)
    cv2.rectangle(bg, (x, info.y0), (x + w, info.y1), (0, 0, 255), 1)
    cv2.imwrite(out_path, bg)
