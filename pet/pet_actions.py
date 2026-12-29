# -*- coding: utf-8 -*-
"""pet_actions.py —— 程序化动作规格与动作元信息（纯逻辑，不依赖 Tk / Pillow）。

职责：
    ProcStep / ProcAction：程序化动作的逐步仿射参数（缩放/旋转/平移按脚底 pivot）
    PROC_ACTIONS：nod 点头 / wiggle 摇摆 / hop 连跳 / stretch 伸懒腰
    OPTIONAL_ACTION_META：可选动作（含试衣间生图的 dance/eat/sleep）的中文标签与台词
    label_for / quotes_for：清单 action_labels / action_quotes 优先，其次内置表
    proc_frame_keys：虚拟帧键 proc_<action>_<i>

纯数据与纯函数，可离线单测；实际渲染在 pet.proc_frames。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ProcStep:
    """程序化动作的一帧：源帧键 + 仿射参数（相对窗口尺寸/度数）。"""

    src: str = "idle_0"       # 取哪张基础帧（缺失时回退 idle_0）
    sx: float = 1.0           # 水平缩放（绕脚底 pivot）
    sy: float = 1.0           # 垂直缩放
    rot: float = 0.0          # 旋转角度（度，正 = 顺时针）
    dx: float = 0.0           # 水平平移（占窗口宽的比例）
    dy: float = 0.0           # 垂直上移（占窗口高的比例，正 = 向上）


@dataclass(frozen=True)
class ProcAction:
    """一个程序化动作：名称、中文标签、台词、步进与帧序列。"""

    name: str
    label: str
    quotes: tuple[str, ...]
    step_ms: int
    steps: tuple[ProcStep, ...]


PROC_ACTIONS: tuple[ProcAction, ...] = (
    ProcAction(
        name="nod", label="点头",
        quotes=("嗯嗯～", "点头点头", "好嘞！", "收到～"),
        step_ms=160,
        steps=(
            ProcStep(sy=0.97, sx=1.01),
            ProcStep(sy=0.93, sx=1.02),
            ProcStep(sy=0.96, sx=1.01),
            ProcStep(),
        ),
    ),
    ProcAction(
        name="wiggle", label="摇摆",
        quotes=("晃晃～", "扭一扭～", "摇摆摇摆", "跟着节奏晃～"),
        step_ms=130,
        steps=(
            ProcStep(rot=3.5),
            ProcStep(rot=-3.5),
            ProcStep(rot=3.0),
            ProcStep(rot=-3.0),
            ProcStep(rot=1.5),
            ProcStep(),
        ),
    ),
    ProcAction(
        name="hop", label="连跳",
        quotes=("蹦蹦！", "跳跳跳～", "哒哒蹦～", "高兴得蹦起来～"),
        step_ms=120,
        steps=(
            ProcStep(sx=1.04, sy=0.92),
            ProcStep(sx=0.96, sy=1.05, dy=0.06),
            ProcStep(sx=0.98, sy=1.03, dy=0.10),
            ProcStep(sx=0.97, sy=1.04, dy=0.06),
            ProcStep(sx=1.05, sy=0.93),
            ProcStep(sx=0.99, sy=1.02),
        ),
    ),
    ProcAction(
        name="stretch", label="伸懒腰",
        quotes=("伸个懒腰～", "啊——舒服", "肩膀松一松～", "抻一抻～"),
        step_ms=220,
        steps=(
            ProcStep(sx=0.99, sy=1.02),
            ProcStep(sx=0.97, sy=1.05),
            ProcStep(sx=0.96, sy=1.07),
            ProcStep(sx=0.97, sy=1.06),
            ProcStep(sx=0.99, sy=1.03),
            ProcStep(),
        ),
    ),
)

# 可选动作中文标签与台词：程序化动作 + 试衣间生图动作（dance/eat/sleep）
OPTIONAL_ACTION_META: dict[str, tuple[str, tuple[str, ...]]] = {
    act.name: (act.label, act.quotes) for act in PROC_ACTIONS
}
OPTIONAL_ACTION_META.update({
    "dance": ("跳舞", ("来跳一支～", "节拍起！", "转个圈～", "舞一个！")),
    "eat": ("干饭", ("开吃！", "啊呜一口～", "干饭时间到", "来点零食～")),
    "sleep": ("打盹", ("困了……", "眯一会儿～", "打个盹……", "呼——")),
})

MAX_LABEL_CHARS = 32     # 中文标签长度上限（与清单动作名上限一致）
MAX_QUOTES = 24          # 单个动作最多采用的台词条数


def proc_frame_keys(name: str) -> tuple[str, ...]:
    """程序化动作的虚拟帧键序列 proc_<name>_<i>。"""
    act = next((a for a in PROC_ACTIONS if a.name == name), None)
    if act is None:
        return ()
    return tuple(f"proc_{name}_{i}" for i in range(len(act.steps)))


def _manifest_map(manifest: Any, field: str) -> dict:
    if not isinstance(manifest, dict):
        return {}
    value = manifest.get(field)
    return value if isinstance(value, dict) else {}


def label_for(manifest: Any, name: Any) -> str:
    """动作中文标签：清单 action_labels[name] 优先，其次内置表；未知返回空串。"""
    if not isinstance(name, str) or not name:
        return ""
    text = _manifest_map(manifest, "action_labels").get(name)
    if isinstance(text, str) and text.strip():
        return text.strip()[:MAX_LABEL_CHARS]
    meta = OPTIONAL_ACTION_META.get(name)
    return meta[0] if meta else ""


def quotes_for(manifest: Any, name: Any) -> tuple[str, ...]:
    """动作专属台词：清单 action_quotes[name] 优先，其次内置表；未知返回空元组。"""
    if not isinstance(name, str) or not name:
        return ()
    raw = _manifest_map(manifest, "action_quotes").get(name)
    if isinstance(raw, (list, tuple)):
        cleaned = tuple(str(q).strip() for q in raw
                        if isinstance(q, (str, int, float))
                        and str(q).strip())
        if cleaned:
            return cleaned[:MAX_QUOTES]
    meta = OPTIONAL_ACTION_META.get(name)
    return tuple(meta[1]) if meta else ()


__all__ = [
    "ProcStep", "ProcAction", "PROC_ACTIONS", "OPTIONAL_ACTION_META",
    "MAX_LABEL_CHARS", "MAX_QUOTES", "proc_frame_keys", "label_for",
    "quotes_for",
]