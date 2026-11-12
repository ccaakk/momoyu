# 大肥鱼"阿鲸" · AI 画图提示词

用于生成造型参考、四视图和精灵图的提示词集。运行时形象由 `fish_art.py`
用 Pillow 程序化绘制；AI 图仅作为造型、比例、配色与光照的参考，不参与打包。

> **想换成人类形态？** 本文档描述的是鱼形兜底形象。动漫小女孩"小鲸娘"的
> 角色设定、四视图布局、提示词、动画帧制作与 `assets/girl/` 文件映射见
> [`girl_character.md`](girl_character.md)。

当前程序化渲染效果预览：`docs/fish_preview.png`（棋盘格背景用于检查透明边缘，
可用 `python tools/preview_fish.py --out preview --bg checker` 重新生成）。

## 1. 角色设定

- 名字：阿鲸
- 物种：幼年蓝鲸（大肥鱼化）
- 关键词：圆润、微胖、软萌、温和、有点懒
- 禁止：拟人化手臂、服装、配饰、獠牙、写实皮肤

## 2. 造型规范

| 部件 | 规格 |
|---|---|
| 身体 | 圆润泪滴形，头大尾细，长高比约 1.4:1，幼态头身比 |
| 肚皮 | 大面积浅冰蓝，从下颌延伸到尾柄 |
| 尾鳍 | 双叶水平尾鳍（fluke），中凹，圆角，不尖锐 |
| 背鳍 | 小圆角三角，位于背部中段 |
| 胸鳍 | 叶片形，斜向后下方，左右各一 |
| 喷水孔 | 头顶偏前的小椭圆 |
| 眼睛 | 大眼、蓝色虹膜、深色瞳孔、**双层白色高光** |
| 其他 | 粉色腮红、小小的微笑弧线 |

光照：左上 10 点钟主光，顶部轮廓光，右下柔和暗部，哑光 vinyl 玩具 / cel-shaded 3D。

## 3. 调色板

| 用途 | Hex |
|---|---|
| 外描边 / 瞳孔 / 嘴线 | `#0B1B2E` |
| 背部深蓝 | `#1E5FA8` |
| 主体蓝 | `#2F86D8` |
| 受光蓝 | `#5CB8EF` |
| 腹部浅蓝 | `#D7F1FF` |
| 腹部阴影 | `#AFDCF5` |
| 鳍深色 | `#1F6CBA` |
| 鳍中间色 | `#3F9DE0` |
| 胸鳍 | `#74C6F2` |
| 顶部轮廓光 | `#A8E4FF` |
| 眼白 | `#FFFFFF` |
| 虹膜 | `#1D6FD0` |
| 腮红 | `#FF9DB3` |

## 4. 正向提示词（英文，单段）

```text
cute chubby baby whale mascot named A-Jing, chibi proportions, rounded teardrop body
with a large soft belly, two-lobed horizontal tail fluke with rounded tips, small
rounded dorsal fin, leaf-shaped pectoral fins, tiny blowhole, huge glossy navy-blue
eyes with double white catchlights, rosy pink blush cheeks, tiny gentle smile,
smooth cel-shaded 3D vinyl toy style, soft matte plastic material, top-left studio
lighting, thick dark navy outline #0B1B2E, vertical body gradient from deep ocean
blue #1E5FA8 through #2F86D8 to sky blue #5CB8EF, pale ice-blue belly #D7F1FF,
clean readable silhouette, centered full body, character design sheet,
transparent background, no drop shadow, high resolution, soft and friendly
```

## 5. 负向提示词

```text
realistic, photorealistic, scary, sharp teeth, open mouth, extra fins, extra eyes,
asymmetry, deformed anatomy, human arms, human hands, clothing, hats, accessories,
text, watermark, logo, background scenery, drop shadow, ground shadow, motion blur,
blurry, low contrast, muddy colors, thin outline, neon colors, metallic reflection
```

## 6. 平台参数

- **Midjourney**：`--ar 1:1 --v 6.1 --style raw --q 2`，建议同时给参考图并固定 seed
- **DALL·E 3**：直接使用上面的自然语言描述，追加 "transparent background, single character"
- **SD / ComfyUI**：1024×1024，CFG 5–7，28–35 steps，DPM++ 2M Karras；
  透明背景用 rembg 等工具后处理
- **一致性别**：固定 seed + 固定色板 + 先出四视图，再基于四视图生成动作帧

## 7. 四视图规格

```text
character turnaround sheet, same character, four views: front view, left side view,
back view, three-quarter front view, same scale, same lighting direction,
same color palette, standing on an invisible ground line, evenly spaced,
transparent background, no text, no shadow, 2048x2048
```

## 8. 精灵图规格

```text
4x4 sprite sheet, 16 frames, 512x512 per cell, 2048x2048 total, same character,
same pivot at bottom center, rows: idle 4 frames, blink 3 frames, tail wag 4 frames,
jump and squash 5 frames, transparent background, no grid lines, no shadow, no text
```

## 9. 验收清单

- [ ] 眼睛有双层高光，朝向与身体受光方向一致
- [ ] 尾鳍是双叶水平鲸尾，不是竖立的鱼尾
- [ ] 腹部为浅冰蓝，占身体约 60% 以上
- [ ] 有粉色腮红与小小微笑，没有獠牙
- [ ] 外轮廓为深藏青粗描边，整体可读性强
- [ ] 没有外部投影、没有背景景物、没有文字水印
- [ ] 四视图比例、光位、色板一致

## 10. 与程序化渲染的对应

| AI 图元素 | `fish_art.py` 实现 |
|---|---|
| 身体 / 肚皮渐变 | `_body_path` / `_belly_path` + `_gradient_v` |
| 双叶尾鳍 | `_tail_path`（±8° 三相位） |
| 眼睛双层高光 | `_draw_eye` |
| 腮红 | `_draw_face` 中的 `_soft_blob` |
| 深色描边 | `flatten_on_magic` 的外扩描边 + 路径线 |
| 透明背景 | 输出 RGB，背景精确填 `#010203`（tkinter 色键） |

## 11. 人形态皮肤

女孩皮肤不经过 AI 图直接上桌：先按 [`girl_character.md`](girl_character.md)
生成四视图和正面全身帧，抠图后放入 `assets/girl/`，由 `pet_skin.py` 加载、
`flatten_on_magic` 统一去透明边。素材缺失时自动回退本文档描述的鱼形。
