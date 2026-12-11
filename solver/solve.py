"""主流程：读验证码状态 → 取图 → 交给上层判断 x → 反解并拖动 → 判结果。

这个模块不内置"缺口识别"——因为 INPAINTING 版本没有可匹配的缺口，
识别必须由人眼或多模态模型完成（见 README「已知限制」）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import imaging, mapping
from .cdp import CDP

# 默认选择器 profile。
#
# 下面这些 id 是**目标页面在运行时真实使用的 DOM id**，不能随意改写——换了别的值
# 页面就选不到元素，状态读取会全部返回空。它们只描述"某类拼图滑块的结构"，
# 接入你自己的站点时用 `CaptchaSession(cdp_url, sel={...})` 覆盖即可。
DEFAULT_SEL = {
    "popup": "aliyunCaptcha-window-popup",
    "img": "aliyunCaptcha-img",
    "puzzle": "aliyunCaptcha-puzzle",
    "slider": "aliyunCaptcha-sliding-slider",
    "text": "aliyunCaptcha-sliding-text",
    "title": "aliyunCaptcha-title",
    "refresh": "aliyunCaptcha-btn-refresh",
    "close": "aliyunCaptcha-btn-close",
}

MIN_PUZZLE_WIDTH = 22
"""碎片宽度低于此值就别打了，直接刷新换图。

