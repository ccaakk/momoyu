# -*- coding: utf-8 -*-
"""图片皮肤离线预览与假皮肤生成。

用法：
    python tools/preview_skin.py --skin assets/girl --out preview_girl --bg checker --gif
    python tools/preview_skin.py --make-fish-skin .tmp_skin

输出：
    preview_girl/frame_<key>.png
    preview_girl/sheet_<bg>.png
    preview_girl/edge_zoom.png
    preview_girl/mini_icon.png
    preview_girl/preview.gif
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from PIL import Image, ImageChops, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pet.fish_art as fish_art  # noqa: E402
import pet.pet_skin as pet_skin  # noqa: E402


def _magic():
    return pet_skin._rgb(fish_art.MAGIC)


def _checker(size, cell=12):
    w, h = size
    img = Image.new("RGB", size, (222, 226, 230))
    d = ImageDraw.Draw(img)
    for y in range(0, h, cell):
        for x in range(0, w, cell):
            if (x // cell + y // cell) % 2:
                d.rectangle((x, y, x + cell - 1, y + cell - 1), fill=(188, 194, 200))
    return img


def _mask_non_magic(frame):
    diff = ImageChops.difference(frame, Image.new("RGB", frame.size, _magic()))
    return diff.convert("L").point(lambda v: 255 if v else 0)


def _on_bg(frame, bg_img):
    out = bg_img.copy()
    out.paste(frame, (0, 0), _mask_non_magic(frame))
    return out


def _sheet(frames, bg_mode):
    cols = 4
    fw, fh = next(iter(frames.values())).size
    pad, label_h = 8, 18
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (fw + pad) + pad,
                              rows * (fh + pad + label_h) + pad),
                      _magic() if bg_mode == "magic" else (235, 238, 241))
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
        d.text((cx + 2, cy + 3), key,
               fill=(40, 46, 56) if bg_mode != "magic" else (190, 200, 210))
    return sheet


def _baseline_var(frames, keys=None):
    bottoms = []
    if keys is None:
        keys = ("idle_t0_b0", "idle_t1_b0", "idle_t2_b0",
                "idle_t0_b1", "idle_t1_b1", "idle_t2_b1")
    for key in keys:
        frame = frames.get(key)
        if frame is None:
            continue
        mask = _mask_non_magic(frame)
        bbox = mask.getbbox()
        if bbox:
            bottoms.append(bbox[3])
    if not bottoms:
        return 0
    return max(bottoms) - min(bottoms)


_DEFAULT_GIF = [
    ("idle_t0_b0", 260), ("idle_t1_b0", 260), ("idle_t2_b0", 260),
    ("idle_t2_b0", 260), ("idle_t0_b1", 260), ("idle_t1_b1", 260),
    ("idle_t2_b1", 260), ("idle_t2_b1", 260),
    ("blink_half", 80), ("blink_closed", 120), ("blink_half", 80),
    ("idle_t0_b0", 300),
    ("press_squash1", 60), ("press_squash2", 80), ("press_rebound", 100),
    ("idle_t0_b0", 120),
    ("jump_stretch", 90), ("jump_stretch", 90), ("jump_land", 90),
    ("idle_t0_b0", 300),
]
_ACTION_GIF_ORDER = ("waving", "jumping", "run_right", "run_left",
                     "waiting", "review", "running", "failed")


def _gif(frames, out_path, sequence=None):
    if sequence is None:
        sequence = _DEFAULT_GIF
    images, durations = [], []
    for key, duration in sequence:
        frame = frames.get(key)
        if frame is None:
            continue
        images.append(_on_bg(frame, _checker(frame.size)))
        durations.append(duration)
    if not images:
        return
    images[0].save(out_path, save_all=True, append_images=images[1:],
                   duration=durations, loop=0, disposal=2)


def make_fish_skin(out_dir):
    """把现有鱼帧导出成假皮肤，用于验证皮肤管线。"""
    os.makedirs(out_dir, exist_ok=True)
    frames = fish_art.render_fish_frames((240, 200))
    magic = _magic()
    mapping = {
        "idle_0": "idle_t0_b0", "idle_1": "idle_t0_b1",
        "blink_half": "blink_half", "blink_closed": "blink_closed",
        "press_1": "press_squash1", "press_2": "press_squash2",
        "press_rebound": "press_rebound",
        "jump_stretch": "jump_stretch", "jump_land": "jump_land",
        "idle_sway_l": "idle_t1_b0", "idle_sway_r": "idle_t2_b0",
    }
    for name, key in mapping.items():
        rgb = frames[key]
        rgba = Image.new("RGBA", rgb.size, (0, 0, 0, 0))
        px = rgba.load()
        src = rgb.load()
        for y in range(rgb.height):
            for x in range(rgb.width):
                color = src[x, y]
                if color != magic:
                    px[x, y] = color + (255,)
        rgba.save(os.path.join(out_dir, f"{name}.png"))
    manifest = {
        "schema": 1,
        "id": "fake_fish",
        "display_name": "假鱼皮肤",
        "window": {"w": 240, "h": 200},
        "canvas": {"w": 240, "h": 200, "baseline_y": 176, "center_x": 120},
        "anchor": {"bottom_y": 176},
        "head_box": [30, 58, 180, 150],
        "mouth_point": [56, 128],
        "motion": {
            "breath_sy": 1.012, "bob_px": 2,
            "press": {"squash1": [1.03, 0.94], "squash2": [1.045, 0.90],
                      "rebound": [0.985, 1.03]},
            "jump": {"stretch": [0.975, 1.05], "lift_px": 17, "land": [1.025, 0.95]},
        },
        "outline": {"color": "#0B1B2E", "threshold": 140, "grow": 1},
        "fx": {"kind": "bubbles", "count": [3, 5], "colors": ["#9ADCF9"]},
        "frames": {
            "idle_0": "idle_0.png", "idle_1": "idle_1.png",
            "blink_half": "blink_half.png", "blink_closed": "blink_closed.png",
            "press_squash1": "press_1.png", "press_squash2": "press_2.png",
            "press_rebound": "press_rebound.png",
            "jump_stretch": "jump_stretch.png", "jump_land": "jump_land.png",
            "idle_sway_l": "idle_sway_l.png", "idle_sway_r": "idle_sway_r.png",
        },
    }
    with open(os.path.join(out_dir, "pet.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(f"假鱼皮肤已生成：{out_dir}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skin", default=os.path.join(ROOT, "assets", "girl"))
    ap.add_argument("--out", default=os.path.join(ROOT, "preview_girl"))
    ap.add_argument("--bg", default="checker", choices=("magic", "checker", "white"))
    ap.add_argument("--gif", action="store_true")
    ap.add_argument("--make-fish-skin", metavar="DIR",
                    help="把现有鱼帧导出为假皮肤后退出")
    args = ap.parse_args()

    if args.make_fish_skin:
        make_fish_skin(args.make_fish_skin)
        return

    try:
        skin = pet_skin.load_skin(args.skin)
    except Exception as exc:
        print(f"加载皮肤失败：{exc}")
        print("可先运行：python tools/preview_skin.py --make-fish-skin .tmp_skin")
        raise SystemExit(1)

    if skin.warning:
        print("警告：", skin.warning)

    os.makedirs(args.out, exist_ok=True)
    idle_key_set = set(skin.idle_keys)
    for key, frame in skin.frames.items():
        assert frame.mode == "RGB", f"{key} 不是 RGB"
        assert frame.getpixel((0, 0)) == _magic(), f"{key} 左上角不是 MAGIC"
        diff = ImageChops.difference(frame, Image.new("RGB", frame.size, _magic()))
        magic_ratio = diff.convert("L").histogram()[0] / (frame.width * frame.height)
        # 动作帧内容可能很小（跳跃等），只对内置/待机帧强制占比检查
        if key in fish_art.FRAME_KEYS or key in idle_key_set:
            assert 0.10 < magic_ratio < 0.85, f"{key} MAGIC 占比异常 {magic_ratio:.0%}"
        frame.save(os.path.join(args.out, f"frame_{key}.png"))

    var = _baseline_var(skin.frames, skin.idle_keys or None)
    print(f"待机帧底边方差：{var}px")
    if var > 3:
        print("警告：待机帧脚底基线不一致，检查画布/裁剪方式")

    _sheet(skin.frames, args.bg).save(os.path.join(args.out, f"sheet_{args.bg}.png"))
    if skin.idle_keys:
        preview_key = skin.idle_keys[0]
    elif "idle_t0_b0" in skin.frames:
        preview_key = "idle_t0_b0"
    else:
        preview_key = next(iter(skin.frames))
    head = skin.head_box
    zoom = skin.frames[preview_key].crop(head).resize(
        ((head[2] - head[0]) * 6, (head[3] - head[1]) * 6), Image.Resampling.NEAREST)
    _on_bg(zoom, _checker(zoom.size, 18)).save(os.path.join(args.out, "edge_zoom.png"))

    mini = pet_skin.render_mini_icon(skin, 20)
    if mini is None:
        mini = fish_art.render_mini_whale(20, color="#4fc3f7", bg="#191e26")
    mini.resize((160, 160), Image.Resampling.NEAREST).save(
        os.path.join(args.out, "mini_icon.png"))

    if args.gif:
        if skin.idle_keys:
            sequence = [(key, skin.idle_step_ms) for key in skin.idle_keys]
            for name in _ACTION_GIF_ORDER:
                keys = skin.actions.get(name) or ()
                step = skin.action_steps_ms.get(name, skin.action_step_ms)
                sequence += [(key, step) for key in keys]
            sequence += [(skin.idle_keys[0], 400)] if skin.idle_keys else []
            _gif(skin.frames, os.path.join(args.out, "preview.gif"), sequence)
        else:
            _gif(skin.frames, os.path.join(args.out, "preview.gif"))

    print(f"输出目录：{args.out}")
    print(f"帧数：{len(skin.frames)}，窗口：{skin.size}，眨眼：{skin.has_blink}")


if __name__ == "__main__":
    main()
