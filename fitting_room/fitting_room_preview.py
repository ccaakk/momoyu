# -*- coding: utf-8 -*-
"""fitting_room_preview.py —— 试衣间桌宠皮肤列表的预览图下载（纯标准库）

职责：
    按皮肤列表里的 previewUrl 拉取全身待机缩略图（PNG），供「试衣间桌宠」窗口展示
    -> 复用 fitting_room_client 的 Bearer 鉴权、同源跳转拒绝、超时重试与大小上限

不导入 tkinter / Pillow，不在导入时发起网络请求，可离线单测。
"""

from __future__ import annotations

from typing import Any

import fitting_room.fitting_room_client as frc  # Bearer 请求与错误类型

MAX_PREVIEW_BYTES = 4 * 1024 * 1024  # 单张预览图上限
PREVIEW_TIMEOUT = 15.0              # 缩略图只是辅助；并行流式下载，单张慢不拖累其它张
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def download_preview(cfg: Any, skin: Any) -> bytes:
    """下载某套皮肤的列表预览图；没有 previewUrl 或返回非 PNG 时抛 FittingRoom 错误。"""
    path = getattr(skin, "preview_path", "")
    skin_id = getattr(skin, "id", "")
    if not isinstance(path, str) or path != f"/api/pet/skins/{skin_id}/preview":
        raise frc.FittingRoomFormatError("这个皮肤没有可用的预览图。")
    data = frc._request(
        frc.effective_config(cfg), path, accept="image/png",
        max_bytes=MAX_PREVIEW_BYTES, timeout=PREVIEW_TIMEOUT)
    if not data.startswith(PNG_MAGIC):
        raise frc.FittingRoomFormatError("试衣间返回的预览图不是有效 PNG。")
    return data