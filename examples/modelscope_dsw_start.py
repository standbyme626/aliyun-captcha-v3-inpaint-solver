#!/usr/bin/env python3
"""示例：走完一次「魔搭 ModelScope DSW 免费实例启动」的人机协同流程。

流程：
  1. 连上已登录的 Chrome（--remote-debugging-port）
  2. 点第一行「启动」触发阿里云验证
  3. 生成对照图，等你在终端里输入缺口左边缘 x
  4. 反解 + 拟人拖动
  5. 通过后轮询实例状态（这一步交给 dswctl 更省事）

前置：
  Chrome 以 --remote-debugging-port=9222 启动，且已登录 modelscope.cn
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solver import CaptchaSession  # noqa: E402

MS_NOTEBOOK = "https://www.modelscope.cn/my/mynotebook"


def click_first_start(cdp) -> bool:
    js = """(()=>{
      const bs=[...document.querySelectorAll('span,button')]
        .filter(e=>e.innerText && e.innerText.trim()==='启动');
      if(!bs.length) return JSON.stringify({ok:false});
      const b=bs.sort((a,c)=>
        a.getBoundingClientRect().width*c.getBoundingClientRect().height -
        c.getBoundingClientRect().width*a.getBoundingClientRect().height)[0];
      const r=b.getBoundingClientRect();
      return JSON.stringify({ok:true,x:r.x+r.width/2,y:r.y+r.height/2});
    })()"""
    d = cdp.eval_json(js)
    if not d.get("ok"):
        return False
    cdp.click(d["x"], d["y"])
    return True


def main() -> int:
    cdp_url = os.environ.get("CDP_URL", "http://127.0.0.1:9222")
    s = CaptchaSession(cdp_url, page_url_contains="mynotebook")

    st = s.state()
    print("初始状态:", st.to_dict())
    if not st.visible:
        print("点「启动」触发验证 ...")
        if not click_first_start(s.cdp):
            print("没找到启动按钮，确认页面是 my/mynotebook")
            return 2
        time.sleep(2.8)
        st = s.state()
        if not st.visible:
            print("验证弹窗没出现（可能账号处于免验证窗口，或实例本就在跑）")
            return 0

    res = s.inspect("check.png")
    print("拼图:", res.to_dict()["puzzle"])
    print("对照图: check.png —— 左边是缺的物体，右边是背景同高度带（红字是 x 坐标）")

    raw = input("输入缺口左边缘 x（0-272，回车=退出）: ").strip()
    if not raw:
        return 1
    x = float(raw)

    out = s.drag_to(x)
    print("拖动结果:", out)
    if not out["passed"]:
        print("未通过。text 里若出现『验证超时』说明停留太久；否则是位置不准，刷新后重试。")
        return 1

    print("验证通过，实例开始启动。轮询状态 / 刷新 token 建议直接用 dswctl。")
    s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
