"""极简 CDP 客户端：连接已有 Chrome → 读写 DOM → 发原生鼠标事件。

只依赖 websocket-client + requests，不引入 playwright/selenium。
原生 Input.dispatchMouseEvent 走 Blink 输入管线，页面收到 isTrusted=true，
这是 JS 合成事件（new MouseEvent）拿不到的东西。
"""

from __future__ import annotations

import json
import math
import random
import time
from typing import Any

import requests
import websocket


class CDPError(RuntimeError):
    pass


class CDP:
    """连接一个已经在跑的 Chrome（--remote-debugging-port=PORT）。"""

    def __init__(self, http_url: str = "http://127.0.0.1:9222", match_url: str | None = None):
        self.http_url = http_url.rstrip("/")
        self.match_url = match_url
        self.ws: websocket.WebSocket | None = None
        self._id = 0

    # ------------------------------------------------------------ 连接
    def _tabs(self) -> list[dict]:
        r = requests.get(f"{self.http_url}/json/list", timeout=8)
        r.raise_for_status()
        return r.json()

    def connect(self) -> "CDP":
        tabs = [t for t in self._tabs() if t.get("type") == "page"]
        if not tabs:
            raise CDPError("no page target found")
        tab = None
        if self.match_url:
            tab = next((t for t in tabs if self.match_url in (t.get("url") or "")), None)
        tab = tab or tabs[0]
        self.ws = websocket.create_connection(
            tab["webSocketDebuggerUrl"], timeout=25, max_size=2**26
        )
        return self

    def close(self) -> None:
        if self.ws:
            try:
                self.ws.close()
            finally:
                self.ws = None

    # ------------------------------------------------------------ 命令
    def fire(self, method: str, params: dict | None = None) -> int:
        """发一条命令，**不等回执**（WebSocket 保序，适合高频输入事件）。"""
        if not self.ws:
            raise CDPError("not connected")
        self._id += 1
        self.ws.send(json.dumps({"id": self._id, "method": method, "params": params or {}}))
        return self._id

    def call(self, method: str, params: dict | None = None, timeout_ms: int = 20_000) -> Any:
        """发一条命令并等回执（需要返回值时用这个，fire() 只发不等）。"""
        if not self.ws:
            raise CDPError("not connected")
        self._id += 1
        req_id = self._id
        self.ws.send(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                raise CDPError(str(msg["error"])[:300])
            return msg.get("result")
        raise CDPError("call timeout")

    def shoot(self, out_path: str, timeout_ms: int = 20_000) -> str:
        """整页截图。**拖动过程中不要用**（会把 puzzle.left 顶到 260）。"""
        import base64

        r = self.call("Page.captureScreenshot", {"format": "png"}, timeout_ms)
        data = base64.b64decode(r["data"])
        with open(out_path, "wb") as f:
            f.write(data)
        return out_path

    def eval(self, js: str, timeout_ms: int = 15_000) -> Any:
        """执行 JS 并返回 by-value 结果。"""
        if not self.ws:
            raise CDPError("not connected")
        self._id += 1
        req_id = self._id
        self.ws.send(
            json.dumps(
                {
                    "id": req_id,
                    "method": "Runtime.evaluate",
                    "params": {"expression": js, "returnByValue": True, "userGesture": True},
                }
            )
        )
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                raise CDPError(str(msg["error"])[:300])
            return msg.get("result", {}).get("result", {}).get("value")
        raise CDPError("eval timeout")

    def eval_json(self, js: str) -> Any:
        v = self.eval(js)
        return json.loads(v) if isinstance(v, str) else v

    # ------------------------------------------------------------ 输入
    def set_focus_emulation(self, enabled: bool = True) -> None:
        """关键：窗口被遮挡时内核会静默丢弃 mousePressed/mouseReleased。

        打开焦点模拟后，页面永远认为自己有焦点，拖动才不会"看起来动了但把手不动"。
        """
        self.fire("Emulation.setFocusEmulationEnabled", {"enabled": enabled})
        time.sleep(0.15)

    def move(self, x: float, y: float) -> None:
        self.fire("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})

    def click(self, x: float, y: float, settle: float = 0.05) -> None:
        self.move(x, y)
        time.sleep(settle)
        self.fire(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": 1},
        )
        time.sleep(settle)
        self.fire(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0, "clickCount": 1},
        )

    def drag(
        self,
        x0: float,
        y0: float,
        distance: float,
        steps: int = 30,
        jitter: float = 1.5,
        framerate: tuple[float, float] = (0.009, 0.017),
        wobble: int = 6,
    ) -> None:
        """拟人横向拖动。

        - easeInOutCubic 速度曲线（起步慢 / 中段快 / 收尾减速）
        - y 轴 ±jitter 抖动
        - 每帧 9–17ms，接近真人
        - 按下前先在附近晃 wobble 次（真人不会一秒内直奔把手）
        """
        for _ in range(wobble):
            self.move(x0 + random.uniform(-24, 24), y0 + random.uniform(-8, 8))
            time.sleep(random.uniform(0.012, 0.026))

        self.move(x0, y0)
        time.sleep(0.10)
        self.fire(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x0, "y": y0, "button": "left", "buttons": 1, "clickCount": 1},
        )
        time.sleep(0.09)

        for k in range(steps + 1):
            p = k / steps
            e = 0.5 * (1 - math.cos(math.pi * p))
            self.fire(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseMoved",
                    "x": x0 + distance * e,
                    "y": y0 + random.uniform(-jitter, jitter),
                    "button": "left",
                    "buttons": 1,
                },
            )
            time.sleep(random.uniform(*framerate))

        time.sleep(0.10)
        self.fire(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseReleased",
                "x": x0 + distance,
                "y": y0,
                "button": "left",
                "buttons": 0,
                "clickCount": 1,
            },
        )
