# -*- coding: utf-8 -*-
"""fish_art.py —— 立体大肥鱼（鲸鱼）帧渲染器

纯 Pillow 实现，不依赖 Tk，可被离线预览脚本直接导入。

渲染流程：
    4 倍超采样绘制 RGBA -> 仿射形变（呼吸/按压/跳跃）
    -> LANCZOS 降采样 -> 二值化 alpha + 深色描边外扩
    -> 背景精确填充 MAGIC 的 RGB 图

为什么最终必须转成 RGB：
    桌宠窗口使用 tkinter 的 -transparentcolor 色键（MAGIC=#010203）。
    只有"像素值严格等于 MAGIC"的区域才会透明；任何半透明像素与窗口背景
    合成后都会得到非 MAGIC 的暗色，在桌面上表现为矩形暗块或彩边。
"""

from __future__ import annotations

from PIL import Image, ImageChops, ImageDraw, ImageFilter

DESIGN_W, DESIGN_H = 240, 200
SS = 4
MAGIC = "#010203"
OUTLINE = "#0B1B2E"

PALETTE = {
    "outline": OUTLINE,
    "back_dark": "#1E5FA8",
    "body": "#2F86D8",
    "body_light": "#5CB8EF",
    "belly": "#D7F1FF",
    "belly_shadow": "#AFDCF5",
    "fin_dark": "#1F6CBA",
    "fin_mid": "#3F9DE0",
    "fin_light": "#6CC4F0",
    "pectoral": "#74C6F2",
    "rim": "#A8E4FF",
    "eye_white": "#FFFFFF",
    "iris": "#1D6FD0",
    "pupil": "#0B1B2E",
    "blush": "#FF9DB3",
    "bubble": "#9FE6FF",
}

FRAME_KEYS = (
    "idle_t0_b0", "idle_t0_b1", "idle_t1_b0", "idle_t1_b1",
    "idle_t2_b0", "idle_t2_b1",
    "blink_half", "blink_closed",
    "press_squash1", "press_squash2", "press_rebound",
    "jump_stretch", "jump_land",
)

# 尾相顺序对应 angles -8 / 0 / +8 度
_TAIL_ANGLES = (-8.0, 0.0, 8.0)


# ---------------------------------------------------------------- 基础工具

def _rgb(hex_color):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _sample_stops(stops, t):
    """stops = [(pos, '#rrggbb'), ...]，按 pos 升序。"""
    if t <= stops[0][0]:
        return _rgb(stops[0][1])
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        if t <= p1:
            k = (t - p0) / max(p1 - p0, 1e-6)
            return _lerp(_rgb(c0), _rgb(c1), k)
    return _rgb(stops[-1][1])


def _gradient_v(size, stops):
    """竖向渐变（RGB），先画 1xH 再拉伸。"""
    w, h = size
    column = Image.new("RGB", (1, h))
    px = column.load()
    for y in range(h):
        px[0, y] = _sample_stops(stops, y / max(h - 1, 1))
    return column.resize((w, h), Image.Resampling.BILINEAR)


def _bezier(p0, p1, p2, p3, n=24):
    """三次贝塞尔采样（不含终点，避免闭合路径重复点）。"""
    pts = []
    for i in range(n):
        t = i / n
        u = 1 - t
        x = (u ** 3) * p0[0] + 3 * (u ** 2) * t * p1[0] + 3 * u * (t ** 2) * p2[0] + (t ** 3) * p3[0]
        y = (u ** 3) * p0[1] + 3 * (u ** 2) * t * p1[1] + 3 * u * (t ** 2) * p2[1] + (t ** 3) * p3[1]
        pts.append((x, y))
    return pts


def _rotate(pts, pivot, deg):
    import math
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    cx, cy = pivot
    out = []
    for x, y in pts:
        dx, dy = x - cx, y - cy
        out.append((cx + dx * c - dy * s, cy + dx * s + dy * c))
    return out


def _scaled(pts, ss):
    return [(x * ss, y * ss) for x, y in pts]


def _poly_mask(size, pts):
    mask = Image.new("L", size, 0)
    if len(pts) >= 3:
        ImageDraw.Draw(mask).polygon(pts, fill=255)
    return mask