实测 11×14、13×32 这类碎片的 alpha 面积不到 300 像素，任何统计信号都分不清
「缺口被抹平」和「画面本来就平」。刷新的成本是一秒多，提交一次 verify 的成本
是一次风控计数——用后者去赌前者不划算。
"""


class PuzzleTooSmall(RuntimeError):
    """碎片太窄/信息量不足，应当刷新换图而不是硬拖。"""


@dataclass
class State:
    popup_class: str
    text: str
    title: str
    puzzle_left: float
    slider_left: float
    puzzle_width: int
    img_src_len: int

    @property
    def visible(self) -> bool:
        return "show" in self.popup_class and "hidden" not in self.popup_class

    @property
    def passed(self) -> bool:
        return "hidden" in self.popup_class

    @property
    def too_small(self) -> bool:
        return 0 < self.puzzle_width < MIN_PUZZLE_WIDTH

    def to_dict(self) -> dict[str, Any]:
        return {
            "visible": self.visible,
            "passed": self.passed,
            "too_small": self.too_small,
            "popup": self.popup_class,
            "text": self.text,
            "puzzle_left": round(self.puzzle_left, 2),
            "slider_left": round(self.slider_left, 2),
            "puzzle_width": self.puzzle_width,
        }


@dataclass
class InspectResult:
    state: State
    puzzle: imaging.PuzzleInfo
    check_image: str
    bg_png: bytes = field(repr=False, default=b"")
    pz_png: bytes = field(repr=False, default=b"")
    img_src: str = ""
    pz_src: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.to_dict(),
            "puzzle": {
                "width": self.puzzle.width,
                "y0": self.puzzle.y0,
                "y1": self.puzzle.y1,
                "content_w": self.puzzle.content_w,
                "content_h": self.puzzle.content_h,
            },
            "check_image": self.check_image,
            "img_src": "data-url" if self.img_src.startswith("data:") else self.img_src[:120],
        }


class CaptchaSession:
    def __init__(
        self,
        cdp_url: str = "http://127.0.0.1:9222",
        page_url_contains: str | None = None,
        sel: dict[str, str] | None = None,
    ):
        self.cdp = CDP(cdp_url, match_url=page_url_contains)
        self.sel = {**DEFAULT_SEL, **(sel or {})}
        self.cdp.connect()

    # ------------------------------------------------------------ 状态
    def state(self) -> State:
        s = self.sel
        js = (
            "(()=>{"
            f"const p=document.getElementById('{s['popup']}');"
            f"const t=document.getElementById('{s['text']}');"
            f"const h=document.getElementById('{s['title']}');"
            f"const z=document.getElementById('{s['puzzle']}');"
            f"const v=document.getElementById('{s['slider']}');"
            f"const i=document.getElementById('{s['img']}');"
            "return JSON.stringify({"
            "popup:p?p.className:'', text:t?t.innerText:'', title:h?h.innerText:'',"
            "pl:z?(parseFloat(z.style.left)||0):0, sl:v?(parseFloat(v.style.left)||0):0,"
            "pw:z?z.naturalWidth:0, il:i?(i.src||'').length:0"
            "})})()"
        )
        d = self.cdp.eval_json(js)
        return State(
            popup_class=d["popup"],
            text=d["text"],
            title=d["title"],
            puzzle_left=d["pl"],
            slider_left=d["sl"],
            puzzle_width=d["pw"],
            img_src_len=d["il"],
        )

    # ------------------------------------------------------------ 取图
    def sources(self) -> dict[str, str]:
        s = self.sel
        js = (
            "(()=>{"
            f"const i=document.getElementById('{s['img']}');"
            f"const p=document.getElementById('{s['puzzle']}');"
            "return JSON.stringify({img:i?(i.src||''):'', pz:p?(p.src||''):''})})()"
        )
        return self.cdp.eval_json(js)

    def inspect(self, out_path: str = "check.png", piece_scale: int = 8, band_scale: int = 6) -> InspectResult:
        src = self.sources()
        if not src.get("img") or not src.get("pz"):
            raise RuntimeError("captcha images not loaded yet")
        bg = imaging.fetch_image(src["img"])
        pz = imaging.fetch_image(src["pz"])
        info = imaging.make_check_image(bg, pz, out_path, piece_scale, band_scale)
        return InspectResult(
            state=self.state(),
            puzzle=info,
            check_image=out_path,
            bg_png=bg,
            pz_png=pz,
            img_src=src["img"],
            pz_src=src["pz"],
        )

    # ------------------------------------------------------------ 动作
    def slider_center(self) -> tuple[float, float]:
        s = self.sel
        d = self.cdp.eval_json(
            "(()=>{"
            f"const v=document.getElementById('{s['slider']}');"
            "if(!v)return JSON.stringify({x:0,y:0});"
            "const r=v.getBoundingClientRect();"
            "return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2})})()"
        )
        return d["x"], d["y"]

    def refresh(self, settle: float = 2.5) -> None:
        import time

        s = self.sel
        d = self.cdp.eval_json(
            "(()=>{"
            f"const b=document.getElementById('{s['refresh']}');"
            "if(!b)return JSON.stringify({ok:false});"
            "const r=b.getBoundingClientRect();"
            "return JSON.stringify({ok:true,x:r.x+r.width/2,y:r.y+r.height/2})})()"
        )
        if d.get("ok"):
            self.cdp.click(d["x"], d["y"])
            time.sleep(settle)

    def drag_to(
        self,
        target_x: float,
        steps: int = 30,
        settle: float = 2.8,
        force: bool = False,
    ) -> dict[str, Any]:
        """把拼图拖到 target_x（缺口左边缘），返回结果。

        拖动前一定先开焦点模拟，否则 mousePressed 会被内核静默丢弃。

        碎片宽度 < MIN_PUZZLE_WIDTH 时直接抛 `PuzzleTooSmall`，不做无谓提交
        （这种图上任何信号都不可信，见 MIN_PUZZLE_WIDTH 的说明）。
        确实要强拖就传 `force=True`。

        注意：返回的 `passed` 只反映 `popup.className` 是否含 hidden，
        **换图瞬间它也会是 true**，所以它不能当作"服务端接受了"的证据。
        真正的判据是 `POST /api/v1/notebooks` 的 HTTP 状态码（200 才算过）。
        """
        import time

        st0 = self.state()
        if st0.too_small and not force:
            raise PuzzleTooSmall(
                f"puzzle width {st0.puzzle_width} < {MIN_PUZZLE_WIDTH}；刷新换图，别浪费提交"
            )

        self.cdp.set_focus_emulation(True)
        x0, y0 = self.slider_center()
        distance = mapping.drag_for(target_x)
        self.cdp.drag(x0, y0, distance, steps=steps)
        time.sleep(settle)

        st = self.state()
        return {
            "target_x": target_x,
            "drag": round(distance, 1),
            "expected_left": round(mapping.puzzle_left(distance), 2),
            "passed": st.passed,
            "visible": st.visible,
            "text": st.text,
            "puzzle_left": round(st.puzzle_left, 2),
            "slider_left": round(st.slider_left, 2),
        }

    def close(self) -> None:
        self.cdp.close()
