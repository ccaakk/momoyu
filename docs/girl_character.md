# 小鲸娘 · 图片生成清单、命名与提示词

只需要生成图片时看这一份。所有运行帧最终交付为 **480×640、透明背景 PNG**，
角色脚底统一落在 **y=600**，水平中心 **x=240**。放入 `assets/girl/`，文件名严格照下表。

---

## 1. 需要生成哪些图

### 最低配置（4 张，缺了不会启用）

| 文件名 | 内容 |
|---|---|
| `idle_0.png` | 正面睁眼、中性表情、全身站立 |
| `idle_1.png` | 同一姿势的呼吸帧（胸口/发梢轻微上抬） |
| `blink_half.png` | 半闭眼 |
| `blink_closed.png` | 闭眼 |

### 推荐追加（5 张，没有会自动形变生成）

| 文件名 | 内容 |
|---|---|
| `press_1.png` | 被点击时第一段轻压扁 |
| `press_2.png` | 第二段更扁 |
| `press_rebound.png` | 回弹，略拉长 |
| `jump_stretch.png` | 起跳拉伸 |
| `jump_land.png` | 落地压扁 |

### 可选（3 张）

| 文件名 | 内容 |
|---|---|
| `idle_sway_l.png` | 待机上半身轻微左倾 |
| `idle_sway_r.png` | 待机上半身轻微右倾 |
| `mini.png` | 头部特写，用于 20px 托盘图标，建议 256×256，方形 |

### 仅作参考、不参与运行（2 张）

| 文件 | 内容 |
|---|---|
| `docs/girl_ref/four_view.png` | 四视图设定图，2048×2048 |
| `docs/girl_ref/idle_reference.png` | 选定的正面全身高分辨率原图 |

> 四视图不直接当动画帧用，只用来锁定发型、服装、配色和比例。

---

## 2. 通用角色提示词（BASE）

后面每张图都在 BASE 上追加一句变化描述。

```text
cute chibi anime whale girl mascot, full body, front-facing, 2.5 head tall
proportions, big head and small body, deep navy-blue bob hair with a soft ahoge
and pale ice-blue tips, pale ice-blue sailor dress with white collar and navy
ribbon, small two-lobed whale-tail hair ornament on one side, small whale-tail
bow at the back, huge glossy deep-blue eyes with double white catchlights, rosy
blush cheeks, tiny gentle smile, smooth cel-shaded anime style, soft matte vinyl
toy material, thick clean dark navy outline #0B1B2E, top-left soft studio
lighting, pale ice-blue rim light, clean readable silhouette, neutral standing
pose, arms slightly away from body, white rounded shoes, full body visible from
head to toe, centered, transparent background, no shadow, high resolution
```

---

## 3. 每张图的提示词

> 下面 `[BASE]` 表示把第 2 节整段替换进来，再拼上后面的变化描述；
> 不是让模型识别方括号。

### `idle_0.png`

```text
[BASE] + eyes fully open, calm neutral expression, standing still
```

### `idle_1.png`

```text
[BASE] + same exact pose and same framing as idle_0, subtle inhale, chest and
hair tips lifted 1-2%, identical silhouette, eyes fully open
```

生成建议：对 `idle_0` 做小幅纵向缩放或低重绘（denoise 0.2–0.3），不要重新整张生成。

### `blink_half.png`

```text
[BASE] + same exact pose as idle_0, eyelids half closed, upper eyelid covering
half of the iris, relaxed expression
```

### `blink_closed.png`

```text
[BASE] + same exact pose as idle_0, eyes gently closed, calm downward-curving
eyelid lines, relaxed expression, no visible iris
```

生成建议：只遮罩眼睛区域做 inpaint，固定 seed，避免脸型漂移。

### `press_1.png`

```text
[BASE] + same character, squashed slightly vertically, body compressed by 3%,
head slightly larger, surprised cute expression
```

### `press_2.png`

```text
[BASE] + same character, squashed more strongly, body compressed by 8%, head and
cheeks wider, eyes squeezed happily, small open smile
```

### `press_rebound.png`

```text
[BASE] + same character, rebound stretch, body elongated vertically by 2%, happy
expression
```

### `jump_stretch.png`

```text
[BASE] + same character, jumping upward, body stretched vertically by 3%, arms
slightly raised, hair tips flowing up, excited happy face
```

### `jump_land.png`

```text
[BASE] + same character, landing squash, body compressed vertically by 3%, knees
slightly bent, relieved smile
```

### `idle_sway_l.png` / `idle_sway_r.png`