def _soft_blob(layer, bbox, color, peak_alpha, steps=16):
    """由外向内叠加椭圆，得到边缘柔和的色团。"""
    d = ImageDraw.Draw(layer)
    x1, y1, x2, y2 = bbox
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    for i in range(steps):
        t = i / max(steps - 1, 1)
        shrink = 1.0 - 0.82 * t
        alpha = int(peak_alpha * (t ** 1.5))
        if alpha <= 0:
            continue
        d.ellipse(
            (cx - (cx - x1) * shrink, cy - (cy - y1) * shrink,
             cx + (x2 - cx) * shrink, cy + (y2 - cy) * shrink),
            fill=color + (alpha,),
        )


# ---------------------------------------------------------------- 造型路径

def _body_path():
    """鲸鱼身体闭合路径：左为圆润头部，右侧收向尾柄。"""
    pts = []
    pts += _bezier((30, 116), (32, 90), (56, 66), (96, 62), n=26)      # 额头
    pts += _bezier((96, 62), (138, 60), (174, 72), (184, 100), n=22)   # 背部
    pts += _bezier((184, 100), (190, 112), (190, 128), (184, 140), n=10)  # 尾柄
    pts += _bezier((184, 140), (172, 160), (142, 176), (100, 176), n=22)  # 后腹
    pts += _bezier((100, 176), (64, 176), (34, 156), (30, 116), n=22)     # 下巴
    return pts


def _belly_path():
    return (
        _bezier((44, 128), (60, 112), (118, 110), (152, 124), n=20)
        + _bezier((152, 124), (176, 134), (182, 152), (168, 164), n=14)
        + _bezier((168, 164), (148, 174), (96, 178), (68, 168), n=18)
        + _bezier((68, 168), (50, 158), (40, 146), (44, 128), n=14)
    )


def _tail_path(angle):
    """双叶水平鲸尾；围绕尾柄 (183,120) 旋转。"""
    pts = []
    pts += _bezier((182, 112), (198, 104), (218, 90), (228, 96), n=16)
    pts += _bezier((228, 96), (233, 102), (220, 112), (206, 118), n=12)
    pts += _bezier((206, 118), (220, 126), (233, 138), (228, 144), n=12)
    pts += _bezier((228, 144), (218, 150), (198, 134), (182, 128), n=16)
    pts += [(180, 120)]
    return _rotate(pts, (183, 120), angle)


def _dorsal_path():
    return (
        _bezier((100, 74), (104, 54), (110, 40), (122, 40), n=14)
        + _bezier((122, 40), (134, 42), (140, 58), (143, 74), n=14)
    )


# ---------------------------------------------------------------- 绘制部件

def _draw_tail(canvas, ss, angle):
    d = ImageDraw.Draw(canvas)
    pts = _scaled(_tail_path(angle), ss)
    d.polygon(pts, fill=_rgb(PALETTE["fin_mid"]))
    # 内侧亮面
    cx, cy = 200 * ss, 120 * ss
    inner = [(cx + (x - cx) * 0.45, cy + (y - cy) * 0.45) for x, y in pts]
    d.polygon(inner, fill=_rgb(PALETTE["fin_light"]))
    d.line(pts + [pts[0]], fill=_rgb(OUTLINE), width=max(2, round(1.8 * ss)), joint="curve")


def _draw_dorsal(canvas, ss):
    d = ImageDraw.Draw(canvas)
    pts = _scaled(_dorsal_path(), ss)
    d.polygon(pts, fill=_rgb(PALETTE["fin_dark"]))
    cx, cy = 122 * ss, 66 * ss
    inner = [(cx + (x - cx) * 0.45, cy + (y - cy) * 0.5) for x, y in pts]
    d.polygon(inner, fill=_rgb(PALETTE["fin_mid"]))
    d.line(pts + [pts[0]], fill=_rgb(OUTLINE), width=max(2, round(1.7 * ss)), joint="curve")


