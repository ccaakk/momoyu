# -*- coding: utf-8 -*-
"""rig_cache.py —— 2.5D 骨骼皮肤的烘焙帧磁盘缓存（标准库 + Pillow，不依赖 tkinter）。

职责：
    cache_key / entry_dir：按 素材指纹 + 缩放百分比 + 缓存版本 生成条目目录
    load_frames / save_frames / has_frames：基础帧（idle/动作）整组读写
    load_frame / save_frame：表情帧按帧键单独读写（写穿到同一条目）
    prune：只保留最近 MAX_ENTRIES 个条目

目录结构：<皮肤目录>/.rig-cache/<16位key>/{meta.json, f000.png, f001.png, x_<hash>.png}
pet_skin._fingerprint 只统计 pet.json / 帧 / render.files，会忽略 .rig-cache。
所有接口 best-effort：IO / 权限 / 损坏一律返回 None/False，绝不抛给调用方。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from typing import Any

from PIL import Image

CACHE_DIR_NAME = ".rig-cache"     # 皮肤目录下的缓存子目录
CACHE_VERSION = 1                 # 烘焙逻辑变化时 +1，旧缓存自动失效
MAX_ENTRIES = 4                   # 每个皮肤最多保留的缓存条目数
_LOCK = threading.RLock()         # 同进程写缓存 / 裁剪串行化

_HEX = set("0123456789abcdef")


def cache_key(fingerprint: Any, zoom_pct: int) -> str:
    """由素材指纹 + 缩放百分比生成稳定的条目名（16 位十六进制）。"""
    raw = repr((CACHE_VERSION, fingerprint, int(zoom_pct))).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def _root(skin_dir: str) -> str:
    return os.path.join(str(skin_dir), CACHE_DIR_NAME)


def entry_dir(skin_dir: str, key: str) -> str:
    """缓存条目目录：<皮肤目录>/.rig-cache/<key>。"""
    return os.path.join(_root(skin_dir), key)


def _frame_name(index: int) -> str:
    return f"f{index:03d}.png"


def _expr_name(frame_key: str) -> str:
    digest = hashlib.sha1(str(frame_key).encode("utf-8")).hexdigest()[:16]
    return f"x_{digest}.png"


def _read_meta(folder: str) -> Any:
    try:
        with open(os.path.join(folder, "meta.json"), "r",
                  encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _meta_ok(meta: Any, zoom_pct: int, win: tuple[int, int],
             expected_keys: list[str]) -> bool:
    if not isinstance(meta, dict):
        return False
    if meta.get("version") != CACHE_VERSION:
        return False
    if meta.get("zoom_pct") != int(zoom_pct):
        return False
    if list(meta.get("window") or []) != [int(win[0]), int(win[1])]:
        return False
    return list(meta.get("keys") or []) == list(expected_keys)


def _open_rgb(path: str, win: tuple[int, int]) -> Image.Image | None:
    try:
        with Image.open(path) as img:
            img.load()
            if img.size != (int(win[0]), int(win[1])):
                return None
            return img.convert("RGB")
    except (OSError, ValueError):
        return None


def _remove_entry(skin_dir: str, key: str) -> None:
    try:
        shutil.rmtree(entry_dir(skin_dir, key), ignore_errors=True)
    except Exception:
        pass


def load_frames(skin_dir: str, fingerprint: Any, zoom_pct: int,
                win: tuple[int, int],
                expected_keys: list[str]) -> dict[str, Image.Image] | None:
    """读取整组基础帧；meta 不匹配或任一帧缺失/损坏时返回 None。

    半坏条目会尽力删除，下次加载重新烘焙。
    """
    key = cache_key(fingerprint, zoom_pct)
    folder = entry_dir(skin_dir, key)
    if not _meta_ok(_read_meta(folder), zoom_pct, win, expected_keys):
        return None
    frames: dict[str, Image.Image] = {}
    for index, frame_key in enumerate(expected_keys):
        img = _open_rgb(os.path.join(folder, _frame_name(index)), win)
        if img is None:
            _remove_entry(skin_dir, key)
            return None
        frames[frame_key] = img
    return frames


def has_frames(skin_dir: str, fingerprint: Any, zoom_pct: int,
               win: tuple[int, int], expected_keys: list[str]) -> bool:
    """只校验 meta 与帧文件存在，不打开图片（供打开桌宠前判断能否同步加载）。"""
    key = cache_key(fingerprint, zoom_pct)
    folder = entry_dir(skin_dir, key)
    if not _meta_ok(_read_meta(folder), zoom_pct, win, expected_keys):
        return False
    return all(os.path.isfile(os.path.join(folder, _frame_name(index)))
               for index in range(len(expected_keys)))


def save_frames(skin_dir: str, fingerprint: Any, zoom_pct: int,
                win: tuple[int, int], frames: dict[str, Image.Image],
                keys: list[str]) -> bool:
    """把整组基础帧写入缓存（临时目录写完再改名）；任何失败返回 False。"""
    key = cache_key(fingerprint, zoom_pct)
    root = _root(skin_dir)
    tmp = os.path.join(root, f"{key}.tmp{os.getpid()}")
    final = os.path.join(root, key)
    try:
        with _LOCK:
            if os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp, exist_ok=True)
            for index, frame_key in enumerate(keys):
                frames[frame_key].convert("RGB").save(
                    os.path.join(tmp, _frame_name(index)), format="PNG")
            meta = {"version": CACHE_VERSION, "zoom_pct": int(zoom_pct),
                    "window": [int(win[0]), int(win[1])], "keys": list(keys)}
            with open(os.path.join(tmp, "meta.json"), "w",
                      encoding="utf-8") as fh:
                json.dump(meta, fh)
            if os.path.isdir(final):
                shutil.rmtree(final, ignore_errors=True)
            os.replace(tmp, final)
            prune(skin_dir)
        return True
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        return False


def prune(skin_dir: str, keep: int = MAX_ENTRIES) -> None:
    """只保留最近修改的 keep 个条目目录，其余删除；失败忽略。"""
    root = _root(skin_dir)
    try:
        with _LOCK:
            entries: list[tuple[float, str]] = []
            for name in os.listdir(root):
                if len(name) != 16 or not set(name) <= _HEX:
                    continue
                path = os.path.join(root, name)
                try:
                    entries.append((os.path.getmtime(path), path))
                except OSError:
                    continue
            entries.sort(reverse=True)
            for _mtime, path in entries[max(1, int(keep)):]:
                shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


def load_frame(skin_dir: str, fingerprint: Any, zoom_pct: int,
               frame_key: str, win: tuple[int, int]) -> Image.Image | None:
    """读取单个表情帧（不校验 meta，只校验尺寸）；缺失/损坏返回 None。"""
    folder = entry_dir(skin_dir, cache_key(fingerprint, zoom_pct))
    return _open_rgb(os.path.join(folder, _expr_name(frame_key)), win)


def save_frame(skin_dir: str, fingerprint: Any, zoom_pct: int,
               frame_key: str, image: Image.Image) -> bool:
    """写入单个表情帧到对应条目目录（目录不存在则创建；不写 meta）。"""
    folder = entry_dir(skin_dir, cache_key(fingerprint, zoom_pct))
    path = os.path.join(folder, _expr_name(frame_key))
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with _LOCK:
            os.makedirs(folder, exist_ok=True)
            image.convert("RGB").save(tmp, format="PNG")
            os.replace(tmp, path)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


__all__ = [
    "CACHE_DIR_NAME", "CACHE_VERSION", "MAX_ENTRIES", "cache_key",
    "entry_dir", "load_frames", "has_frames", "save_frames", "prune",
    "load_frame", "save_frame",
]
