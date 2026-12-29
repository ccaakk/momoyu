# -*- coding: utf-8 -*-
"""atlas_model.py —— 动作图集皮肤纯逻辑（不依赖 Tk / Pillow）

职责：
    校验 atlas.json（版本号、spritesheetPath、tracks 轨道表）
    -> 图集行名到 momoyu 动作键的映射与帧键生成（idle_0 … review_7）
    -> 8 列 × 9 行网格与单格矩形
    -> 按服务端 frame-layout 同款公式，把各格可见内容换算成 480×640 画布布局

图集规格对齐 Codex hatch-pet / dsh-pet：8 列 × 9 行、单格 192×208、整图 1536×1872。
供 atlas_pet（Pillow 切格/合成）、fitting_room_client（安装校验）与离线测试复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

ATLAS_COLS = 8                  # 每行帧数
ATLAS_ROWS = 9                  # 基础动作行数（试衣间追加动作后行数会更多，动态推导）
MAX_ATLAS_ROWS = 24             # 图集最多行数（防异常大图）
ATLAS_CELL_ASPECT = (192, 208)  # 标准单格宽高比（单格高度按此由宽度推导）
MIN_CELL = 64                   # 单格最小像素（过小视为无效图集）
MIN_STEP_MS = 40                # 步进间隔下限
MAX_STEP_MS = 1000              # 步进间隔上限
DEFAULT_STEP_MS = 200           # 非法 stepMs 的默认值
TOP_PAD = 40                    # 画布顶部预留（与 m0 frame-layout.ts 一致）

# 图集行名 -> momoyu 桌面端动作键（idle 进 idle_cycle，其余进 actions）
ATLAS_ACTION_KEYS: dict[str, str] = {
    "idle": "idle",
    "running-right": "run_right",
    "running-left": "run_left",
    "waving": "waving",
    "jumping": "jumping",
    "failed": "failed",
    "waiting": "waiting",
    "running": "running",
    "review": "review",
    "dance": "dance",   # 试衣间追加动作：跳舞
    "eat": "eat",       # 试衣间追加动作：干饭
    "sleep": "sleep",   # 试衣间追加动作：打盹
}


class AtlasError(Exception):
    """图集清单或网格非法（中文消息）。"""


@dataclass(frozen=True)
class AtlasTrack:
    name: str                 # 图集行名（running-right …）
    key: str                  # momoyu 动作键（run_right …）
    row: int                  # 图集行号 0..8
    frames: int               # 该行帧数 1..8
    step_ms: int              # 播放步进间隔（已 clamp）
    loop: bool                # 是否循环动作
    keys: tuple[str, ...]     # 帧键（idle_0 / run_right_0 …）


@dataclass(frozen=True)
class AtlasLayout:
    crop: tuple[int, int, int, int]   # 所有帧可见内容的并集外接框（单格坐标）
    out_w: int                        # 缩放到画布后的内容宽
    out_h: int                        # 缩放到画布后的内容高
    left: int                         # 在画布上的左边距
    top: int                          # 在画布上的上边距


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def clamp_step(value: Any) -> int:
    """把 stepMs 归一到 [MIN_STEP_MS, MAX_STEP_MS]；非法值回退默认。"""
    if not _is_number(value):
        return DEFAULT_STEP_MS
    return max(MIN_STEP_MS, min(MAX_STEP_MS, int(value)))


def momoyu_key(name: Any) -> str | None:
    """图集行名 -> momoyu 动作键；未知行名返回 None。"""
    if not isinstance(name, str):
        return None
    return ATLAS_ACTION_KEYS.get(name)


def frame_key(key: str, index: int) -> str:
    """momoyu 动作键 + 帧序号 -> 帧键（idle_0、run_right_3 …）。"""
    return f"{key}_{index}"


def parse_atlas_manifest(data: Any) -> tuple[list[AtlasTrack], list[str]]:
    """校验 atlas.json，返回 (轨道列表, warning 列表)。

    - spriteVersionNumber 必须为 1；tracks 必须是非空对象
    - 每轨 row 0..8、frames 1..8、stepMs 归一到 40..1000、loop 取布尔
    - 未知行名忽略并记 warning；缺 idle 轨抛 AtlasError
    """
    if not isinstance(data, dict):
        raise AtlasError("atlas.json 顶层必须是对象")
    version = data.get("spriteVersionNumber")
    if not _is_int(version) or version != 1:
        raise AtlasError(f"仅支持 spriteVersionNumber=1 的图集（实际 {version!r}）")
    raw_tracks = data.get("tracks")
    if not isinstance(raw_tracks, dict) or not raw_tracks:
        raise AtlasError("atlas.json 缺少 tracks 轨道表")
    tracks: list[AtlasTrack] = []
    warnings: list[str] = []
    for name, spec in raw_tracks.items():
        key = momoyu_key(name)
        if key is None:
            warnings.append(f"未知图集动作 {str(name)[:32]}，已忽略")
            continue
        if not isinstance(spec, dict):
            raise AtlasError(f"轨道 {name} 必须是对象")
        row, frames = spec.get("row"), spec.get("frames")
        if not _is_int(row) or not 0 <= row < MAX_ATLAS_ROWS:
            raise AtlasError(f"轨道 {name} 的 row 非法：{row!r}")
        if not _is_int(frames) or not 1 <= frames <= ATLAS_COLS:
            raise AtlasError(f"轨道 {name} 的 frames 非法：{frames!r}")
        tracks.append(AtlasTrack(
            name=str(name),
            key=key,
            row=row,
            frames=frames,
            step_ms=clamp_step(spec.get("stepMs")),
            loop=bool(spec.get("loop")),
            keys=tuple(frame_key(key, i) for i in range(frames)),
        ))
    if not any(track.key == "idle" for track in tracks):
        raise AtlasError("图集缺少 idle 轨道")
    return tracks, warnings


def sheet_grid(width: Any, height: Any) -> tuple[int, int]:
    """校验图集整图尺寸并返回单格 (w, h)。

    宽度必须能被 8 整除；单格高度按标准 192:208 比例由单格宽推导，整图高度
    必须是单格高的整数倍（行数可多于基础 9 行，最多 MAX_ATLAS_ROWS 行）。
    """
    if not _is_int(width) or not _is_int(height) or width <= 0 or height <= 0:
        raise AtlasError("图集尺寸非法")
    if width % ATLAS_COLS:
        raise AtlasError(f"图集宽度 {width} 不是 {ATLAS_COLS} 列的整数倍")
    cell_w = width // ATLAS_COLS
    cell_h = max(1, round(cell_w * ATLAS_CELL_ASPECT[1] / ATLAS_CELL_ASPECT[0]))
    if cell_w < MIN_CELL or cell_h < MIN_CELL:
        raise AtlasError(f"图集单格过小：{cell_w}×{cell_h}")
    if height % cell_h:
        raise AtlasError(
            f"图集尺寸 {width}×{height} 不是 {ATLAS_COLS}×N 网格（单格高 {cell_h}）")
    rows = height // cell_h
    if rows > MAX_ATLAS_ROWS:
        raise AtlasError(f"图集行数 {rows} 超过上限 {MAX_ATLAS_ROWS}")
    return cell_w, cell_h


def cell_rect(row: int, col: int, cell_w: int,
              cell_h: int) -> tuple[int, int, int, int]:
    """第 row 行、第 col 帧的单格像素矩形 (left, top, right, bottom)。"""
    if not _is_int(row) or not 0 <= row < MAX_ATLAS_ROWS:
        raise AtlasError(f"图集行号越界：{row!r}")
    if not _is_int(col) or not 0 <= col < ATLAS_COLS:
        raise AtlasError(f"图集列号越界：{col!r}")
    left, top = col * cell_w, row * cell_h
    return left, top, left + cell_w, top + cell_h


def union_bbox(boxes: Iterable[tuple[int, int, int, int] | None]
               ) -> tuple[int, int, int, int] | None:
    """多个外接框的并集；全部为 None 返回 None。"""
    out: tuple[int, int, int, int] | None = None
    for box in boxes:
        if box is None:
            continue
        if out is None:
            out = tuple(int(v) for v in box)  # type: ignore[assignment]
            continue
        out = (min(out[0], box[0]), min(out[1], box[1]),
               max(out[2], box[2]), max(out[3], box[3]))
    return out


def frame_layout(boxes: Iterable[tuple[int, int, int, int] | None], *,
                 baseline_box: tuple[int, int, int, int] | None,
                 canvas_w: int, canvas_h: int, baseline_y: float,
                 top_pad: int = TOP_PAD) -> AtlasLayout:
    """按服务端 frame-layout.ts 同款公式计算画布布局。

    boxes 为所有帧在单格坐标下的可见外接框；baseline_box 为基线帧（idle_0）
    的外接框，其下沿对齐画布 baseline_y；保留跳跃等相对位移。
    """
    content = union_bbox(boxes)
    if content is None:
        raise AtlasError("图集内容为空（全部透明）")
    baseline = baseline_box or content
    crop_w = max(1, content[2] - content[0])
    crop_h = max(1, content[3] - content[1])
    above = max(1, baseline[3] - content[1])
    below = max(0, content[3] - baseline[3])
    scale = min(canvas_w / crop_w, (baseline_y - top_pad) / above)
    if below > 0:
        scale = min(scale, (canvas_h - baseline_y - 2) / below)
    if scale <= 0:
        raise AtlasError("图集布局缩放非法")
    out_w = max(1, round(crop_w * scale))
    out_h = max(1, round(crop_h * scale))
    left = round((canvas_w - out_w) / 2)
    top = max(0, round(baseline_y - above * scale))
    return AtlasLayout(crop=content, out_w=out_w, out_h=out_h,
                       left=left, top=top)


__all__ = [
    "ATLAS_COLS", "ATLAS_ROWS", "MAX_ATLAS_ROWS", "ATLAS_CELL_ASPECT",
    "MIN_CELL", "MIN_STEP_MS", "MAX_STEP_MS",
    "DEFAULT_STEP_MS", "TOP_PAD", "ATLAS_ACTION_KEYS", "AtlasError",
    "AtlasTrack", "AtlasLayout", "clamp_step", "momoyu_key", "frame_key",
    "parse_atlas_manifest", "sheet_grid", "cell_rect", "union_bbox",
    "frame_layout",
]