```text
[BASE] + same character, upper body leaning 2 degrees to the left / right, weight
shifted, hair tips swinging slightly, gentle smile
```

### `mini.png`

```text
cute chibi anime whale girl head and shoulders icon, front-facing, deep navy bob
hair with ahoge, whale-tail hair ornament, huge glossy deep-blue eyes with double
catchlights, rosy blush, tiny smile, thick dark navy outline, cel-shaded, plain
transparent background, centered, no body, no shadow, 1:1
```

### 四视图 `docs/girl_ref/four_view.png`

```text
character turnaround sheet, cute chibi anime whale girl, same character, four
views: front view, left side view, back view, three-quarter front view, same
scale, same baseline, same lighting direction, same color palette, evenly
spaced, no overlap, full body from head to toe, deep navy bob hair with ahoge,
ice-blue sailor dress, whale-tail hair ornament, huge glossy eyes with double
catchlights, thick dark navy outline, cel-shaded, transparent background,
no shadow, no text, 2048x2048
```

### 备选：精灵图（一次生成多帧）

精灵图只是生成时的中间产物，程序**不直接读取**它。文件命名建议：

```text
docs/girl_ref/sprite_sheet_4x4.png
```

生成后用脚本切成单帧，再按第 1 节的文件名放进 `assets/girl/`。
4×4 网格与帧的对应关系：

| 行 | 第 1 格 | 第 2 格 | 第 3 格 | 第 4 格 |
|---|---|---|---|---|
| 第 1 行 | `idle_0.png` | `idle_1.png` | `idle_sway_l.png` | `idle_sway_r.png` |
| 第 2 行 | `blink_half.png` | `blink_closed.png` | 空 | 空 |
| 第 3 行 | `press_1.png` | `press_2.png` | `press_rebound.png` | 空 |
| 第 4 行 | `jump_stretch.png` | `jump_land.png` | 空 | 空 |

空格必须完全透明。精灵图提示词：

```text
4x4 sprite sheet, 2048x2048, 512x512 per cell, same chibi whale girl, same scale
and baseline in every cell, front-facing, row 1: idle, idle breathing, sway left,
sway right; row 2: blink half, blink closed, two empty transparent cells; row 3:
squash light, squash strong, rebound, one empty transparent cell; row 4: jump
stretch, jump land, two empty transparent cells; transparent background, no
shadow, no grid lines, no text
```

---

## 4. 负向提示词

```text
realistic, photorealistic, 3d render, adult, mature, tall proportions, long legs,
extra limbs, extra fingers, deformed hands, bad anatomy, asymmetric eyes,
cross-eyed, sharp teeth, open mouth, scary expression, complex background,
scenery, floor, drop shadow, ground shadow, text, watermark, logo, cropped head,
cropped feet, cut off, multiple characters, different outfit, inconsistent
colors, blurry, low contrast, muddy colors, thin outline, neon colors, metallic
reflection
```

---

## 5. 平台参数

| 平台 | 参数 |
|---|---|
| Midjourney | `--ar 1:1 --v 6.1 --style raw --q 2 --seed <固定值>` |
| DALL·E 3 | 直接用整段描述，末尾追加 "transparent background, single character, full body, no shadow" |
| SD / ComfyUI | 1024×1024，CFG 5–7，28–35 steps，DPM++ 2M Karras，hires fix 1.5x，ADetailer 修脸 |
| 保一致性 | 所有帧固定同一个 seed；`idle_1` / 眨眼用 img2img 或局部 inpaint，不要整图重绘 |
| 抠图 | rembg / SAM 去背景 |

---

## 6. 出图后的统一处理

1. 抠图，去掉投影和背景。
2. 放入 **480×640** 透明画布：脚底 `y=600`，水平中心 `x=240`。
3. 所有帧保持同一角色宽度、同一光位、同一基线，误差 ≤ 2px。
4. 按第 1 节表格命名，全部放进 `assets/girl/`。
5. 头像 `mini.png` 可任意尺寸，但必须是正方形、透明背景。

---

## 7. 交付自检

- [ ] `idle_0`、`idle_1`、`blink_half`、`blink_closed` 四张齐全
- [ ] 全部 480×640，脚底都在 y=600
- [ ] 正面全身，2.5–3 头身，头顶到鞋底完整
- [ ] 无背景、无投影、无文字、无裁切
- [ ] 透明边缘干净，无白边/黑边
- [ ] 四张最低配置里，发型、服装、配色、脸型完全一致
- [ ] 眨眼帧是自然眼睑，不是把眼睛涂黑
