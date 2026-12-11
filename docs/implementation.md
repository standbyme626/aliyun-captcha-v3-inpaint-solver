# v0.4.0 实现说明

> 本文按**数据流动的顺序**讲这个仓库是怎么工作的：一张图进来，经过哪些计算，
> 凭什么给出一个 `x`，这个数又怎么变成滑块上的一次拖动。
>
> 全程没有一个神经网络参与运行时决策——算法是 OpenCV 的二阶统计量，
> 脚本是 CDP 协议封装，映射是一元二次方程。

---

## 0. 一句话

**取两张图 → 扫一遍给出一个数 → 反解成滑块位移 → 拟人地拖过去 → 只看服务端返回码。**

算法只有一个函数（`solver/vote.py::vote`），脚本层负责"让这个数真的落到页面上"。

---

## 1. 整条链路

```
浏览器 DOM 里的两个 src
      │  不截图，直接 fetch CDN
      ▼
bg 300×300（已被 inpaint 补平）  +  pz W×300 RGBA（alpha = 缺口形状）
      │  vote()
      ▼
放大 4× 的灰度图上滑窗，每个位置算三个数 → 归一化加权 → 每个 x 一个 score
      │  同时记下三个信号各自的名次
      ▼
rank_texture ≤ 2 且 rank_edge ≤ 2 ?
      ├─ 否 → 点刷新，换一张图（成本 1 秒，不发提交）
      └─ 是 → drag_for(x) 二次方程反解
                   ▼
          Input.dispatchMouseEvent × 30 帧拟人轨迹
                   ▼
          POST /api/v1/notebooks  ← 只有 200 才算真的过
```

---

## 2. 算法：`solver/vote.py`

### 2.1 为什么偏偏是这三个信号

先把问题说清楚：**缺口已经被生成模型补平了**，所以"找缺口"这个动作在像素层面是找不到的——图上没有缺口。

能找的是**"被抹过"的痕迹**。inpaint 出来的区域有两个必然特征：

1. **纹理能量低** —— Laplacian 标准差小（真纹理是高频抖动的，生成的偏平滑）
2. **边缘密度低** —— Canny 白点少

而拼图块本身是**从原图上抠下来的真纹理**。于是：

- **正确位置**：背景窗口（平） vs 拼图（有纹理） → **差最大**
- **错误位置**：背景窗口也是真纹理 → 差小

**注意方向和模板匹配是反的**：不是找"最像"，是找"最不像"。

这一点是踩了很多次才想明白的：最早用 `matchTemplate`、接缝颜色、边缘对齐，全部失败
（9 组实验见 [findings.md](findings.md) 第 3 节），因为它们都在问"哪里最像"。

第三个信号是灰度差（颜色），但实测区分度最弱（73.72 / 73.86 / 73.91 三连，基本是噪声），
权重压到 0.15。

### 2.2 具体计算

```python
# 1. 从 alpha 取出缺口的垂直范围和宽度
ys, _ = np.where(al > 10); y0, y1 = ys.min(), ys.max() + 1; W = pz.shape[1]

# 2. 转灰度、放大 4 倍（0.25px 精度）
gb4 = cv2.resize(gray(bg), fx=4, fy=4, INTER_CUBIC)
gp4 = cv2.resize(gray(pz), fx=4, fy=4, INTER_CUBIC)

# 3. 背景和拼图各自算 Laplacian / Canny
lap_b, lap_p   = Laplacian(gb4), Laplacian(gp4)
edge_b, edge_p = Canny(gb4, 40, 120), Canny(gp4, 40, 120)

# 4. 拼图的基准值（只在 alpha mask 内算）
pz_lap_std   = lap_p[Y0:Y1][m].std()
pz_edge_mean = edge_p[Y0:Y1][m].mean()

# 5. 滑窗（步长 1 = 原图 0.25px，共 1065 个位置）
for off in range(gb4.shape[1] - W4 + 1):
    win_g = gb4[Y0:Y1, off:off + W4]
    win_l = lap_b[Y0:Y1, off:off + W4]
    win_e = edge_b[Y0:Y1, off:off + W4]
    gray_diff   = |win_g[m] - pz_g|.mean()
    texture_gap = |win_l[m].std()   - pz_lap_std|
    edge_gap    = |win_e[m].mean()  - pz_edge_mean|

# 6. 归一化 + 加权
n_gray = normalize(gray_diff, invert=True)   # 差越小越好
n_tex  = normalize(texture_gap)              # 差越大越好
n_edge = normalize(edge_gap)                 # 差越大越好
score  = 0.15*n_gray + 0.425*n_tex + 0.425*n_edge
```

