# -*- coding: utf-8 -*-
"""离线预览大肥鱼帧：不启动 Tk，直接输出 PNG 供目检。

用法：
    python tools/preview_fish.py --out preview
    python tools/preview_fish.py --out preview --bg checker
    python tools/preview_fish.py --out preview --bg white

输出：
    preview/frame_<key>.png      13 张单帧（MAGIC 背景）
    preview/sheet_<bg>.png       4 列联系表
    preview/edge_zoom.png        头部 6 倍最近邻放大（棋盘格底）
    preview/mini_whale.png       20px 主窗图标放大对照
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from PIL import Image, ImageChops, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pet.fish_art as fish_art  # noqa: E402


def _magic_rgb():
    return fish_art._rgb(fish_art.MAGIC)


def _checker(size, cell=12):
    w, h = size
    img = Image.new("RGB", size, (222, 226, 230))
    d = ImageDraw.Draw(img)
    for y in range(0, h, cell):
        for x in range(0, w, cell):
            if (x // cell + y // cell) % 2:
                d.rectangle((x, y, x + cell - 1, y + cell - 1), fill=(188, 194, 200))
    return img


def _on_bg(frame, bg_img):
    """把 MAGIC 背景视作透明，贴到展示背景上。"""
    diff = ImageChops.difference(frame, Image.new("RGB", frame.size, _magic_rgb()))
    mask = diff.convert("L").point(lambda v: 255 if v else 0)
    out = bg_img.copy()
    out.paste(frame, (0, 0), mask)
    return out


def _sheet(frames, bg_mode):
    cols = 4
    fw, fh = next(iter(frames.values())).size
    pad, label_h = 8, 18
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (fw + pad) + pad,
                              rows * (fh + pad + label_h) + pad),
                      _magic_rgb() if bg_mode == "magic" else (235, 238, 241))
    d = ImageDraw.Draw(sheet)
    for i, (key, frame) in enumerate(frames.items()):
        cx = pad + (i % cols) * (fw + pad)
        cy = pad + (i // cols) * (fh + pad + label_h)
        if bg_mode == "checker":
            cell = _on_bg(frame, _checker((fw, fh)))
        elif bg_mode == "white":
            cell = _on_bg(frame, Image.new("RGB", (fw, fh), (250, 250, 250)))
        else:
            cell = frame.copy()
        sheet.paste(cell, (cx, cy + label_h))
        d.text((cx + 2, cy + 3), key, fill=(40, 46, 56) if bg_mode != "magic" else (190, 200, 210))
    return sheet


def _edge_zoom(frames):
    frame = frames["idle_t1_b0"]
    crop = frame.crop((30, 58, 170, 178)).resize((140 * 6, 120 * 6), Image.Resampling.NEAREST)
    bg = _checker(crop.size, cell=18)
    return _on_bg(crop, bg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "preview"))
    ap.add_argument("--bg", default="checker", choices=("magic", "checker", "white"))
    ap.add_argument("--ss", type=int, default=fish_art.SS)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    t0 = time.perf_counter()
    frames = fish_art.render_fish_frames(ss=args.ss)
    cost = time.perf_counter() - t0

    magic = _magic_rgb()
    for key, frame in frames.items():
        assert frame.mode == "RGB", f"{key} 不是 RGB"
        assert frame.getpixel((0, 0)) == magic, f"{key} 左上角不是 MAGIC"
        assert frame.getpixel((frame.width - 1, frame.height - 1)) == magic
        magic_ratio = sum(1 for p in frame.getdata() if p == magic) / (frame.width * frame.height)
        assert magic_ratio > 0.30, f"{key} MAGIC 背景占比仅 {magic_ratio:.0%}，可能漏透明"
        frame.save(os.path.join(args.out, f"frame_{key}.png"))

    sheet = _sheet(frames, args.bg)
    sheet.save(os.path.join(args.out, f"sheet_{args.bg}.png"))
    _edge_zoom(frames).save(os.path.join(args.out, "edge_zoom.png"))

    mini = fish_art.render_mini_whale(20, color="#4fc3f7", bg="#191e26")
    mini.resize((160, 160), Image.Resampling.NEAREST).save(
        os.path.join(args.out, "mini_whale.png"))

    print(f"渲染 {len(frames)} 帧耗时 {cost * 1000:.0f} ms")
    print(f"输出目录：{args.out}")
    for key, frame in frames.items():
        print(f"  {key:16s} {frame.size[0]}x{frame.size[1]} {frame.mode}")


if __name__ == "__main__":
    main()
