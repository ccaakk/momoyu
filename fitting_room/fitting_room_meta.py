# -*- coding: utf-8 -*-
"""fitting_room_meta.py —— 试衣间皮肤安装元数据（纯标准库，不依赖 Tk / Pillow）

职责：
    读写皮肤目录内的 .fitting-meta.json（slug / bundle_sha256 / source_updated_at / installed_at）
    -> 与服务端 SkinSummary 的 updated_at / bundleSha256 对比，判断「有更新」

元数据写在皮肤目录内、由 install_skin 在 _replace_dir 之前写入：不是 zip 成员，
不影响「精确文件集」校验；目录被删除时元数据一起消失。
"""

from __future__ import annotations

import json
import os
from typing import Any

META_NAME = ".fitting-meta.json"          # 皮肤目录内的安装元数据文件名
META_FIELDS = ("slug", "bundle_sha256", "source_updated_at", "installed_at")
MAX_META_BYTES = 64 * 1024                # 元数据文件大小上限
_MAX_FIELD_CHARS = 200                    # 单个字段最长字符数


def clean_meta(raw: Any) -> dict[str, str]:
    """只保留四个字符串字段；非 dict / 非字符串值一律回退空串。"""
    out = {key: "" for key in META_FIELDS}
    if not isinstance(raw, dict):
        return out
    for key in META_FIELDS:
        value = raw.get(key)
        if isinstance(value, str):
            out[key] = value.strip()[:_MAX_FIELD_CHARS]
    return out


def meta_path(skin_dir: str) -> str:
    """皮肤目录内元数据文件的完整路径。"""
    return os.path.join(skin_dir, META_NAME)


def read_meta(skin_dir: str) -> dict[str, str]:
    """读取皮肤目录元数据；缺失 / 损坏 / 过大一律返回全空字段。"""
    try:
        if os.path.getsize(meta_path(skin_dir)) > MAX_META_BYTES:
            return clean_meta(None)
        with open(meta_path(skin_dir), "r", encoding="utf-8") as f:
            return clean_meta(json.load(f))
    except (OSError, ValueError):
        return clean_meta(None)


def write_meta(skin_dir: str, meta: Any) -> bool:
    """原子写入 .fitting-meta.json（tmp + os.replace）；失败返回 False。"""
    path = meta_path(skin_dir)
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean_meta(meta), f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def update_available(local: Any, server_updated_at: Any = "",
                     server_sha256: Any = "") -> bool:
    """本地安装记录与服务端对比：双方都有 sha 时比 sha，否则比 updated_at。

    本地没有元数据（旧安装）或任一侧缺少对应字段时返回 False。
    """
    meta = clean_meta(local)
    sha = server_sha256.strip().lower() if isinstance(server_sha256, str) else ""
    local_sha = meta["bundle_sha256"].lower()
    if local_sha and sha:
        return local_sha != sha
    updated = (server_updated_at.strip()
               if isinstance(server_updated_at, str) else "")
    local_updated = meta["source_updated_at"]
    if local_updated and updated:
        return local_updated != updated
    return False


def skin_is_atlas(dir_name: Any, root: str | None = None) -> bool:
    """本地已安装皮肤是否图集渲染（pet.json 的 render.kind == "atlas"）。

    目录缺失 / 文件损坏 / 字段缺失一律返回 False（界面据此决定是否显示「生成动作…」）。
    """
    import fitting_room.fitting_room_client as fitting_room_client
    if not isinstance(dir_name, str) or not dir_name:
        return False
    try:
        base = fitting_room_client.skins_root(root)
        with open(os.path.join(base, dir_name, "pet.json"),
                  encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        return False
    render = manifest.get("render") if isinstance(manifest, dict) else None
    return isinstance(render, dict) and render.get("kind") == "atlas"


__all__ = [
    "META_NAME", "META_FIELDS", "clean_meta", "meta_path", "read_meta",
    "write_meta", "update_available", "skin_is_atlas",
]
