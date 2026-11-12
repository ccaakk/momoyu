# -*- coding: utf-8 -*-
"""petdex.py —— petdex.dev 桌宠库数据层（下载 / 搜索 / 切帧 / 转换）

职责：
    调用 petdex 公开接口搜索桌宠
    -> 下载 spritesheet（8 列网格，v1 9 行 / v2 11 行）
    -> 切出 idle 行前 6 帧，统一缩放到 480x640 透明画布
    -> 生成 WorkTimer 皮肤目录（idle_*.png + pet.json + source/）
    -> 经 pet_skin.load_skin 验证后原子落盘

纯数据层：不 import tkinter；网络/解码失败抛带中文消息的异常。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from PIL import Image, ImageChops

PETDEX_HOST = "petdex.dev"
ASSETS_HOST = "assets.petdex.dev"
SITE_URL = f"https://{PETDEX_HOST}"
SEARCH_URL = f"{SITE_URL}/api/pets/search"
THUMB_URL = f"{SITE_URL}/api/pets"
UA = "WorkTimer/1.0 (desktop pet library)"
TIMEOUT = 20.0
MAX_BYTES = 32 * 1024 * 1024          # 单个 sprite 下载上限
MAX_PIXELS = 20_000_000               # 解码像素上限（防解压炸弹）

ENV_SKINS_DIR = "WORKTIMER_SKINS_DIR"
SKINS_SUBDIR = os.path.join("assets", "pets")
DIR_PREFIX = "petdex-"

# petdex spritesheet 规范：8 列；v1=9 行、v2=11 行；单元格 192x208，允许等比放大
GRID_COLS = 8
ROWS_V1, ROWS_V2 = 9, 11
CELL_W, CELL_H = 192, 208
IDLE_FRAMES = 6                       # idle 行取前 6 格（保留兼容）

# 行顺序与每行帧数（实测固定）：每行一个动作，v2 的第 9/10 行预留、忽略
ROW_ACTIONS = (
    ("idle", 6),
    ("run_right", 8),
    ("run_left", 8),
    ("waving", 4),
    ("jumping", 5),
    ("failed", 8),
    ("waiting", 6),
    ("running", 6),
    ("review", 6),
)
ACTION_STEP_MS = {
    "run_right": 90, "run_left": 90, "running": 90,
    "waving": 150, "jumping": 110, "failed": 160,
    "waiting": 180, "review": 180,
}
DEFAULT_ACTION_STEP_MS = 140

# 目标画布（与 assets/girl 相同）：480x640，脚底基线 y=600
CANVAS_W, CANVAS_H = 480, 640
BASELINE_Y = 600
TOP_GAP = 120                         # 顶部留给气泡的空白（内容最高到 y=120）
CONTENT_MAX_W = 460                   # 左右各留 10px，防宽体出画
MAX_SCALE = 4.0

_KINDS = {"character", "creature", "object"}
_SORTS = {"installed", "popular", "recent", "alpha"}
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_RESERVED = {"con", "prn", "aux", "nul"} | {
    f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


class PetdexError(Exception):
    """桌宠库基础异常（中文消息）。"""


class PetdexNetworkError(PetdexError):
    """网络请求失败。"""


class PetdexFormatError(PetdexError):
    """素材格式 / 网格无法识别。"""


@dataclass(frozen=True)
class PetdexPet:
    slug: str
    display_name: str
    kind: str = ""
    vibes: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    author: str = ""
    installs: int = 0
    sprite_url: str = ""
    zip_url: str = ""
    sprite_version: int = 1
    page_url: str = ""


@dataclass(frozen=True)
class SearchPage:
    pets: tuple[PetdexPet, ...]
    next_cursor: int | None = None
    total: int = 0
    facets: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- 基础工具

def _app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def skins_root(root: str | None = None) -> str:
    """已安装皮肤的根目录（exe 旁 assets/pets；环境变量可覆盖）。"""
    base = root or os.environ.get(ENV_SKINS_DIR) or os.path.join(
        _app_dir(), SKINS_SUBDIR)
    return os.path.abspath(base)


def _check_url(url: str) -> str:
    """只允许 https 且 host 在白名单内，防重定向到任意站点。"""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in (PETDEX_HOST,
                                                           ASSETS_HOST):
        raise PetdexNetworkError(f"不允许的下载地址：{url[:120]}")
    return url


def _http_get(url: str, *, accept: str = "*/*",
              max_bytes: int = MAX_BYTES, timeout: float = TIMEOUT
              ) -> tuple[bytes, str]:
    """带白名单校验的 GET；返回 (body, content_type)。"""
    _check_url(url)
    last_exc: Exception | None = None
    for attempt in (1, 2):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": accept,
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise PetdexNetworkError("下载内容超过大小上限")
                return data, resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 1:
                time.sleep(1.5)      # 被限流时退避一次
                continue
            raise PetdexNetworkError(
                f"请求失败 HTTP {exc.code}：{url[:120]}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt == 1:
                continue
    raise PetdexNetworkError(f"网络请求失败：{last_exc}") from last_exc


# ---------------------------------------------------------------- 搜索 / 缩略图

def _parse_pet(item: dict[str, Any]) -> PetdexPet | None:
    slug = str(item.get("slug") or "").strip()
    sprite = str(item.get("spritesheetPath") or "").strip()
    if not slug or not sprite:
        return None
    sub = item.get("submittedBy") or {}
    metrics = item.get("metrics") or {}
    return PetdexPet(
        slug=slug,
        display_name=str(item.get("displayName") or slug),
        kind=str(item.get("kind") or ""),
        vibes=tuple(str(v) for v in item.get("vibes") or ()),
        tags=tuple(str(t) for t in item.get("tags") or ()),
        author=str(sub.get("name") or "") if isinstance(sub, dict) else "",
        installs=int(metrics.get("installCount") or 0)
        if isinstance(metrics, dict) else 0,
        sprite_url=sprite,
        zip_url=str(item.get("zipUrl") or ""),
        sprite_version=int(item.get("spriteVersionNumber") or 1),
        page_url=f"{SITE_URL}/pets/{slug}",
    )


def search(q: str = "", kinds: tuple[str, ...] = (),
           vibes: tuple[str, ...] = (), sort: str = "installed",
           cursor: int = 0, limit: int = 30) -> SearchPage:
    """搜索 petdex 桌宠；失败抛 PetdexError 子类。"""
    if sort not in _SORTS:
        sort = "installed"
    query = {
        "sort": sort,
        "cursor": str(max(0, int(cursor))),
        "limit": str(max(1, min(60, int(limit)))),
        "includeMeta": "1",
    }
    if q.strip():
        query["q"] = q.strip()
    kinds = tuple(k for k in kinds if k in _KINDS)
    if kinds:
        query["kinds"] = ",".join(kinds)
    if vibes:
        query["vibes"] = ",".join(vibes)
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(query)}"
    body, _ = _http_get(url, accept="application/json")
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError as exc:
        raise PetdexFormatError("接口返回的不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise PetdexFormatError("接口返回格式异常")
    pets = []
    for item in data.get("pets") or ():
        if isinstance(item, dict):
            pet = _parse_pet(item)
            if pet is not None:
                pets.append(pet)
    next_cursor = data.get("nextCursor")
    return SearchPage(
        pets=tuple(pets),
        next_cursor=(int(next_cursor)
                     if isinstance(next_cursor, (int, float)) else None),
        total=int(data.get("total") or 0),
        facets=(data["facets"]
                if isinstance(data.get("facets"), dict) else {}),
    )


def fetch_thumb(slug: str) -> bytes | None:
    """80x80 webp 缩略图；没有缩略图（404 等）返回 None，不阻断列表。"""
    url = f"{THUMB_URL}/{urllib.parse.quote(slug)}/thumb"
    try:
        body, _ = _http_get(url, max_bytes=2 * 1024 * 1024)
        return body
    except PetdexNetworkError:
        return None


# ---------------------------------------------------------------- 已安装管理

def sanitize_skin_name(name: str) -> str | None:
    """目录名清洗：仅 [A-Za-z0-9._-]，拒绝保留名 / 越界写法。"""
    if not name or not isinstance(name, str):
        return None
    name = name.strip()
    if os.sep in name or "/" in name or name in (".", ".."):
        return None
    name = _SLUG_RE.sub("-", name).strip(".-")
    if not name or len(name) > 80:
        return None
    if name.split(".")[0].lower() in _RESERVED:
        return None
    return name


def skin_dir_name(slug: str, root: str | None = None) -> str | None:
    """petdex slug -> petdex-<slug> 目录名；同名不同源时加哈希后缀。"""
    clean = sanitize_skin_name(slug)
    if not clean:
        return None
    name = f"{DIR_PREFIX}{clean}"[:60]
    target = os.path.join(skins_root(root), name)
    if os.path.isdir(target):
        try:
            with open(os.path.join(target, "pet.json"), encoding="utf-8") as f:
                src = (json.load(f) or {}).get("source") or {}
            same = (src.get("provider") == "petdex"
                    and src.get("slug") == slug)
        except (OSError, ValueError):
            same = False
        if not same:
            digest = hashlib.sha1(slug.encode("utf-8")).hexdigest()[:4]
            name = f"{name[:55]}-{digest}"
    return name


def _installed_info(skin_dir: str) -> dict[str, Any]:
    """读取一个皮肤目录的展示信息（损坏时带 error 不崩溃）。"""
    info: dict[str, Any] = {"path": skin_dir, "error": ""}
    try:
        with open(os.path.join(skin_dir, "pet.json"), encoding="utf-8") as f:
            man = json.load(f) or {}
        info["id"] = os.path.basename(skin_dir)
        info["display_name"] = str(man.get("display_name") or info["id"])
        thumb = os.path.join(skin_dir, "thumb.png")
        info["thumb"] = thumb if os.path.isfile(thumb) else ""
        src = man.get("source") or {}
        info["author"] = str(src.get("author") or "")
        info["kind"] = str(src.get("kind") or "")
        info["page"] = str(src.get("page") or "")
    except (OSError, ValueError) as exc:
        info["id"] = os.path.basename(skin_dir)
        info["display_name"] = info["id"]
        info["thumb"] = ""
        info["author"] = ""
        info["kind"] = ""
        info["page"] = ""
        info["error"] = str(exc)
    return info


def list_installed(root: str | None = None) -> list[dict[str, Any]]:
    """列出已安装皮肤目录（按名称排序）。"""
    base = skins_root(root)
    if not os.path.isdir(base):
        return []
    out = []
    for name in sorted(os.listdir(base)):
        path = os.path.join(base, name)
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, "pet.json")):
            out.append(_installed_info(path))
    return out


def uninstall(skin_id: str, root: str | None = None) -> None:
    """删除已安装皮肤；仅允许删 assets/pets 内、provider=petdex 的目录。"""
    clean = sanitize_skin_name(skin_id)
    if not clean:
        raise PetdexError(f"非法的皮肤目录名：{skin_id}")
    base = skins_root(root)
    target = os.path.realpath(os.path.join(base, clean))
    if os.path.commonpath([base, target]) != base:
        raise PetdexError("皮肤目录越界，拒绝删除")
    if not os.path.isdir(target):
        return
    try:
        with open(os.path.join(target, "pet.json"), encoding="utf-8") as f:
            provider = ((json.load(f) or {}).get("source") or {}).get("provider")
    except (OSError, ValueError):
        provider = None
    if provider != "petdex":
        raise PetdexError("只能删除从 petdex 安装的皮肤")
    shutil.rmtree(target)


# ---------------------------------------------------------------- 网格 / 转换

@dataclass(frozen=True)
class GridSpec:
    rows: int
    cell_w: int
    cell_h: int


def detect_grid(width: int, height: int) -> GridSpec:
    """按实际尺寸判断 8x9 / 8x11 网格；单元格比例必须接近 192:208。"""
    if width <= 0 or height <= 0:
        raise PetdexFormatError(f"素材尺寸非法：{width}x{height}")
    for rows in (ROWS_V1, ROWS_V2):
        if width % GRID_COLS or height % rows:
            continue
        cw, ch = width // GRID_COLS, height // rows
        if cw < 32 or ch < 32:
            continue
        if abs(ch / cw - CELL_H / CELL_W) <= 0.02 * (CELL_H / CELL_W):
            return GridSpec(rows=rows, cell_w=cw, cell_h=ch)
    raise PetdexFormatError(
        f"无法识别的 spritesheet 尺寸 {width}x{height}（应为 8 列网格）")


def _clean_magic_pixels(img: Image.Image) -> int:
    """把可见的 #010203（tk 透明色键）像素改成纯黑，避免桌宠出现小洞。

    用 PIL 向量化实现：动作帧最多 57 张，逐像素 Python 循环会慢一个数量级。
    """
    if img.mode != "RGBA":
        return 0
    rgb = img.convert("RGB")
    alpha = img.getchannel("A")
    magic = Image.new("RGB", img.size, (1, 2, 3))
    same = ImageChops.difference(rgb, magic).convert("L").point(
        lambda v: 255 if v == 0 else 0)
    mask = ImageChops.multiply(same, alpha.point(lambda v: 255 if v > 0 else 0))
    fixed = mask.histogram()[255]
    if fixed:
        rgb.paste((0, 0, 0), mask=mask)
        img.paste(Image.merge("RGBA", (*rgb.split(), alpha)))
    return fixed


def _crop_action_cells(
        sheet: Image.Image, grid: GridSpec,
) -> dict[str, list[tuple[int, Image.Image]]]:
    """按 ROW_ACTIONS 切出所有动作行；返回 {action: [(原始列号, cell)]}。

    全透明的整行省略；行内空列跳过但保留后续格子的原始列号，
    方便动作帧命名稳定（<action>_<col>）。idle 行全空视为素材损坏。
    """
    groups: dict[str, list[tuple[int, Image.Image]]] = {}
    for row, (name, count) in enumerate(ROW_ACTIONS):
        if row >= grid.rows:
            break
        cells: list[tuple[int, Image.Image]] = []
        for col in range(min(count, GRID_COLS)):
            box = (col * grid.cell_w, row * grid.cell_h,
                   (col + 1) * grid.cell_w, (row + 1) * grid.cell_h)
            cell = sheet.crop(box)
            if cell.getbbox() is None:
                continue
            cells.append((col, cell))
        if cells:
            groups[name] = cells
    if not groups.get("idle"):
        raise PetdexFormatError("idle 行全是空帧，素材可能损坏")
    return groups


def _union_bbox(cells: list[Image.Image]) -> tuple[int, int, int, int]:
    """全部非空帧的内容并集 bbox（格内坐标）；用于统一缩放 / 居中 / 脚底对齐。"""
    left = top = 1 << 30
    right = bottom = 0
    for cell in cells:
        bb = cell.getbbox()
        if not bb:
            continue
        left, top = min(left, bb[0]), min(top, bb[1])
        right, bottom = max(right, bb[2]), max(bottom, bb[3])
    if right <= left or bottom <= top:
        raise PetdexFormatError("素材没有可见内容")
    return left, top, right, bottom


def _head_box(content: tuple[int, int, int, int]) -> list[int]:
    """内容框（480x640 画布坐标）-> 窗口(240x320) head_box。"""
    left, top, right, bottom = content
    w, h = (right - left) / 2, (bottom - top) / 2   # 画布 -> 窗口 = /2
    x0, y0 = left / 2, top / 2
    box = [max(2, round(x0 + 0.06 * w)),
           max(2, round(y0 + 0.02 * h)),
           min(238, round(x0 + w - 0.06 * w)),
           min(318, round(y0 + 0.50 * h))]
    if box[2] - box[0] < 24:                        # 太窄：居中撑到 24px
        mid = (box[0] + box[2]) // 2
        box[0], box[2] = max(2, mid - 12), min(238, mid + 12)
    if box[3] - box[1] < 24:
        box[3] = min(318, box[1] + 24)
    return box


def _build_manifest(pet: PetdexPet,
                    actions: dict[str, list[str]],
                    content: tuple[int, int, int, int]) -> dict[str, Any]:
    """生成 WorkTimer pet.json；head_box / mouth_point 由 idle 内容框推算。"""
    head = _head_box(content)
    mouth = [(head[0] + head[2]) // 2,
             max(8, min(312, round(head[3] - 0.12 * (head[3] - head[1]))))]
    idle_keys = list(actions.get("idle", ()))
    action_groups = {name: list(keys) for name, keys in actions.items()
                     if name != "idle"}
    all_keys = [key for keys in actions.values() for key in keys]
    return {
        "schema": 1,
        "id": pet.slug,
        "display_name": pet.display_name,
        "window": {"w": 240, "h": 320},
        "canvas": {"w": CANVAS_W, "h": CANVAS_H, "baseline_y": BASELINE_Y,
                   "center_x": CANVAS_W // 2, "align": "canvas"},
        "scale": 1.0,
        "anchor": {"bottom_y": 300},
        "head_box": head,
        "mouth_point": mouth,
        "bubble": {"top": 6, "pad": 14, "max_width": 196},
        "safe_margin": {"top": 28, "bottom": 4, "left": 8, "right": 8},
        "motion": {
            "idle_step_ms": 183,
            "action_step_ms": DEFAULT_ACTION_STEP_MS,
            "breath_sy": 1.012,
            "bob_px": 0,
            "press": {"squash1": [1.02, 0.97], "squash2": [1.03, 0.94],
                      "rebound": [0.99, 1.02]},
            "jump": {"stretch": [0.99, 1.03], "lift_px": 16,
                     "land": [1.015, 0.975]},
        },
        "outline": {"color": "#0B1B2E", "threshold": 130, "grow": 1},
        "fx": {"kind": "hearts", "count": [2, 4],
               "colors": ["#FF9DB3", "#FFD1DC", "#B9E6FF"]},
        "frames": {key: f"{key}.png" for key in all_keys},
        "idle_cycle": idle_keys,
        "actions": action_groups,
        "action_steps_ms": {
            name: ACTION_STEP_MS.get(name, DEFAULT_ACTION_STEP_MS)
            for name in action_groups
        },
        "mini": "mini.png",
        "source": {
            "provider": "petdex",
            "slug": pet.slug,
            "page": pet.page_url,
            "author": pet.author,
            "kind": pet.kind,
        },
    }


def convert_sheet(sheet: Image.Image, pet: PetdexPet, out_dir: str,
                  thumb_bytes: bytes | None = None) -> list[str]:
    """spritesheet -> 皮肤目录（全部动作 PNG + mini + pet.json）。

    所有动作行共用同一个并集 bbox、缩放和偏移，保证：
      - 帧间相对位移保留（跑步/跳跃不会抖）；
      - 素材不会被画布裁掉。
    不在这里 flatten / 描边——pet_skin 会在最终 240x320 分辨率统一处理。
    返回按行顺序保存的全部帧名。
    """
    grid = detect_grid(*sheet.size)
    groups = _crop_action_cells(sheet, grid)
    all_cells = [cell for cells in groups.values() for _, cell in cells]
    left, top, right, bottom = _union_bbox(all_cells)

    uw, uh = right - left, bottom - top
    scale = min((BASELINE_Y - TOP_GAP) / uh,   # 顶部留 120px 给气泡
                CONTENT_MAX_W / uw, MAX_SCALE)
    # 所有帧共用同一变换：内容居中、并集底边压在基线上，保留帧间相对位移
    ox = round(CANVAS_W / 2 - (left + right) / 2 * scale)
    oy = round(BASELINE_Y - bottom * scale)

    os.makedirs(out_dir, exist_ok=True)
    saved: dict[str, list[str]] = {}
    first_idle: Image.Image | None = None
    saved_keys: list[str] = []
    for name, cells in groups.items():
        keys: list[str] = []
        for col, cell in cells:
            scaled = cell.resize((max(1, round(cell.width * scale)),
                                  max(1, round(cell.height * scale))),
                                 Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            # paste 会自动裁剪越界部分；alpha_composite 会因越界直接报错
            canvas.paste(scaled, (ox, oy), scaled)
            _clean_magic_pixels(canvas)
            key = f"{name}_{col}"
            canvas.save(os.path.join(out_dir, f"{key}.png"))
            keys.append(key)
            saved_keys.append(key)
            if name == "idle" and first_idle is None:
                first_idle = canvas
        saved[name] = keys

    # head_box 只按 idle 帧算，避免 run 的宽体把头部区域拉宽
    idle_box = _union_bbox([cell for _, cell in groups["idle"]])
    content = (ox + idle_box[0] * scale, oy + idle_box[1] * scale,
               ox + idle_box[2] * scale, oy + idle_box[3] * scale)
    manifest = _build_manifest(pet, saved, content)

    # mini 图标素材：头肩区域（窗口 head_box -> 画布 = x2）
    hx1, hy1, hx2, hy2 = [v * 2 for v in manifest["head_box"]]
    crop = first_idle.crop((hx1, hy1, hx2, hy2))
    bbox = crop.getbbox()
    (crop.crop(bbox) if bbox else crop).save(os.path.join(out_dir, "mini.png"))

    with open(os.path.join(out_dir, "pet.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    if thumb_bytes:
        try:
            Image.open(io.BytesIO(thumb_bytes)).convert("RGBA").save(
                os.path.join(out_dir, "thumb.png"))
        except (OSError, ValueError):
            pass
    return saved_keys


# ---------------------------------------------------------------- 安装 / 升级

def _replace_dir(tmp: str, target: str) -> None:
    """用 tmp 替换 target；Windows 下先移走旧目录，失败回滚。"""
    base = os.path.dirname(target)
    backup: str | None = None
    if os.path.isdir(target):
        backup = tempfile.mkdtemp(prefix=".backup-", dir=base)
        os.rmdir(backup)
        os.replace(target, backup)
    try:
        os.replace(tmp, target)
    except OSError as exc:
        if backup and not os.path.isdir(target):
            os.replace(backup, target)
        raise PetdexError(f"写入皮肤目录失败：{exc}") from exc
    if backup:
        shutil.rmtree(backup, ignore_errors=True)


def _pet_from_meta(meta: dict[str, Any], source: dict[str, Any],
                   fallback_name: str) -> PetdexPet:
    """从 source/petdex_meta.json + 旧清单的 source 字段重建 PetdexPet。"""
    try:
        installs = int(meta.get("installs") or 0)
    except (TypeError, ValueError):
        installs = 0
    return PetdexPet(
        slug=str(meta.get("slug") or source.get("slug") or fallback_name),
        display_name=str(meta.get("display_name") or fallback_name),
        kind=str(meta.get("kind") or source.get("kind") or ""),
        vibes=tuple(str(v) for v in (meta.get("vibes") or ())),
        tags=tuple(str(v) for v in (meta.get("tags") or ())),
        author=str(meta.get("author") or source.get("author") or ""),
        installs=installs,
        sprite_url=str(meta.get("fetched_from") or ""),
        page_url=str(meta.get("page") or source.get("page") or ""),
    )


_UPGRADE_TRIED: set[str] = set()
_UPGRADE_LOCK = threading.Lock()


def _inside(root: str, path: str) -> bool:
    try:
        root_real = os.path.realpath(root)
        path_real = os.path.realpath(path)
        if os.path.normcase(root_real) == os.path.normcase(path_real):
            return False
        return os.path.normcase(os.path.commonpath(
            [root_real, path_real])) == os.path.normcase(root_real)
    except ValueError:
        return False


def _upgrade_installed(real_dir: str) -> bool:
    manifest_path = os.path.join(real_dir, "pet.json")
    try:
        with open(manifest_path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(old, dict) or old.get("actions"):
        return False
    source = old.get("source") or {}
    if not isinstance(source, dict) or source.get("provider") != "petdex":
        return False

    sprite = None
    for filename in ("sprite.webp", "sprite.png"):
        candidate = os.path.join(real_dir, "source", filename)
        if os.path.isfile(candidate):
            sprite = candidate
            break
    if not sprite:
        return False

    meta: dict[str, Any] = {}
    meta_path = os.path.join(real_dir, "source", "petdex_meta.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                meta = loaded
        except (OSError, ValueError):
            pass

    pet = _pet_from_meta(meta, source, os.path.basename(real_dir))
    tmp = tempfile.mkdtemp(prefix=".upgrade-", dir=os.path.dirname(real_dir))
    try:
        try:
            with Image.open(sprite) as img:
                img.load()
                if img.width * img.height > MAX_PIXELS:
                    return False
                sheet = img.convert("RGBA")
        except Exception:
            return False
        if sheet.getchannel("A").getextrema()[0] > 250:
            return False

        convert_sheet(sheet, pet, tmp)

        # 保留原始 spritesheet / 元数据和缩略图
        src_out = os.path.join(tmp, "source")
        os.makedirs(src_out, exist_ok=True)
        for filename in os.listdir(os.path.join(real_dir, "source")):
            shutil.copy2(os.path.join(real_dir, "source", filename),
                         os.path.join(src_out, filename))
        thumb = os.path.join(real_dir, "thumb.png")
        if os.path.isfile(thumb):
            shutil.copy2(thumb, os.path.join(tmp, "thumb.png"))

        # 合并旧 source 字段（保留 fetched_from 等未知键）
        new_manifest_path = os.path.join(tmp, "pet.json")
        with open(new_manifest_path, encoding="utf-8") as f:
            new_manifest = json.load(f)
        new_manifest["source"] = {**source,
                                  **(new_manifest.get("source") or {})}
        with open(new_manifest_path, "w", encoding="utf-8") as f:
            json.dump(new_manifest, f, ensure_ascii=False, indent=2)

        import pet_skin
        pet_skin.load_skin(tmp)
        _replace_dir(tmp, real_dir)
        tmp = ""
        return True
    finally:
        if tmp and os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)


def upgrade_installed(skin_dir: str | None, *,
                      root: str | None = None) -> bool:
    """用本地 source/ 精灵图给旧 petdex 皮肤补全 actions（不联网）。

    只在皮肤确实由 petdex 安装、且清单还没有 actions 时执行。
    返回 True = 已升级；False = 不适用 / 失败 / 本次已尝试过。
    永不抛异常，失败时原皮肤保持不变。
    """
    if not skin_dir or not os.path.isdir(skin_dir):
        return False
    real_dir = os.path.realpath(skin_dir)
    if not _inside(skins_root(root), real_dir):
        return False
    with _UPGRADE_LOCK:
        if real_dir in _UPGRADE_TRIED:
            return False
        _UPGRADE_TRIED.add(real_dir)
    try:
        return _upgrade_installed(real_dir)
    except Exception:
        return False


def install(pet: PetdexPet, root: str | None = None,
            thumb_bytes: bytes | None = None,
            progress: Callable[[str], None] | None = None
            ) -> tuple[str, str]:
    """下载 sprite 并转换安装；返回 (目录名, 显示名)。任何失败不留半成品。"""
    import pet_skin

    def say(msg: str) -> None:
        if progress:
            progress(msg)

    if not pet.sprite_url:
        raise PetdexFormatError(f"{pet.display_name} 没有可下载的素材")
    name = skin_dir_name(pet.slug, root)
    if not name:
        raise PetdexFormatError(f"无法使用的名字：{pet.slug}")
    base = skins_root(root)
    os.makedirs(base, exist_ok=True)
    target = os.path.join(base, name)

    tmp = tempfile.mkdtemp(prefix=".install-", dir=base)
    try:
        say("下载素材…")
        data, _ = _http_get(pet.sprite_url)
        ext = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "webp"
        src_dir = os.path.join(tmp, "source")
        os.makedirs(src_dir)
        with open(os.path.join(src_dir, f"sprite.{ext}"), "wb") as f:
            f.write(data)
        with open(os.path.join(src_dir, "petdex_meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump({
                "slug": pet.slug,
                "display_name": pet.display_name,
                "kind": pet.kind,
                "vibes": list(pet.vibes),
                "tags": list(pet.tags),
                "author": pet.author,
                "installs": pet.installs,
                "page": pet.page_url,
                "fetched_from": pet.sprite_url,
            }, f, ensure_ascii=False, indent=2)

        say("识别网格…")
        try:
            sheet = Image.open(io.BytesIO(data))
            sheet.load()
            if sheet.width * sheet.height > MAX_PIXELS:
                raise PetdexFormatError("素材像素数超过上限")
            sheet = sheet.convert("RGBA")
        except PetdexError:
            raise
        except Exception as exc:
            raise PetdexFormatError(f"素材解码失败：{exc}") from exc
        if sheet.getchannel("A").getextrema()[0] > 250:
            raise PetdexFormatError("素材没有透明背景，无法适配")

        say("转换动画帧…")
        convert_sheet(sheet, pet, tmp, thumb_bytes=thumb_bytes)

        say("校验皮肤…")
        try:
            pet_skin.load_skin(tmp)
        except Exception as exc:
            raise PetdexFormatError(f"转换结果未通过校验：{exc}") from exc

        _replace_dir(tmp, target)
        tmp = None
        return name, pet.display_name
    finally:
        if tmp and os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)


__all__ = [
    "PetdexError", "PetdexNetworkError", "PetdexFormatError",
    "PetdexPet", "SearchPage", "GridSpec",
    "search", "fetch_thumb", "install", "uninstall", "upgrade_installed",
    "list_installed", "skins_root", "skin_dir_name", "sanitize_skin_name",
    "detect_grid", "convert_sheet",
    "ROW_ACTIONS", "ACTION_STEP_MS", "DEFAULT_ACTION_STEP_MS",
]