def _draw_pectoral(canvas, ss):
    """侧胸鳍：叶片形，斜向后下方，避免读成第二只眼睛。"""
    d = ImageDraw.Draw(canvas)
    pts = (
        _bezier((122, 132), (140, 132), (162, 142), (168, 154), n=14)
        + _bezier((168, 154), (160, 160), (142, 158), (130, 148), n=12)
        + _bezier((130, 148), (122, 142), (119, 136), (122, 132), n=10)
    )
    d.polygon(_scaled(pts, ss), fill=_rgb(PALETTE["fin_mid"]))
    inner = [(x * 0.72 + 146 * 0.28, y * 0.72 + 146 * 0.28) for x, y in pts]
    d.polygon(_scaled(inner, ss), fill=_rgb(PALETTE["pectoral"]))
    d.line(_scaled(pts + [pts[0]], ss), fill=_rgb(OUTLINE),
           width=max(2, round(1.4 * ss)), joint="curve")


def _draw_eye(canvas, ss, open_ratio):
    w, h = canvas.size
    ex, ey, r = 80.0, 106.0, 16.0

    if open_ratio <= 0.12:
        # 闭眼：弯弯的开心弧线
        curve = _bezier((ex - r + 1, ey - 2), (ex - 7, ey + 7),
                        (ex + 7, ey + 7), (ex + r - 1, ey - 2), n=20)
        ImageDraw.Draw(canvas).line(
            _scaled(curve, ss), fill=_rgb(OUTLINE),
            width=max(2, round(2.2 * ss)), joint="curve")
        return

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    white, iris, pupil = _rgb(PALETTE["eye_white"]), _rgb(PALETTE["iris"]), _rgb(PALETTE["pupil"])

    d.ellipse(((ex - r) * ss, (ey - r) * ss, (ex + r) * ss, (ey + r) * ss),
              fill=white, outline=_rgb(OUTLINE), width=round(2.0 * ss))
    # 虹膜偏左下（朝向鱼头方向）
    d.ellipse(((ex - 11) * ss, (ey - 10) * ss, (ex + 9) * ss, (ey + 10) * ss), fill=iris)
    d.ellipse(((ex - 7) * ss, (ey - 5) * ss, (ex + 6) * ss, (ey + 9) * ss), fill=pupil)
    # 双层高光
    d.ellipse(((ex - 8) * ss, (ey - 8) * ss, (ex - 2) * ss, (ey - 2) * ss), fill=white)
    d.ellipse(((ex + 2) * ss, (ey + 3) * ss, (ex + 5) * ss, (ey + 6) * ss), fill=white)

    # 只保留"睁开高度"以下的部分，上方自然露出身体
    cut_y = (ey - r + (1.0 - open_ratio) * 2 * r) * ss
    clip = Image.new("L", (w, h), 0)
    ImageDraw.Draw(clip).rectangle((0, cut_y, w, h), fill=255)
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), clip))
    canvas.alpha_composite(layer)

    if open_ratio < 0.9:
        # 上眼皮弧线，盖住裁剪的直边
        lid = _bezier((ex - r + 2, cut_y / ss), (ex - 5, cut_y / ss + 4),
                      (ex + 6, cut_y / ss + 4), (ex + r - 2, cut_y / ss), n=16)
        ImageDraw.Draw(canvas).line(
            _scaled(lid, ss), fill=_rgb(OUTLINE),
            width=max(2, round(1.8 * ss)), joint="curve")


def _draw_face(canvas, ss):
    # 腮红
    blush = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    _soft_blob(blush, (96 * ss, 116 * ss, 124 * ss, 136 * ss),
               _rgb(PALETTE["blush"]), 105, steps=12)
    canvas.alpha_composite(blush)

    d = ImageDraw.Draw(canvas)
    # 小嘴（下弧 = 微笑）
    d.arc((50 * ss, 128 * ss, 72 * ss, 148 * ss), 15, 165,
          fill=_rgb(OUTLINE), width=max(2, round(1.8 * ss)))
    # 喷水孔
    d.ellipse((106 * ss, 65 * ss, 115 * ss, 70 * ss), fill=_rgb(PALETTE["back_dark"]))
    d.line(((108 * ss, 65.5 * ss), (113 * ss, 65.5 * ss)),
           fill=_rgb(PALETTE["rim"]), width=max(1, round(0.9 * ss)))


