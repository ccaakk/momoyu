# -*- coding: utf-8 -*-
"""zoom_master.py —— 缩放预览的母版优先来源（不依赖 tkinter）。

职责：
    native_percent(manifest)：皮肤母版原生档位（母版像素 / 窗口像素，向下取整到 10%）
    MasterController：持有当前正式 Skin 与按需后台加载的“母版 Skin”（原生档位）
    -> 滚轮预览优先从母版缩采样，放大预览也清晰
    -> 母版未就绪时退回从当前正式 Skin 缩放，就绪后 poll() 返回 True 让调用方重刷
    -> reset / on_formal 在换皮与正式档位更新时维护状态并释放缓存

预览缓存复用 pet.zoom_preview.PreviewCache（键含来源档位，跨倍率不串）。
不依赖 tkinter；Pillow 只在默认加载器里懒导入 pet.pet_skin，可离线单测。
"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable

import pet.pet_zoom as pet_zoom          # 缩放档位换算（纯标准库）
import pet.zoom_preview as zoom_preview  # 预览皮肤 LRU 缓存

MASTER_PREVIEW_LIMIT = 3      # 预览缓存档位上限（每档可能持有整组缩放帧）
DEFAULT_NATIVE_PERCENT = 400  # 清单缺字段时的原生档位（等同不限制）


def _num(value: Any, default: float = 0.0) -> float:
    """宽松数值转换；非法值返回 default。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def manifest_of(skin: Any) -> dict:
    """取皮肤的基础清单（优先 base_manifest，回退 manifest）；非 dict 返回空表。"""
    base = getattr(skin, "base_manifest", None)
    if isinstance(base, dict) and base:
        return base
    manifest = getattr(skin, "manifest", None)
    return manifest if isinstance(manifest, dict) else {}


def native_percent(manifest: Any) -> int:
    """母版原生档位：100 * min(canvas/(window*scale))，向下取整到 10%，clamp 50..400。

    480×640 画布 / 240×320 窗口 -> 200；960×1280 画布 -> 400。
    清单非法或缺字段时回退 400（不限制来源，行为同旧版）。
    """
    if not isinstance(manifest, dict):
        return DEFAULT_NATIVE_PERCENT
    canvas, window = manifest.get("canvas"), manifest.get("window")
    if not isinstance(canvas, dict) or not isinstance(window, dict):
        return DEFAULT_NATIVE_PERCENT
    cw, ch = _num(canvas.get("w")), _num(canvas.get("h"))
    ww, wh = _num(window.get("w")), _num(window.get("h"))
    scale = _num(manifest.get("scale"), 1.0)
    if scale <= 0:
        scale = 1.0
    if cw <= 0 or ch <= 0 or ww <= 0 or wh <= 0:
        return DEFAULT_NATIVE_PERCENT
    ratio = min(cw / (ww * scale), ch / (wh * scale))
    step = pet_zoom.PET_SCALE_STEP
    pct = (int(ratio * 100.0) // step) * step
    return max(pet_zoom.PET_SCALE_MIN, min(pet_zoom.PET_SCALE_MAX, pct))


def _default_loader(path: str, zoom: float) -> Any:
    """默认母版加载器：共享 pet_skin 缓存，并补齐程序化动作；失败由控制器记失败。"""
    import pet.pet_skin as pet_skin
    import pet.skin_switch as skin_switch
    skin = pet_skin.load_skin_cached(path, zoom=zoom)
    return skin_switch.prepare_skin(skin, path)


class MasterController:
    """缩放预览控制器：选择采样来源（母版 / 正式 Skin）并返回目标档位预览。"""

    def __init__(self, *, loader: Callable[[str, float], Any] | None = None,
                 path_getter: Callable[[], str | None] | None = None,
                 limit: int = MASTER_PREVIEW_LIMIT):
        self._loader = loader or _default_loader
        self._path_getter = path_getter or (lambda: None)
        self._cache = zoom_preview.PreviewCache(limit=limit)
        self._skin: Any = None          # 当前正式 Skin
        self._master: Any = None        # 母版 Skin（原生档位）
        self._master_token = 0
        self._loading = False
        self._failed = False            # 本次 reset 内母版加载失败过：不再重试
        self._results: queue.Queue = queue.Queue()

    # ---- 状态维护 ----
    @property
    def cache(self) -> zoom_preview.PreviewCache:
        return self._cache

    def reset(self, skin: Any) -> None:
        """换皮：记录新正式 Skin，丢弃旧母版与预览缓存，作废在途母版加载。"""
        self._skin = skin
        self._master = None
        self._loading = False
        self._failed = False
        self._master_token += 1
        self._cache.clear()
        self._drain()

    def on_formal(self, skin: Any) -> None:
        """正式档位更新：记录新正式 Skin；到原生档位时直接复用为母版。"""
        self._skin = skin
        if skin is None:
            return
        if pet_zoom.zoom_to_percent(getattr(skin, "zoom", 1.0)) >= self.native():
            self._master = skin
            self._loading = False
            self._master_token += 1

    def native(self) -> int:
        """当前皮肤的原生档位；没有正式 Skin 时返回 100。"""
        if self._skin is None:
            return pet_zoom.PET_SCALE_DEFAULT
        return native_percent(manifest_of(self._skin))

    # ---- 预览来源 ----
    def preview_for(self, pct: Any) -> Any:
        """目标档位的预览 Skin；没有正式 Skin 时返回 None。

        缩小（目标 <= 正式档位）直接缩正式帧；放大时优先母版，母版未就绪先
        用正式帧顶一下并触发后台加载（load_stage 由 poll 通知完成）。
        """
        formal = self._skin
        if formal is None:
            return None
        try:
            target = int(pct)
        except (TypeError, ValueError):
            target = pet_zoom.PET_SCALE_DEFAULT
        formal_pct = pet_zoom.zoom_to_percent(getattr(formal, "zoom", 1.0))
        source = self._pick_source(target, formal, formal_pct)
        return self._cache.get(source, target)

    def _pick_source(self, target: int, formal: Any, formal_pct: int) -> Any:
        if target <= formal_pct:
            return formal
        if self._master is not None:
            return self._master
        if self._failed:
            return formal
        self._start_master(formal_pct)
        return formal

    # ---- 母版后台加载 ----
    def _start_master(self, formal_pct: int) -> None:
        if self._loading or self._failed:
            return
        try:
            path = self._path_getter()
        except Exception:
            path = None
        native = self.native()
        if not path or native <= formal_pct:
            self._failed = True
            return
        self._loading = True
        self._master_token += 1
        token = self._master_token
        zoom = pet_zoom.percent_to_zoom(native)
        results = self._results

        def worker():
            try:
                skin = self._loader(path, zoom)
            except Exception as exc:  # noqa: BLE001 - 结果交给主线程判定
                results.put((token, None, exc))
            else:
                results.put((token, skin, None))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self) -> bool:
        """主线程轮询母版加载结果；母版刚就绪返回 True（调用方应重刷预览）。"""
        ready = False
        while True:
            try:
                token, skin, exc = self._results.get_nowait()
            except queue.Empty:
                break
            if token != self._master_token:
                continue
            self._loading = False
            if (exc is not None or skin is None
                    or getattr(skin, "degraded", False)):
                self._failed = True
                continue
            self._master = skin
            ready = True
        return ready

    def _drain(self) -> None:
        while True:
            try:
                self._results.get_nowait()
            except queue.Empty:
                break


__all__ = [
    "MASTER_PREVIEW_LIMIT", "DEFAULT_NATIVE_PERCENT", "manifest_of",
    "native_percent", "MasterController",
]