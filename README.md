<div align="center">

# aliyun-captcha-v3-inpaint-solver

**用 CDP 驱动真实 Chrome 过阿里云验证码 2.0 V3 INPAINTING 拼图 —— 不训练模型，不暴力试错，一次拖准**

`AliyunCaptcha` · `CDP` · `INPAINTING` · `拼图滑块` · `自动化测试`

![Language](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![Runtime](https://img.shields.io/badge/Chrome-158%20headful-4285F4)
![Status](https://img.shields.io/badge/%E5%AE%9E%E6%B5%8B-ModelScope%20DSW%20%E9%80%9A%E8%BF%87-success)
![License](https://img.shields.io/badge/License-MIT-green)

[项目概览](#1-项目概览) · [核心特性](#2-核心特性) · [系统架构](#3-系统架构) · [快速开始](#4-快速开始) · [配置与-api](#5-配置与-api) · [已知限制](#6-已知限制) · [目录结构](#7-目录结构) · [版本记录](#8-版本记录)

</div>

> **项目定位：一套"把最后一步交给人/VLM"的拼图求解器，不是能全自动识别缺口的验证码破解器。**
> 它解决的是"位置已知、怎么拖准"——事件可信、焦点不丢、映射能反解。
> 缺口在哪，仍然要由看得懂图的东西判断：INPAINTING 版本把缺口用生成模型补平了，没有可编程的确定解（9 组失败实验见 [docs/findings.md](docs/findings.md)）。
>
> 仅用于自有账号、自有环境的自动化测试与可用性研究。

**原生事件（isTrusted）** · **二次映射精确反解** · **焦点模拟解决"拖了没反应"** · **对照图让判断一次到位**

---

## 目录

- [1. 项目概览](#1-项目概览)
- [2. 核心特性](#2-核心特性)
- [3. 系统架构](#3-系统架构)
- [4. 快速开始](#4-快速开始)
- [5. 配置与 API](#5-配置与-api)
- [6. 已知限制](#6-已知限制)
- [7. 目录结构](#7-目录结构)
- [8. 版本记录](#8-版本记录)

---

## 1. 项目概览

### 1.1 要解决的问题

阿里云验证码 2.0 的 `V3 INPAINTING` 滑块，和普通拼图滑块不是一回事：

- 拼图被挖走后，缺口区域被生成模型**补平**了，视觉上"没有缺口"；
- 传统解法（OpenCV 模板匹配、边缘检测、YOLO 找缺口）在这类图上**全部失效**——背景平滑区会被误判成缺口；
- 就算知道位置，直接用 Playwright/Selenium 拖也常常"轨迹画出来了、把手纹丝不动"。

结果是：明明只是自动化一个启动流程，却卡在一个 300×300 的图上。

### 1.2 方案

- **接管一个已经登录好的真实浏览器**（`--remote-debugging-port`），不新建 profile、不碰登录态；
- 用 **CDP `Input.dispatchMouseEvent`** 发原生鼠标事件，页面收到 `isTrusted=true`，不走 JS 合成；
- **`Emulation.setFocusEmulationEnabled`** 解决窗口失焦导致 `mousePressed` 被内核静默丢弃的问题；
- 用实测的**二次映射**把"缺口 x"反解成"滑块该拖多远"；
- **不内置缺口识别**：生成一张"拼图放大 + 背景对位带放大 + 标尺"的对照图，交给人眼或多模态模型给一个 x。

不做的事：不训练模型、不伪造设备指纹、不尝试无头环境、不暴力枚举位置。

**算法与判据的完整推导见 [docs/implementation.md](docs/implementation.md)**——按数据流动的顺序
讲清「哪三个信号、为什么是这三个、`strict` 阈值凭什么定在 2、脚本层踩过哪些坑」。

---

## 2. 核心特性

| 能力 | 实现 | 说明 |
|---|---|---|
| 接管已登录浏览器 | `solver/cdp.py::CDP` | 连 `http://127.0.0.1:9222`，按 URL 子串选 tab；不启动新进程、不清理 profile |
| 原生输入事件 | `Input.dispatchMouseEvent` | 走 Blink 输入管线，`isTrusted=true`；JS `new MouseEvent` 拿不到 |
| 解决"拖了没反应" | `Emulation.setFocusEmulationEnabled` | 窗口被遮挡时内核会丢弃 press/release，只有 mousemove 能到页面 |
| 精确反解位移 | `solver/mapping.py` | `left = 0.00355·drag² + 0.077·drag`，实测误差 <1px；支持两点标定 |
| 拟人轨迹 | `CDP.drag()` | easeInOutCubic + y±1.5px 抖动 + 9–17ms/帧 + 按下前晃 6 次 |
| 对照图生成 | `solver/imaging.py` | 拼图 8×、背景对位带 6×、20px 标尺；比"贴到 12 个候选看哪个自然"准得多 |
| 状态判定 | `CaptchaSession.state()` | `popup.className` 含 `hidden` = 通过；含 `show` = 仍在等待 |
| **自动定位（启发式）** | `solver/vote.py` | 灰度 + 放大 4× + 纹理能量差 + 边缘密度差三信号投票；两信号一致才建议拖，实测误差 1px |
| 服务端图直取 | `imaging.fetch_image()` | `data:` URL 与 CDN 直链两种都能处理，不用截图 |

---

## 3. 系统架构

```
你的脚本 / CLI
      │  Python API
      ▼
solver.CaptchaSession ──HTTP /json/list──▶ Chrome DevTools 端点
      │  WebSocket (CDP)                        │
      │                                          ▼
      ├─ Runtime.evaluate  ─────────────▶  页面 DOM（#aliyunCaptcha-*）
      ├─ Input.dispatchMouseEvent ──────▶  真实输入管线（isTrusted）
      ├─ Emulation.setFocusEmulationEnabled
      │
      └─ imaging ──▶ 下载 inpainted_with_mask.png / bitwise_and_result.png
                    └─▶ check.png（给 人 / VLM 看，输出一个 x）
```

| 模块 | 位置 | 职责 |
|---|---|---|
| CDP 客户端 | `solver/cdp.py` | 连接、eval、原生鼠标/拖动、焦点模拟 |
| 映射 | `solver/mapping.py` | 二次映射正解 / 反解 / 两点标定 |
| 图像 | `solver/imaging.py` | 取图、alpha bbox、对照图、贴图复盘 |
| 会话 | `solver/solve.py` | 状态机、inspect、drag_to、结果判定 |
| CLI | `solver/__main__.py` | `state` / `inspect` / `solve` / `mapping` |
| 离线工具 | `tools/make_check_image.py` | 已有两张图时不开浏览器也能出对照图 |

数据流：`DOM` → `两张图` → `对照图` →（人/VLM）→ `x` → `drag_for(x)` → `CDP.drag()` → `popup.className`。

---

## 4. 快速开始

前置：

- Chrome / Chromium（建议有头；无头环境会被判风控）
- 目标站点已登录（用你自己的账号）
- Python 3.10+

```bash
git clone https://github.com/standbyme626/aliyun-captcha-v3-inpaint-solver.git
cd aliyun-captcha-v3-inpaint-solver
pip install -r requirements.txt

# 1) 以调试端口启动 Chrome（示例路径换成你自己的）
google-chrome --remote-debugging-port=9222 --user-data-dir=/tmp/captcha-profile

# 2) 在浏览器里登录目标站点，触发验证弹窗

# 3) 读状态
python -m solver --cdp http://127.0.0.1:9222 state
# {"visible": true, "passed": false, "popup": "window-show", "text": "拖动滑块还原图片",
#  "puzzle_left": 0.0, "slider_left": 0.0, "puzzle_width": 29}

# 4) 生成对照图
python -m solver --cdp http://127.0.0.1:9222 inspect --out check.png
# {"state": {...}, "puzzle": {"width": 29, "y0": 119, "y1": 152, "content_w": 29, "content_h": 33},
#  "check_image": "check.png"}

# 5) 看 check.png：左边是缺的物体，右边是背景同高度带（红字为 x 坐标）
#    判断这块内容属于背景里哪个物体，取它的左缘 x

# 6) 拖过去
python -m solver --cdp http://127.0.0.1:9222 solve --x 70
# {"target_x": 70, "drag": 130.0, "expected_left": 71.02,
#  "passed": true, "visible": false, "puzzle_left": 0.0}
```

预期结果：最后一行 `"passed": true`，页面上的验证弹窗消失。

不想开浏览器、只想离线看对照图：

```bash
python tools/make_check_image.py \
  --bg inpainted_with_mask.png \
  --pz bitwise_and_result.png \
  --out check.png
```

---

## 5. 配置与 API

### 5.1 CLI

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `python -m solver state` | 只读当前验证码状态 | `--cdp`、`--match` |
| `python -m solver inspect` | 取图 + 生成对照图 | `--out`、`--piece-scale`、`--band-scale` |
| `python -m solver solve --x N` | 按目标 x 拖动 | `--steps`（默认 30） |
| `python -m solver mapping --x N` | 只看反解结果，不动浏览器 | `--drag` / `--x` |

退出码：`solve` 通过返回 `0`，未通过返回 `1`。

### 5.2 Python API

```python
from solver import CaptchaSession, drag_for, puzzle_left

s = CaptchaSession("http://127.0.0.1:9222", page_url_contains="mynotebook")
print(s.state().to_dict())

res = s.inspect("check.png")          # 生成对照图
print(res.puzzle)                     # width / y0 / y1 / content_w / content_h

print(drag_for(70))                   # 130.0
print(puzzle_left(130))               # 71.02

out = s.drag_to(70)                   # 开焦点模拟 → 拟人轨迹 → 判结果
print(out["passed"], out["text"])
s.close()
```

### 5.3 映射

| 方向 | 公式 |
|---|---|
| 正解 | `puzzle.left = 0.00355·drag² + 0.0770·drag` |
| 反解 | `drag = (−0.0770 + √(0.0770² + 4×0.00355·x)) / (2×0.00355)` |

换站点/换版本时用两次实测标定：

```python
from solver.mapping import calibrate
a, b = calibrate(d1=100, left1=41.7, d2=200, left2=157.4)
```

### 5.4 自动定位（`vote`）

```bash
# 在线：直接从页面取图并扫描
python -m solver vote --out vote.png
# 离线：已有两张图时
python -m solver vote --bg inpainted_with_mask.png --pz bitwise_and_result.png --out vote.png

# 输出
# {"puzzle_width": 34, "content_y": [129, 173], "consistent": true, "strict": true,
#  "candidates": [{"x": 209.8, "score": 0.99, "rank": {"gray": 905, "texture": 1, "edge": 0}, "agreed": true, "strict": true}, ...],
#  "advice": "texture/edge 都排第一梯队，可以直接拖 x=209.8"}
```

三个信号：

| 信号 | 计算 | 方向 |
|---|---|---|
| 灰度差 | 拼图可见区域 vs 背景同窗口 | 越小越好（权重 0.4，区分度最弱） |
| 纹理能量差 | 放大 4× 后 Laplacian 标准差之差 | **越大越好**（缺口被抹平，能量低） |
| 边缘密度差 | 放大 4× 后 Canny 密度之差 | **越大越好** |

**判据用 `strict`，不是 `consistent`。**

- `strict: true` = `rank_texture <= 2 且 rank_edge <= 2`，两个独立信号**都排到第一梯队** → 直接 `solve --x`
- `consistent`（阈值 30）已被证明太松，2026-12-11 下午 7 张大碎片里放行了 5 张错的

实测：`strict` 4 次放行命中 3 次（**75%**），`consistent` 另有 5 次误放行。
`(634, 0, 0)` 这种双第一也错过一次，所以它是强先验，不是判定式。详见 [docs/findings.md](docs/findings.md) 第 9 节。

碎片宽度 < `MIN_PUZZLE_WIDTH`（22）时 `solve` 会直接抛 `PuzzleTooSmall` 并返回退出码 2，
**不浪费一次 verify 提交**——这种图上任何统计信号都不可靠，刷新换图更划算。

---

## 6. 已知限制

- **自动定位是启发式，但判据可以很硬。** `vote` 在灰度+放大后用纹理/边缘两信号投票；只有 `strict`（两个信号都排第一梯队）才直接拖，实测 4 次放行命中 3 次（75%）。碎片宽 < 22 直接跳过。
- **`passed` 不是成功判据。** 它只看弹窗 class 含不含 `hidden`，换图那一瞬间同样是 true。真判据是 `POST /api/v1/notebooks` 返回 200，或实例状态变 `Starting`。
- **绝对不要拦 captcha 域名。** 用 `Network.setBlockedURLs` 拦 `*captcha-open*.aliyuncs.com*` 会顺手拦掉 verify 请求，SDK 拿不到凭证，生成的 `CaptchaVerify` 必被服务端拒（403 10018910003），而弹窗会正常关闭，极具迷惑性。
- **必须有头 + 真实环境。** headless、无 GPU、屏幕外窗口都会显著降低通过率；窗口被遮挡时即使开了焦点模拟，也建议把窗口挪回可见区域。
- **有时效。** 弹窗停留约 3–5 分钟会变「验证超时」，此时怎么拖都判失败；分析与拖动要压在 60–90 秒内。
- **失败即换图。** 一张挑战只给一次机会；失败后 `bg`/`pz` 的 MD5 会变，不能用旧答案重试。
- **低频是底线。** 每次拖动 = 一次 verify 请求；连续失败会抬升账号风控等级。
- **站点差异。** 映射系数 A/B 可能不同；不同站点的元素 id 前缀也可能不同（`solver.solve.DEFAULT_SEL` 可覆盖）。
- **不处理后续风控。** 有些站点在验证码之后还有第二层行为风控（如 baxia），本项目的通过不代表整条链路通过。

---

## 7. 目录结构

```
aliyun-captcha-v3-inpaint-solver/
├── solver/
│   ├── cdp.py            # CDP 连接 / 原生输入 / 焦点模拟 / 拟人拖动
│   ├── mapping.py        # 二次映射正解、反解、两点标定
│   ├── imaging.py        # 取图、alpha bbox、对照图、贴图复盘
│   ├── solve.py          # CaptchaSession：状态机 + inspect + drag_to
│   └── __main__.py       # CLI：state / inspect / solve / mapping
├── tools/
│   └── make_check_image.py   # 离线生成对照图
├── examples/
│   └── modelscope_dsw_start.py   # 魔搭 DSW 启动验证的人机协同示例
├── docs/
│   ├── findings.md       # 9 组失败实验、4 次失败归因、成功参数
│   └── implementation.md # 实现说明：算法链路、判据推导、脚本层、实测数据
├── requirements.txt
└── LICENSE
```

---

## 8. 版本记录

当前：**v0.4.0** · 2026-12-11 · Python 3.10+ / Chrome 158 headful 实测

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.4.0 | 2026-12-11 | **判据收紧**：`Candidate.strict`（rank 双第一）取代 `consistent`；`MIN_PUZZLE_WIDTH=22` + `PuzzleTooSmall`，碎图不再浪费提交；两次完整启动实测 2/2 命中；补第 9 节 findings + 新增 [docs/implementation.md](docs/implementation.md) |
| v0.3.0 | 2026-12-11 | 新增 `vote`：灰度 + 放大 4× + 纹理/边缘双信号投票；实测命中（x=188 vs 实际 189）；`__init__` 改延迟导入，离线工具不再依赖 websocket-client |
| v0.2.0 | 2026-12-11 | 首次公开：CDP 会话、二次映射反解、焦点模拟、对照图工具、魔搭示例；记录 9 组失败实验与一次成功案例 |
| v0.1.0 | 2026-12-11 | 内部实验脚本（未公开） |

### 实测补充

同一晚 5 次尝试的结果，可作为"什么会失败"的参考：

| # | 位置 | 结果 | 真因 |
|---|---|---|---|
| 1 | x=36 | 失败 | 位置错（按"贴上去最自然"猜的） |
| 2 | x=100 | 失败 | 位置错 |
| 3 | x=158 | 超时 | 挑战放了 10 分钟 |
| 4 | x=72 | 失败（事件已生效，left=71.0） | 差 2px 也算错 |
| 5 | **x=70** | **通过** | 判断依据换成"拼图内容属于哪个物体" |

详见 [docs/findings.md](docs/findings.md)。

---

## License

MIT。第三方参考：`xaoLiu1222/aliyun-captcha-v3-inpainting-solver`（映射系数与 AI 识图思路）、`ocsjs/ocs-desktop`（`puzzle.style.left` 语义与增量补正）、`kangleyao/slider-captcha-lab`（轨迹形态研究）。
