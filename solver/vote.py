"""多信号投票定位缺口：灰度化 + 放大 + 纹理能量 + 边缘密度。

为什么不是单纯比颜色：

- inpaint 把缺口区域"补平"了，颜色层面看起来完全正常；
- 但**纹理**不会凭空长回来——修补区域的 Laplacian 能量明显低于真实纹理；
- **边缘**也一样，Canny 密度会掉。

所以正确位置的两个独立特征是：
1. 背景窗口的纹理能量 **明显低于** 拼图块（拼图是真纹理，背景是抹平的）；
2. 背景窗口的边缘密度 **明显低于** 拼图块。

两个信号同时指向同一个 x 时命中率最高；只有一个指向时，说明这张图信息不足，
应当退回人工判断（见 README「已知限制」）。

实测：2026-12-11 用本模块在 ModelScope DSW 启动验证上一次命中（x=189）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np


@dataclass
class Candidate:
    x: float
    score: float
    gray_diff: float
    texture_gap: float
    edge_gap: float
    rank_gray: int = -1
    rank_texture: int = -1
    rank_edge: int = -1

    @property
    def agreed(self) -> bool:
        """texture 与 edge 两个信号是否都排进前 3%（1065 个候选里约前 30）。

        阈值取 30 而不是 3，是因为扫描是 0.25px 步长，同一个峰常占掉前十几个名次；
        实测命中那次 texture 排第 9、edge 排第 12。
        """
        return 0 <= self.rank_texture < 30 and 0 <= self.rank_edge < 30

    @property
    def strict(self) -> bool:
        """texture 与 edge 是否**都排到第一梯队**（前 3 名）。

        阈值 30 太松：实测两轮共 7 张大碎片里，有 5 张被 `agreed` 放行但拖过去全 403。
        收紧到 2 之后，两次成功案例的 rank 分别是 (905, 1, 0) 和 (1001, 1, 0)，
        而被否掉的 5 张长这样：(1070, 0, 22)、(24, 394, 40)、(18, 9, 173)、
        (599, 5, 56)、(104, 24, 13)——都是一个信号第一、另一个几十名开外。

        规律：真缺口的两个特征会同时达到极值；伪峰只能骗过其中一个。
        """
        return 0 <= self.rank_texture <= 2 and 0 <= self.rank_edge <= 2

    def to_dict(self) -> dict:
        return {
            "x": round(self.x, 1),
            "score": round(self.score, 3),
            "gray_diff": round(self.gray_diff, 2),
            "texture_gap": round(self.texture_gap, 2),
            "edge_gap": round(self.edge_gap, 3),
            "rank": {
                "gray": self.rank_gray,
                "texture": self.rank_texture,
                "edge": self.rank_edge,
            },
            "agreed": self.agreed,
            "strict": self.strict,
        }


@dataclass
class VoteResult:
    puzzle_width: int
    content_y: tuple[int, int]
    candidates: list[Candidate] = field(default_factory=list)
    consistent: bool = False
    strict: bool = False

    def to_dict(self) -> dict:
        top = self.candidates[0] if self.candidates else None
        if top is not None and top.strict:
            advice = "texture/edge 都排第一梯队，可以直接拖 x=%s" % round(top.x, 1)
        elif self.consistent and top is not None:
            advice = (
                "只有弱一致（rank=%s），拖过去大概率失败；建议刷新换图或看图确认"
                % [top.rank_gray, top.rank_texture, top.rank_edge]
            )
        else:
            advice = "信号不一致，建议换图"
        return {
            "puzzle_width": self.puzzle_width,
            "content_y": list(self.content_y),
            "consistent": self.consistent,
            "strict": self.strict,
            "candidates": [c.to_dict() for c in self.candidates],
            "advice": advice,
        }


def _normalize(v: np.ndarray, invert: bool = False) -> np.ndarray:
    lo, hi = float(v.min()), float(v.max())
    n = (v - lo) / (hi - lo + 1e-9)
    return 1.0 - n if invert else n


def vote(bg_bgr: np.ndarray, pz_bgra: np.ndarray, scale: int = 4, topk: int = 5) -> VoteResult:
    """在放大后的灰度图上做三信号扫描。

    :param bg_bgr: 背景图（HxWx3）
    :param pz_bgra: 拼图条（HxWx4，宽 = 缺口宽）
    :param scale: 放大倍数，4 在 300x300 上足够且不慢
    """
    al = pz_bgra[:, :, 3]
    ys, xs = np.where(al > 10)
    if len(ys) == 0:
        raise ValueError("puzzle has no visible pixels")
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    W = pz_bgra.shape[1]

    gb = cv2.cvtColor(bg_bgr, cv2.COLOR_BGR2GRAY)
    gp = cv2.cvtColor(pz_bgra[:, :, :3], cv2.COLOR_BGR2GRAY)

    gb4 = cv2.resize(gb, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    gp4 = cv2.resize(gp, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    al4 = cv2.resize(al, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)

    Y0, Y1 = y0 * scale, y1 * scale
    mask4 = al4 > 200
    if mask4.sum() < 50:
        raise ValueError("puzzle too small after scaling")

    lap_b = cv2.Laplacian(gb4, cv2.CV_32F, ksize=3)
    lap_p = cv2.Laplacian(gp4, cv2.CV_32F, ksize=3)
    edge_b = cv2.Canny(gb4, 40, 120)
    edge_p = cv2.Canny(gp4, 40, 120)

    m = mask4[Y0:Y1]
    pz_g = gp4[Y0:Y1][m]
    pz_lap_std = float(lap_p[Y0:Y1][m].std())
    pz_edge_mean = float(edge_p[Y0:Y1][m].mean())

    W4 = W * scale
    rows = []
    for off in range(0, (gb4.shape[1] - W4) + 1):
        win_g = gb4[Y0:Y1, off : off + W4]
        win_l = lap_b[Y0:Y1, off : off + W4]
        win_e = edge_b[Y0:Y1, off : off + W4]
        gray_diff = float(np.abs(win_g[m] - pz_g).mean())
        texture_gap = abs(float(win_l[m].std()) - pz_lap_std)
        edge_gap = abs(float(win_e[m].mean()) - pz_edge_mean)
        rows.append([off / scale, gray_diff, texture_gap, edge_gap])

    arr = np.array(rows)
    n_gray = _normalize(arr[:, 1], invert=True)  # 灰度差越小越好
    n_tex = _normalize(arr[:, 2])                # 纹理差越大越好
    n_edge = _normalize(arr[:, 3])               # 边缘差越大越好
    # 灰度差的区分度最弱（实测 73.72/73.86/73.91 三连，几乎是噪声），
    # 所以权重压到 0.15；把主要权重给纹理与边缘这两个二阶信号。
    score = 0.15 * n_gray + 0.425 * n_tex + 0.425 * n_edge

    order_gray = n_gray.argsort()[::-1]
    order_tex = n_tex.argsort()[::-1]
    order_edge = n_edge.argsort()[::-1]
    rank = {}
    for name, order in (("gray", order_gray), ("texture", order_tex), ("edge", order_edge)):
        for i, idx in enumerate(order):
            rank.setdefault(int(idx), {})[name] = i

    order = score.argsort()[::-1]
    cands: list[Candidate] = []
    for idx in order[:topk]:
        r = rank.get(int(idx), {})
        cands.append(
            Candidate(
                x=float(arr[idx, 0]),
                score=float(score[idx]),
                gray_diff=float(arr[idx, 1]),
                texture_gap=float(arr[idx, 2]),
                edge_gap=float(arr[idx, 3]),
                rank_gray=r.get("gray", -1),
                rank_texture=r.get("texture", -1),
                rank_edge=r.get("edge", -1),
            )
        )

    consistent = bool(cands and cands[0].agreed)
    strict = bool(cands and cands[0].strict)
    return VoteResult(
        puzzle_width=W,
        content_y=(y0, y1),
        candidates=cands,
        consistent=consistent,
        strict=strict,
    )


def render_candidates(
    bg_bgr: np.ndarray,
    pz_bgra: np.ndarray,
    cands: list[Candidate],
    out_path: str,
    limit: int = 3,
    scale: int = 3,
) -> None:
    """把原始图 + 前 N 个候选贴图效果并排画出来，供人眼复核。"""
    al = pz_bgra[:, :, 3]
    ys, _ = np.where(al > 10)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    W = pz_bgra.shape[1]
    piece = pz_bgra[y0:y1, :, :3].astype(np.float32)
    a = (al[y0:y1, :].astype(np.float32) / 255.0)[:, :, None]

    tiles = [("original", bg_bgr.copy())]
    for c in cands[:limit]:
        canvas = bg_bgr.copy()
        x = int(round(c.x))
        roi = canvas[y0:y1, x : x + W].astype(np.float32)
        canvas[y0:y1, x : x + W] = (piece * a + roi * (1 - a)).astype(np.uint8)
        cv2.rectangle(canvas, (x, y0), (x + W, y1), (0, 0, 255), 1)
        tiles.append((f"x={c.x:.0f}", canvas))

    h, w = bg_bgr.shape[:2]
    canvas = np.full((h * scale + 30, (w * scale + 10) * len(tiles), 3), 30, np.uint8)
    for i, (label, img) in enumerate(tiles):
        big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        ox = i * (w * scale + 10)
        canvas[30 : 30 + big.shape[0], ox : ox + big.shape[1]] = big
        cv2.putText(canvas, label, (ox + 6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 1)
    cv2.imwrite(out_path, canvas)