两个细节值得说：

**为什么放大 4 倍**：原图只有 300 个整数位置，太粗。0.25px 步长能把峰定位到亚像素，
成功那次 `expected_left = 209.8` 才对得上。

**为什么用 std 而不是均值**：缺口区被抹平后，**亮度和周围差不多**（所以灰度差基本没有
区分度），但**抖动幅度差很多**。std 抓的是"抖不抖"，不是"亮不亮"。

### 2.3 判据：`strict`

每个候选 x 除了 score，还带三个**名次**：在 1065 个位置里，灰度 / 纹理 / 边缘各自排第几。
这些名次是分别对三个数组 `argsort` 得到的，和加权后的 score 独立。

v0.3.0 用的是：

```python
consistent = rank_texture < 30 and rank_edge < 30
```

**太松了**——2026-12-11 下午的 7 张大碎片里，放行了 5 张错的。这就是"试了很多次都不中"
的真正来源：不是算法找不到，是判据不知道该拒绝。

v0.4.0 改成：

```python
strict = rank_texture <= 2 and rank_edge <= 2
```

判定样本（含 1 个反例）：

| rank(gray, tex, edge) | strict | 实际结果 |
|---|---|---|
| (905, 1, 0) | ✅ | 200 通过 |
| (1001, 1, 0) | ✅ | 200 通过 |
| (10, 9, 7) | ❌ | 403 |
| (1070, 0, 22) | ❌ | 未提交 |
| (24, 394, 40) | ❌ | 未提交 |
| (18, 9, 173) | ❌ | 未提交 |
| (599, 5, 56) | ❌ | 未提交 |
| (104, 24, 13) | ❌ | 未提交 |
| **(634, 0, 0)** | **✅** | **403（反例）** |

**判据对了 8/9。** `(634, 0, 0)` 是后来第三次启动时才碰到的反例——texture 和 edge
都排第一，答案仍然错。所以 `strict` 是强先验而非判定式，实测放行 4 次命中 3 次（75%）。

阈值用 2 而不是 0：扫描是 0.25px 步长，同一个峰天然会占掉相邻 2–3 个名次。

背后那句规律：**真缺口的两个二阶信号会同时到极值；伪峰只能骗过其中一个。**

### 2.4 碎片下限

`w < 22` 直接不判。11×14 只有 154 个不透明像素，任何统计量都分不清
"缺口被抹平"和"画面本来就平"。

`drag_to` 会抛 `PuzzleTooSmall`，CLI 退出码 2，**连一次 verify 提交都不发**。
刷新的成本是一秒多，提交一次的成本是一次风控计数——用后者去赌前者不划算。

实测 6 张 w<22 的图全部正确跳过，0 误提交。

---

## 3. 脚本层：让这个数字落到页面上

### 3.1 取图：绝对不截图

`Page.captureScreenshot` 会把 `puzzle.left` 顶到 260（最大值），拖动状态直接坏掉
——这是实测踩到的坑，不是理论担心。

所以图是从服务端 CDN 直取：

```
static-captcha.aliyuncs.com/qst/aigc/online/{2|3}/{uuid}/inpainted_with_mask.png   ← 背景
static-captcha.aliyuncs.com/qst/aigc/online/{2|3}/{uuid}/bitwise_and_result.png     ← 拼图条
```

