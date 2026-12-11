#!/usr/bin/env python3
"""示例：走完一次「点按钮 → 弹滑块 → 定位 → 拖动」的人机协同流程。

用途是把本仓库的 solver 接到任意一个带拼图滑块验证的页面上，看它是怎么用的。

流程：
  1. 连上已登录的 Chrome（--remote-debugging-port）
  2. 点页面上的触发按钮（默认找文案为「启动 / 提交 / 继续」的按钮），弹出滑块
  3. 生成对照图，等你在终端里输入缺口左边缘 x
  4. 反解 + 拟人拖动
  5. 通过后由你自己的业务脚本继续

环境变量：
  CDP_URL         默认 http://127.0.0.1:9222
  TARGET_PAGE     URL 里要匹配的子串（用来在多个 tab 里选页），默认取第一个 page
  TRIGGER_LABELS  触发按钮文案，逗号分隔，默认「启动,提交,继续,开始」

前置：
  Chrome 以 --remote-debugging-port=9222 启动，且已登录目标站点。
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solver import CaptchaSession  # noqa: E402


def click_trigger(cdp, labels: list[str]) -> bool:
    """在页面里找文案匹配的按钮并点击，返回是否找到。"""
    words = ",".join(labels)
    js = """(()=>{
      const words=%s;
      const bs=[...document.querySelectorAll('span,button,a')]
        .filter(e=>e.innerText && words.includes(e.innerText.trim()));
      if(!bs.length) return JSON.stringify({ok:false});
      const b=bs.sort((a,c)=>
        a.getBoundingClientRect().width*c.getBoundingClientRect().height -
        c.getBoundingClientRect().width*a.getBoundingClientRect().height)[0];
      const r=b.getBoundingClientRect();
      return JSON.stringify({ok:true,x:r.x+r.width/2,y:r.y+r.height/2});
    })()""" % ("[" + ",".join('"%s"' % w for w in labels) + "]")
    d = cdp.eval_json(js)
    if not d.get("ok"):
        return False
    cdp.click(d["x"], d["y"])
    return True


def main() -> int:
    cdp_url = os.environ.get("CDP_URL", "http://127.0.0.1:9222")
    page = os.environ.get("TARGET_PAGE") or None
    labels = [w.strip() for w in os.environ.get(
        "TRIGGER_LABELS", "启动,提交,继续,开始").split(",") if w.strip()]

    s = CaptchaSession(cdp_url, page_url_contains=page)

    st = s.state()
    print("初始状态:", st.to_dict())
    if not st.visible:
        print("点触发按钮 ...")
        if not click_trigger(s.cdp, labels):
            print("没找到触发按钮；用 TRIGGER_LABELS 指定文案，或手动在页面里点一下")
            return 2
        time.sleep(2.8)
        st = s.state()
        if not st.visible:
            print("验证弹窗没出现（可能账号处于免验证窗口，或本来就不需要验证）")
            return 0

    res = s.inspect("check.png")
    print("拼图:", res.to_dict()["puzzle"])
    print("对照图: check.png —— 左边是缺的物体，右边是背景同高度带（红字是 x 坐标）")

    raw = input("输入缺口左边缘 x（回车=退出）: ").strip()
    if not raw:
        return 1
    x = float(raw)

    out = s.drag_to(x)
    print("拖动结果:", out)
    print("提醒：passed 只是弹窗 class 含 hidden，换图瞬间也会是 true；"
          "真正的判据是业务接口有没有回 200。")
    if not out["passed"]:
        print("未通过。文案里若出现『验证超时』说明停留太久；否则是位置不准，刷新后重试。")
        return 1

    print("验证通过，后续业务动作由你自己的脚本继续。")
    s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