def _draw_static_bubbles(canvas, ss):
    d = ImageDraw.Draw(canvas)
    color = _rgb(PALETTE["bubble"])
    for (x1, y1, x2, y2) in ((196, 40, 204, 48), (207, 25, 213, 31)):
        d.ellipse((x1 * ss, y1 * ss, x2 * ss, y2 * ss), outline=color,
                  width=max(1, round(1.4 * ss)))


# ---------------------------------------------------------------- 单帧渲染

def _render_fish(canvas_size, ss, tail_angle=0.0, eye_open=1.0):
    """返回 4 倍画布上的 RGBA 帧（未降采样）。"""
    w, h = canvas_size
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    # ---- 尾巴 / 背鳍（身体会盖住它们的根部）
    _draw_tail(canvas, ss, tail_angle)
    _draw_dorsal(canvas, ss)

    # ---- 身体渐变
    body_pts = _scaled(_body_path(), ss)
    body_mask = _poly_mask((w, h), body_pts)
    body_fill = _gradient_v((w, h), [
        (0.0, PALETTE["back_dark"]),
        (0.42, PALETTE["body"]),
        (0.78, PALETTE["body_light"]),
        (1.0, PALETTE["body_light"]),
    ])
    canvas.paste(body_fill, (0, 0), body_mask)

    # ---- 肚皮
    belly_pts = _scaled(_belly_path(), ss)
    belly_mask = ImageChops.multiply(_poly_mask((w, h), belly_pts), body_mask)
    belly_fill = _gradient_v((w, h), [
        (0.0, "#E6F7FF"),
        (0.45, PALETTE["belly"]),
        (0.82, PALETTE["belly"]),
        (1.0, PALETTE["belly_shadow"]),
    ])
    canvas.paste(belly_fill, (0, 0), belly_mask)

    # ---- 内部光影（限制在身体内，最终仍是不透明像素）
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _soft_blob(shade, (40 * ss, 68 * ss, 150 * ss, 160 * ss),
               _rgb(PALETTE["rim"]), 46, steps=14)          # 左上柔光
    _soft_blob(shade, (110 * ss, 126 * ss, 196 * ss, 184 * ss),
               _rgb(PALETTE["back_dark"]), 55, steps=14)    # 右下暗部
    shade.putalpha(ImageChops.multiply(shade.getchannel("A"), body_mask))
    canvas.alpha_composite(shade)

    # ---- 顶部轮廓光
    rim = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(rim).arc((32 * ss, 64 * ss, 190 * ss, 176 * ss), 190, 258,
                            fill=_rgb(PALETTE["rim"]) + (150,),
                            width=max(2, round(2.2 * ss)))
    rim.putalpha(ImageChops.multiply(rim.getchannel("A"), body_mask))
    canvas.alpha_composite(rim)

    # ---- 身体描边
    ImageDraw.Draw(canvas).line(
        body_pts + [body_pts[0]], fill=_rgb(OUTLINE),
        width=max(2, round(2.1 * ss)), joint="curve")

    # ---- 胸鳍 / 眼睛 / 脸部 / 装饰气泡
    _draw_pectoral(canvas, ss)
    _draw_eye(canvas, ss, eye_open)
    _draw_face(canvas, ss)
    _draw_static_bubbles(canvas, ss)
    return canvas


# ---------------------------------------------------------------- 形变 / 输出

def _affine_scale(img, sx, sy, pivot, ss):
    """以 pivot 为锚点做整体缩放；输出尺寸不变。"""
    w, h = img.size
    px, py = pivot[0] * ss, pivot[1] * ss
    a, e = 1.0 / sx, 1.0 / sy
    c = px * (1.0 - a)
    f = py * (1.0 - e)
    return img.transform((w, h), Image.Transform.AFFINE, (a, 0, c, 0, e, f),
                         resample=Image.Resampling.BICUBIC)


def _has_magic_collision():
    magic = _rgb(MAGIC)
    for value in PALETTE.values():
        if _rgb(value) == magic:
            return True
    return False