从 `#aliyunCaptcha-img.src` 拿到 URL，`data:image/png;base64,` 内联和 http 直链两种都要处理。

### 3.2 焦点模拟：不解这个，后面全白干

Chrome 在窗口被遮挡时会**静默丢弃** `mousePressed` / `mouseReleased`，只有 `mouseMoved`
能进页面。症状极具欺骗性：轨迹在画、`puzzle.left` 恒为 0、页面毫无反应。

```python
Emulation.setFocusEmulationEnabled {enabled: true}
```

`drag_to` 每次拖动前都会调一次，不做假设。

### 3.3 映射：为什么是二次的

实测 `drag = 200 → puzzle.left = 157.396px`，而

```
0.00355×200² + 0.0770×200 = 142 + 15.4 = 157.4  ✅
```

把手到拼图的传动带惯性，不是 1:1。反解就是解一元二次方程：

```python
drag = (-B + sqrt(B² + 4A·x)) / (2A)
```

换站点/换版本时用 `calibrate(d1, left1, d2, left2)` 拖两次就能标定新的 A、B。

### 3.4 拟人轨迹

```python
# 按下前先在把手附近晃 6 次（真人不会一秒内直奔把手）
for _ in range(6): move(x0 ± 24, y0 ± 8); sleep(12–26ms)

mousePressed → sleep(90ms)

# 30 帧，easeInOutCubic（余弦），y 轴 ±1.5px 抖动，每帧 9–17ms 随机
for k in range(steps + 1):
    e = 0.5 * (1 - cos(pi * k / steps))
    mouseMoved(x0 + distance * e, y0 + random.uniform(-1.5, 1.5))
    sleep(random.uniform(0.009, 0.017))

sleep(100ms) → mouseReleased
```

### 3.5 事件必须走 CDP 原生

`Input.dispatchMouseEvent` 走 Blink 输入管线，页面收到的是 `isTrusted = true`。
JS 里 `new MouseEvent()` 合成的事件拿不到这个标记，验证码直接判死。

### 3.6 判据上还有两个坑

**坑一：`passed` 会假阳性。** `State.passed` 只看 `popup.className` 含不含 `hidden`，
而**换图那一瞬间它同样是 hidden**。所以它不能当"服务端接受了"的证据。

真判据只有两个：

- `POST /api/v1/notebooks` 返回 `200`
- 实例状态变成 `Starting` / `Running`

**坑二：绝对不能拦 captcha 域名。** 为了"锁住图片不换"曾用
`Network.setBlockedURLs` 拦 `*captcha-open.aliyuncs.com*`，结果把**验证码自己的 verify
请求**也拦了——SDK 拿不到通过凭证，生成的 `CaptchaVerify` 是废的，服务端一律回：

```
403 {"Code":10018910003,"Message":"安全验证失败，请重试"}
```

而弹窗会正常关闭，看起来像成功了。更坑的是 `captcha-open-b.aliyuncs.com` 是备用域名，
拦一个还会从另一个走。

---

## 4. 一次真实运行里发生了什么

2026-12-11 13:44，第二次完整启动（关实例 → 重新拉起）：

```
轮 0–4   w = 18, 12, 17, 11, 16      → w<22，刷新
轮 5     w = 29  rank=(1070, 0, 22)   → edge 第 22，刷新
轮 6     w = 58  rank=(24, 394, 40)   → texture 第 394，刷新
轮 7     w = 17                        → 刷新
轮 8     w = 32  rank=(18, 9, 173)    → edge 第 173，刷新
轮 9     w = 11                        → 刷新
轮 10    w = 95  rank=(599, 5, 56)    → edge 第 56，刷新
轮 11    w = 29  rank=(104, 24, 13)   → 都不第一，刷新
轮 12–13 w = 16, 16                    → 刷新
轮 14    w = 48  rank=(1001, 1, 0)    → strict ✅ 拖 x=93.2
                                        POST 200 → 15 秒后 Running
```

