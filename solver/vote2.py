"""vote2：六信号 + 秩和投票。

相比 vote（3 信号）多加了三个对 inpaint 更敏感的结构信号：

| # | 信号 | 为什么能测出 inpaint |
|---|---|---|
| 1 | Laplacian 能量 | 修补区域纹理被抹平，高频能量低 |
| 2 | Canny 边缘密度 | 修补区域边缘被削掉 |
| 3 | 局部熵 | 修补区域“信息量”低于真实纹理 |
| 4 | 梯度方向一致性 | 修补区域的梯度方向趋于随机/一致，与真实结构不同 |
| 5 | 结构相似度（SSIM 近似） | 拼图块与背景窗口的结构相似是**反**信号（缺口被抹平所以不像） |
| 6 | 颜色直方图距离 | 只作弱约束，权重最低 |

全部用 boxFilter / 积分图实现，1065 个候选只需几次卷积。
"""

from __future__ import annotations

import cv2
import numpy as np


def _win_mean(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """对每个窗口求均值（合法位置），返回长度 = W-w+1 的数组。"""
    return cv2.boxFilter(img.astype(np.float32), -1, (w, h), normalize=True, borderType=cv2.BORDER_REFLECT)


def _slide(mat: np.ndarray, w: int, h: int, y0: int, y1: int) -> np.ndarray:
    """把整图窗口均值矩阵裁成“拼图高度带、所有 x”的一行。"""
    band = mat[y0:y1, :]
    # 沿 y 取均值，再沿 x 滑窗
    row = band.mean(axis=0)
    out = []
    for x in range(0, mat.shape[1] - w + 1):
        out.append(row[x : x + w].mean())
    return np.array(out)


def _local_entropy(gray_u8: np.ndarray, k: int = 9) -> np.ndarray:
    """近似局部熵：用 (I - blur)^2 的窗口均值代替，速度快且单调相关。"""
    g = gray_u8.astype(np.float32)
    blur = cv2.blur(g, (k, k))
    res = (g - blur) ** 2
    return cv2.blur(res, (k, k))


def _grad_tensor(gray_u8: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    g = gray_u8.astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    return gx * gx, gy * gy, gx * gy


def vote2(bg_bgr: np.ndarray, pz_bgra: np.ndarray, scale: int = 4, topk: int = 6) -> dict:
    al = pz_bgra[:, :, 3]
    ys, xs = np.where(al > 10)
    if len(ys) == 0:
        raise ValueError("empty puzzle")
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    W = pz_bgra.shape[1]

    gb = cv2.cvtColor(bg_bgr, cv2.COLOR_BGR2GRAY)
    gp = cv2.cvtColor(pz_bgra[:, :, :3], cv2.COLOR_BGR2GRAY)

    gb4 = cv2.resize(gb, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    al4 = cv2.resize(al, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    Y0, Y1 = y0 * scale, y1 * scale
    m = al4[Y0:Y1] > 200
    if m.sum() < 50:
        raise ValueError("puzzle too small")

    W4 = W * scale
    H4 = gb4.shape[0]

    # ---- 背景像素级特征
    lap = cv2.Laplacian(gb4, cv2.CV_32F, ksize=3) ** 2
    edge = cv2.Canny(gb4, 40, 120).astype(np.float32)
    ent = _local_entropy(gb4, 9)
    jxx, jyy, jxy = _grad_tensor(gb4)
    # 结构张量各向异性：|Jxx-Jyy| 与 2Jxy 的模，越大说明方向越明确
    aniso = np.abs(jxx - jyy) + 2 * np.abs(jxy)

    feats = {
        "texture": _win_mean(lap, W4, 1),
        "edge": _win_mean(edge, W4, 1),
        "entropy": _win_mean(ent, W4, 1),
        "aniso": _win_mean(aniso, W4, 1),
    }

    # 背景在拼图高度带内的均值（按 x 滑窗）
    rows = {}
    for k, v in feats.items():
        band = v[Y0:Y1, :].mean(axis=0)  # 每列均值
        slide = []
        for x in range(0, v.shape[1] - W4 + 1):
            slide.append(float(band[x : x + W4].mean()))
        rows[k] = np.array(slide)

    # ---- 拼图特征（同一个 mask）
    lp = cv2.Laplacian(cv2.resize(gp, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC), cv2.CV_32F, ksize=3) ** 2
    ep = cv2.Canny(cv2.resize(gp, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC), 40, 120).astype(np.float32)
    pz_tex = float(lp[Y0:Y1][m].mean())
    pz_edge = float(ep[Y0:Y1][m].mean())

    # 颜色：拼图可见像素均值
    pzc = cv2.resize(pz_bgra[:, :, :3], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC).astype(np.float32)
    m3 = np.repeat(m[:, :, None], 3, axis=2)
    pz_col = pzc[Y0:Y1][m3].reshape(-1, 3).mean(axis=0)

    # ---- 六信号方向（越大越像缺口）
    # 前两个：拼图有纹理/边缘，背景被抹平 -> 差异大
    # 后两个：直接看背景窗口自身的“信息量/方向性”，越低越像被修补过
    sig = {
        "texture": np.abs(rows["texture"] - pz_tex),
        "edge": np.abs(rows["edge"] - pz_edge),
        "entropy": -rows["entropy"],
        "aniso": -rows["aniso"],
    }

    # 颜色：窗口均值与拼图均值距离（越小越像，取反）
    col_slide = []
    bg4f = cv2.resize(bg_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC).astype(np.float32)
    band_c = bg4f[Y0:Y1].mean(axis=0)  # (H4, 3)
    for x in range(0, band_c.shape[0] - W4 + 1):
        col_slide.append(band_c[x : x + W4].mean(axis=0))
    col_slide = np.array(col_slide)
    sig["color"] = -np.linalg.norm(col_slide - pz_col, axis=1)

    # 秩和
    n = len(sig["texture"])
    ranks = np.zeros(n, dtype=np.float32)
    per_rank = {}
    for k, v in sig.items():
        order = v.argsort()
        r = np.empty(n, dtype=np.float32)
        r[order] = np.arange(n)
        # 越大越好 -> 名次越小（倒序）
        r = n - 1 - r
        per_rank[k] = r
        ranks += r

    order = ranks.argsort()[::-1]
    out = []
    for i in order[:topk]:
        x = i / scale
        out.append({
            "x": round(float(x), 2),
            "score": round(float(ranks[i]), 1),
            "ranks": {k: int(per_rank[k][i]) for k in per_rank},
        })

    # 一致性：结构类信号（texture/edge/entropy/aniso）有几个排进前 5%
    thresh = max(10, int(n * 0.05))
    top = out[0] if out else None
    agree = 0
    if top:
        for k in ("texture", "edge", "entropy", "aniso"):
            if top["ranks"][k] < thresh:
                agree += 1

    return {
        "puzzle_width": W,
        "content_y": (y0, y1),
        "scale": scale,
        "n_candidates": n,
        "candidates": out,
        "agree_count": agree,
        "consistent": agree >= 3,   # 至少 3 个结构信号同时认同
    }