def flatten_on_magic(rgba, magic=MAGIC, outline=OUTLINE,
                     threshold=140, grow=1):
    """降采样后的 RGBA -> 不透明 RGB：二值 alpha + 深色描边外扩。

    输出背景像素严格等于 magic，可安全交给 tkinter 的透明色键。
    """
    if rgba.mode != "RGBA":
        rgba = rgba.convert("RGBA")
    alpha = rgba.getchannel("A")
    hard = alpha.point(lambda v: 255 if v >= threshold else 0)
    grown = hard.filter(ImageFilter.MaxFilter(3)) if grow else hard

    out = Image.new("RGB", rgba.size, _rgb(magic))
    out.paste(Image.new("RGB", rgba.size, _rgb(outline)), (0, 0), grown)
    # 轮廓内部按原始 alpha 与描边色混合，保留平滑内边缘
    inner_alpha = Image.composite(alpha, Image.new("L", rgba.size, 0), grown)
    out.paste(rgba.convert("RGB"), (0, 0), inner_alpha)
    return out


def _downsample(rgba, size):
    return rgba.resize(size, Image.Resampling.LANCZOS)


def render_fish_frames(size=(DESIGN_W, DESIGN_H), ss=SS):
    """生成 13 张动画帧，返回 {key: RGB Image}，背景严格等于 MAGIC。"""
    if _has_magic_collision():
        raise ValueError("PALETTE 中出现了与透明色键相同的颜色")

    work = (size[0] * ss, size[1] * ss)
    pivot = (size[0] / 2.0, size[1] * 0.88)

    # 只完整绘制 5 张母版，其余帧用仿射形变得到
    bases_hi = {angle: _render_fish(work, ss, angle, 1.0) for angle in _TAIL_ANGLES}
    blink_half_hi = _render_fish(work, ss, 0.0, 0.45)
    blink_closed_hi = _render_fish(work, ss, 0.0, 0.0)

    # 先降采样，再在 1x 分辨率上做形变（比在 4x 空间变换快一个数量级）
    bases = {a: _downsample(img, size) for a, img in bases_hi.items()}
    blink_half = _downsample(blink_half_hi, size)
    blink_closed = _downsample(blink_closed_hi, size)

    raw = {}
    for ti, angle in enumerate(_TAIL_ANGLES):
        base = bases[angle]
        raw[f"idle_t{ti}_b0"] = base
        raw[f"idle_t{ti}_b1"] = _affine_scale(base, 1.0, 1.012, pivot, 1)

    raw["blink_half"] = blink_half
    raw["blink_closed"] = blink_closed
    raw["press_squash1"] = _affine_scale(bases[0.0], 1.030, 0.940, pivot, 1)
    raw["press_squash2"] = _affine_scale(bases[0.0], 1.045, 0.900, pivot, 1)
    raw["press_rebound"] = _affine_scale(bases[0.0], 0.985, 1.030, pivot, 1)
    raw["jump_stretch"] = _affine_scale(bases[0.0], 0.975, 1.050, pivot, 1)
    raw["jump_land"] = _affine_scale(bases[0.0], 1.025, 0.950, pivot, 1)

    frames = {}
    for key in FRAME_KEYS:
        frames[key] = flatten_on_magic(raw[key])
    return frames


def render_mini_whale(size=20, color="#4fc3f7", bg="#191e26", ss=6):
    """主窗状态栏用的小鲸鱼图标（已合成在不透明卡片底色上）。"""
    s = size * ss
    layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    body = _rgb(color)
    d.ellipse((0.06 * s, 0.30 * s, 0.70 * s, 0.82 * s), fill=body + (255,))
    d.polygon([(0.64 * s, 0.40 * s), (0.94 * s, 0.22 * s),
               (0.94 * s, 0.78 * s), (0.64 * s, 0.64 * s)], fill=body + (255,))
    d.ellipse((0.22 * s, 0.44 * s, 0.33 * s, 0.55 * s), fill=_rgb(bg) + (255,))
    mini = layer.resize((size, size), Image.Resampling.LANCZOS)
    out = Image.new("RGB", (size, size), _rgb(bg))
    out.paste(mini.convert("RGB"), (0, 0), mini)
    return out


__all__ = [
    "DESIGN_W", "DESIGN_H", "SS", "MAGIC", "OUTLINE", "PALETTE",
    "FRAME_KEYS", "render_fish_frames", "render_mini_whale", "flatten_on_magic",
]