**15 轮 / 13 次刷新零提交 / 1 次提交直接命中 / 74 秒。**

同日下午第一次：2 轮、1 次提交，`w=64 rank=(905, 1, 0) → x=209.8 → 200`，150 秒 Running。

第三次（同日 15:47，同样关实例再拉起）——**这轮出现了第一个反例**：

```
轮 0    w = 29  rank=(1070, 0, 22)  → edge 第 22，刷新
轮 1    w = 60  rank=(495, 3, 239)  → edge 第 239，刷新
轮 2    w = 18                       → 刷新
轮 3    w = 113 rank=(634, 0, 0)    → strict ✅ 拖 x=187.0 → 403 ❌
轮 4    w = 57  rank=(504, 0, 8)    → edge 第 8，刷新
轮 5    w = 61  rank=(15, 0, 0)     → x=0 跳过了（等于没拖）
轮 6    w = 42  rank=(183,13,426)   → 刷新
轮 7    w = 17                       → 刷新
轮 8    w = 30  rank=(40, 0, 144)   → 刷新
轮 9    w = 43  rank=(165, 0, 0)    → x=0 跳过
轮 10   w = 8                        → 刷新
轮 11   w = 24  rank=(683, 1, 50)   → edge 第 50，刷新
轮 12   w = 126 rank=(267, 2, 0)    → strict ✅ 拖 x=106.8 → 200 ✅
                                      10 秒后 Running
```

**13 轮 / 2 次提交 / 40 秒**，其中第 3 轮的 `(634, 0, 0)` 是双第一却拖错的第一个反例。

三次合计：**strict 判据 4 次放行，3 次命中（75%）**，平均 10 轮 / 1.3 次提交 / 51 秒。

---

## 5. 代码地图

| 文件 | 约行数 | 职责 |
|---|---|---|
| `solver/vote.py` | 215 | 三信号扫描、归一化加权、名次、`strict` 判据。只依赖 numpy / cv2 |
| `solver/mapping.py` | 55 | 二次映射正解 / 反解 / 两点标定 |
| `solver/imaging.py` | 130 | 取图、alpha bbox、对照图（拼图 8× + 背景带 6× + 20px 标尺） |
| `solver/cdp.py` | 235 | CDP 连接、`call` / `fire`、原生鼠标、焦点模拟、拟人拖动 |
| `solver/solve.py` | 245 | `CaptchaSession`：状态机、`inspect`、`drag_to`、`PuzzleTooSmall` |
| `solver/__main__.py` | 145 | CLI：`state` / `inspect` / `vote` / `solve` / `mapping` |

---

## 6. 边界与没做的事

- **不是破解器。** 算法只回答"缺口大概率在哪个 x"，不保证对；`strict` 之外一律建议换图。
- **不训练模型。** 没有神经网络参与运行时。试过 `sb-decision`（151M 文本路由模型），
  实测对数值完全不敏感（宽度从 8px 扫到 150px，它的输出恒为 0.999），已弃用。
- **不暴力枚举。** 一次提交就是一次 verify 请求，连续失败会抬升账号风控等级。
- **不处理后续风控。** 有的站点在验证码之后还有第二层行为风控（如 baxia），
  本仓库的通过不代表整条链路通过。
- **站点差异。** 映射系数 A/B 和元素 id 前缀都可能不同，`DEFAULT_SEL` 与 `calibrate()`
  就是留给这种情况的口子。

---

## 7. 当前瓶颈

判据已经够用了（4 次放行命中 3 次，75%），瓶颈在**好图出得太少**：
多次运行里能打的图只占 13% 左右。真正该做的是提高"好图产出率"，而不是继续抠判据。

下一步两个方向：

1. 压缩刷新等待（2.2s → 1.5s），15 轮能压到 50 秒内
2. 在 rank 不合格但碎片够大时，用别的独立信号补一轮判定，而不是直接扔掉
   —— 前提是先把被跳过的那些图也拖一次拿到真值，否则没有标签可统计
