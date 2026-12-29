# -*- coding: utf-8 -*-
"""pet_render.py —— rig / atlas 渲染皮肤加载分派（不依赖 tkinter）

职责：
    按 pet.json 的 render.kind 把加载分派给 rig_pet / atlas_pet
    -> atlas 皮肤同时带预拆 frames 时返回 None，由 pet_skin 的帧图路径播放
    -> 统一把底层异常转成 pet_skin.SkinError（保留 2.5D 原有错误文案）

供 pet_skin.load_skin 调用，避免在冻结文件里继续堆分支。
"""

from __future__ import annotations

from typing import Any


def load_render_skin(render: dict[str, Any], skin_dir: str,
                     base_manifest: dict[str, Any], win: tuple[int, int], *,
                     zoom: float = 1.0, fingerprint: tuple | None = None):
    """按 render.kind 加载渲染皮肤；返回 None 表示交给帧图路径处理。

    fingerprint 为调用方已算好的素材指纹，传下去避免重复扫盘。
    """
    import pet.pet_skin as pet_skin
    kind = render.get("kind")
    if kind == "atlas" and base_manifest.get("frames"):
        return None
    try:
        if kind == "rig":
            import pet.rig_pet as rig_pet
            return rig_pet.load_rig_skin(skin_dir, base_manifest, win,
                                         zoom=zoom, fingerprint=fingerprint)
        import pet.atlas_pet as atlas_pet
        return atlas_pet.load_atlas_skin(skin_dir, base_manifest, win,
                                         zoom=zoom, fingerprint=fingerprint)
    except pet_skin.SkinError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转成 SkinError
        label = "2.5D" if kind == "rig" else "动作图集"
        raise pet_skin.SkinError(f"{label}皮肤加载失败：{exc}") from exc


__all__ = ["load_render_skin"]
