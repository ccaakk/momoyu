# -*- coding: utf-8 -*-
"""fitting_room_skin_page.py —— 试衣间桌宠皮肤列表分页查询与分页状态（纯标准库）

职责：
    list_skins_page：按服务端 GET /api/pet/skins?limit=&offset= 分页契约取一页皮肤
    -> 解析 skins / total / hasMore / offset，旧服务端缺字段时按单页全量回退
    SkinListState：界面层累积已加载皮肤、追加去重、刷新保留已展开页数、判断是否需轮询

不导入 tkinter / Pillow，导入时不发起网络请求，可离线单测。
服务端口径见 fitting-room m0/src/pet/skins-page.ts：默认每页 10，limit 1..100，offset >= 0。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import fitting_room.fitting_room_client as frc  # 请求与皮肤解析（延迟依赖由调用方 import）

SKIN_PAGE_SIZE = 10             # 默认每页条数（与服务端一致）
SKIN_MAX_LIMIT = 100            # 单页最大条数（与服务端一致）


def normalize_query(limit: Any, offset: Any) -> tuple[int, int]:
    """钳制分页参数：limit 记为 1..100、offset >= 0；非法值回默认（不抛异常）。"""
    try:
        lim = int(limit)
    except (TypeError, ValueError):
        lim = SKIN_PAGE_SIZE
    lim = min(SKIN_MAX_LIMIT, max(1, lim))
    try:
        off = int(offset)
    except (TypeError, ValueError):
        off = 0
    return lim, max(0, off)


@dataclass
class SkinPage:
    """一页皮肤列表：skins、分页前全量 total、是否还有下一页、本页起始 offset。"""

    skins: list = field(default_factory=list)
    total: int = 0
    has_more: bool = False
    offset: int = 0


def _int_field(value: Any, default: int) -> int:
    """非负整数解析：布尔 / 非数字 / 负数都回退 default。"""
    if isinstance(value, bool):
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return num if num >= 0 else default


def parse_skin_page(data: Any, *, offset: int = 0) -> SkinPage:
    """解析分页响应；total/hasMore/offset 非法或缺失时回退（兼容旧服务端）。

    skins 不是列表时抛 FittingRoomFormatError；单条非法皮肤由 _parse_skin 跳过。
    """
    if not isinstance(data, dict):
        raise frc.FittingRoomFormatError("试衣间返回的皮肤列表格式异常。")
    items = data.get("skins")
    if not isinstance(items, list):
        raise frc.FittingRoomFormatError("试衣间返回的皮肤列表格式异常。")
    skins = []
    for item in items:
        skin = frc._parse_skin(item)
        if skin is not None:
            skins.append(skin)
    total = max(_int_field(data.get("total"), len(skins)), len(skins))
    return SkinPage(
        skins=skins,
        total=total,
        has_more=data.get("hasMore") is True,
        offset=_int_field(data.get("offset"), max(0, int(offset or 0))),
    )


def list_skins_page(cfg: Any, limit: int = SKIN_PAGE_SIZE,
                    offset: int = 0) -> SkinPage:
    """请求一页桌宠皮肤：GET /api/pet/skins?limit=&offset=（只读，不产生生图费用）。"""
    lim, off = normalize_query(limit, offset)
    path = f"/api/pet/skins?limit={lim}&offset={off}"
    data = frc._get_json(frc.effective_config(cfg), path)
    return parse_skin_page(data, offset=off)


class SkinListState:
    """分页累积状态：已加载皮肤、总数、是否还有更多，以及刷新时的保留页数。"""

    def __init__(self):
        self.skins: list = []
        self.total: int = 0
        self.has_more: bool = False

    def reset(self) -> None:
        """清空已加载内容（回第一页前调用）。"""
        self.skins = []
        self.total = 0
        self.has_more = False

    def apply(self, page: SkinPage, append: bool = False) -> list:
        """应用一页并返回本次新增的皮肤（供界面只下载新缩略图）。

        append=True 时按 id 去重追加；False 时整体替换为这一页。
        """
        if append:
            known = {getattr(skin, "id", "") for skin in self.skins}
            fresh = [skin for skin in page.skins
                     if getattr(skin, "id", "") not in known]
            self.skins = self.skins + fresh
        else:
            fresh = list(page.skins)
            self.skins = list(fresh)
        self.total = max(page.total, len(self.skins))
        self.has_more = bool(page.has_more)
        return fresh

    @property
    def remaining(self) -> int:
        """服务器上还有多少条尚未加载。"""
        return max(0, self.total - len(self.skins))

    def refresh_limit(self) -> int:
        """刷新时请求的条数：不把用户已展开的页数收回（对齐网页 refreshLoaded）。"""
        return min(SKIN_MAX_LIMIT, max(SKIN_PAGE_SIZE, len(self.skins)))

    def needs_poll(self) -> bool:
        """列表里是否存在生成中的皮肤（需要静默轮询刷新状态）。"""
        return any(getattr(skin, "status", "") == "running"
                   for skin in self.skins)


__all__ = [
    "SKIN_PAGE_SIZE",
    "SKIN_MAX_LIMIT",
    "SkinPage",
    "SkinListState",
    "normalize_query",
    "parse_skin_page",
    "list_skins_page",
]