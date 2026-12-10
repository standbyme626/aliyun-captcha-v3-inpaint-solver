# 实测记录：阿里云验证码 2.0 V3 INPAINTING

> 环境：Chrome 158（Windows 真机，headful），CDP over SSH 隧道到 Linux 侧脚本；目标站点 ModelScope 免费实例启动。
> 时间：2026-12-11 凌晨，单账号、单实例、低频尝试。

## 1. 形态确认

页面加载 `o.alicdn.com/captcha-frontend/aliyunCaptcha/AliyunCaptcha.js`，弹窗文案「请完成安全验证 / 拖动滑块还原图片」。

DOM（**全部在顶层 document，不在 iframe**）：

| 元素 | 含义 | 实测尺寸 |
|---|---|---|
| `#aliyunCaptcha-window-popup` | 弹窗容器 | 332×420 |
| `#aliyunCaptcha-img` | 背景图（已 inpaint） | 300×300 |
| `#aliyunCaptcha-puzzle` | 拼图条 | 每次不同：76 / 62 / 28 / 29 / 32 × 300 |
| `#aliyunCaptcha-overlay` | 白色半透明遮罩 | 300×300 |
| `#aliyunCaptcha-sliding-body` | 轨道 | 300×40 |
| `#aliyunCaptcha-sliding-slider` | 把手 | 40×40 |
| `#aliyunCaptcha-sliding-text` | 提示文案 | — |

拼图条的可见内容 = alpha 通道非零的矩形（每次高度不同：45 / 27 / 15 / 33 / 42 px）。

## 2. 服务端资源可直接下载

从 Network 面板可看到两个静态资源，**不需要浏览器、不需要截图**：

```
https://static-captcha.aliyuncs.com/qst/aigc/online/{2|3}/{uuid}/inpainted_with_mask.png   # 背景
https://static-captcha.aliyuncs.com/qst/aigc/online/{2|3}/{uuid}/bitwise_and_result.png     # 拼图条
```

`#aliyunCaptcha-img.src` 有时直接指向该 URL，有时是 `data:image/png;base64,...` 内联，两种都要能处理。

## 3. 为什么 OpenCV 一类方法全部失效

缺口被生成模型补平，**原位置没有可对齐的纹理**；同时拼图内容常是常见物体（锅盖、手指、蜡烛），背景中存在同类纹理 → 双重歧义。

九组实验（背景 300×300、拼图内容 76×45 与 62×27 各一轮）：

| 方法 | 最佳结果 | 判断 |
|---|---|---|
| 带 alpha mask 的 `matchTemplate` (TM_CCORR_NORMED) | 0.826，x=125–131 连续同分 | 峰是平的 |
| 多尺度匹配（0.6–2.0 共 13 档） | 0.817–0.895，峰值锐度 0.06–0.09 | 无尖峰 |
| 固定 y 对齐逐列 SSD | 最小差异 98.2 | 等于没匹配 |
| 固定 y 对齐 NCC | 0.234 | 相关性近零 |
| 全图列接缝（相邻列灰度差） | 最高 44.75 vs 均值 7.22 | 有信号但不唯一 |
| 限定 y 带低频列（找修补区） | x=137–188 | 落在天空区，与拼图内容矛盾 |
| 接缝连续性（贴图后边界梯度） | x=36，57.3（最差 118） | 区分度不足 |
| 边缘密度（找被抹平区域） | x=0 最低，向右单调升 | 被"左简右繁"趋势主导 |
| HoughLinesP 竖直线 | 稳定线 x=158、长 124 | 长度与缺口高度 89 不符 |

结论：**自动定位这条路在本形态下不可行**，必须由人眼或多模态模型判断。

## 4. 映射是确定的二次关系

一次实测：

```
drag = 200   →  #aliyunCaptcha-puzzle.style.left = 157.396px
              #aliyunCaptcha-sliding-slider.style.left = 200px

0.00355×200² + 0.0770×200 = 157.4     （误差 0.004）
```

另一次：`drag = 132 → left = 71.004`，公式给 71.9（误差 0.9，仍在 1px 内）。

反解：

```
drag = (−0.077 + √(0.077² + 4×0.00355·x)) / (2×0.00355)
```

站点不同可能用不同 A/B，`solver.mapping.calibrate()` 支持用两次实测反算。

## 5. 四个容易踩的坑

### 5.1 窗口失焦 → mousePressed 被静默丢弃

症状极具欺骗性：**鼠标轨迹画出来了、把手纹丝不动**，`puzzle.style.left` 始终 0。

原因：窗口被别的程序压住时，内核丢弃 `mousePressed/mouseReleased`，只有 `mousemove` 能到页面。

修复：

```python
cdp.fire("Emulation.setFocusEmulationEnabled", {"enabled": True})
```

打开后 `document.hasFocus()` 恒为 True，此后每次拖动都生效。

### 5.2 挑战有时效

弹窗停留约 3–5 分钟后会变成「验证超时，请关闭后重试」。此时拖动"看起来成功"但永远判失败。
分析 + 拖动要控制在 60–90 秒内。

### 5.3 失败即换图

失败后 `bg` / `pz` 的 MD5 立即变化，且滑块复位到 0。
**每次尝试都是一次新挑战**，不能"记住上次的答案"。

### 5.4 拖动次数要少

每次拖动 = 一次 verify 请求。低频是底线：一次命中，别暴力试。

## 6. 成功案例（一次命中）

| 项 | 值 |
|---|---|
| 背景 | 人物侧脸，300×300 |
| 拼图 | 宽 29，内容 y=119–152（33 高），画面是**两根手指/指甲的近景** |
| 判断依据 | 拼图内容对应背景里那条**白色手臂**，取左缘 x=70 |
| drag | 130.0 |
| 帧数 | 30，easeInOutCubic + y±1.6px + 9–17ms |
| 结果 | `window-show → window-hidden`，T001 通过 |

对比：同一晚 4 次失败（x=36 / x=100 / x=158 超时 / x=72 差 2px）。

**判定标准不是"贴上去最自然"**——那个方法在 INPAINTING 上会给出错误答案；而是"拼图内容在语义上属于背景里哪个物体，取那个物体的左缘"。

## 7. 生成对照图为什么有效

把拼图内容放大 8 倍、背景对应 y 带放大 6 倍并画 20px 标尺，并排放在一张图里：

- 左边：缺的是什么（手指、锅盖、蜡烛、罐子……）
- 右边：它在画面里落在哪个物体的水平位置

实测：缩略图下判断会偏（曾把 x=70 判成 132、把 x=200 判成 158），放大到能看清物体结构后一次就对。
