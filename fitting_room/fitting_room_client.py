# -*- coding: utf-8 -*-
"""fitting_room_client.py —— 试衣间桌宠皮肤客户端（纯标准库，无 Tk）

职责：
    读取配置里的 server_url / 个人令牌（支持环境变量覆盖）
    -> 只通过 HTTPS 访问自己填写的试衣间服务器（本机 127.0.0.1 调试例外）
    -> Authorization: Bearer 个人令牌，拒绝跨源重定向，不保存 Cookie / 密码
    -> 拉取皮肤列表、下载皮肤包 bundle.zip
    -> 校验 zip 成员与 pet_skin.load_skin，原子落盘到 assets/pets/fitting-<id>/

不导入 tkinter，也不在导入时发起任何网络请求。所有失败都转换为
FittingRoomError（中文提示），由界面层决定如何展示。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable

import fitting_room.fitting_room_meta as fitting_room_meta  # 皮肤安装元数据（纯标准库）

DEFAULT_BASE_URL = "http://127.0.0.1:8080"
ENV_BASE_URL = "WORKTIMER_FITTING_BASE_URL"
ENV_TOKEN = "WORKTIMER_FITTING_TOKEN"
UA = "WorkTimer/1.0 (fitting-room pet client)"
TIMEOUT = 300.0
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_BUNDLE_BYTES = 32 * 1024 * 1024
MAX_MEMBER_BYTES = 32 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 64 * 1024 * 1024   # 解压后总大小上限
DIR_PREFIX = "fitting-"
_LOCAL_HTTP_HOSTS = {"127.0.0.1", "localhost", "::1"}
_SKIN_ID_RE = re.compile(r"^pet-[a-z0-9-]{1,40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ACTION_LABELS = {
    "idle": "待机",
    "waving": "挥手",
    "jumping": "跳跃",
    "click": "点击",
    "waiting": "等待",
    "run_left": "向左跑",
    "run_right": "向右跑",
    "running-left": "向左跑",
    "running-right": "向右跑",
    "review": "张望",
    "failed": "沮丧",
    "running": "忙碌",
}
_EXPRESSION_LABELS = {
    "smile": "微笑",
    "surprised": "惊讶",
    "happy": "开心",
    "wink": "眨眼",
}

DEFAULT_FITTING_CONFIG: dict[str, Any] = {
    "base_url": DEFAULT_BASE_URL,
    "token": "",
}


class FittingRoomError(Exception):
    """试衣间桌宠基础异常（中文消息）。"""


class FittingRoomNetworkError(FittingRoomError):
    """网络请求 / 服务端错误。"""


class FittingRoomFormatError(FittingRoomError):
    """返回内容或皮肤包格式错误。"""


def clean_fitting_config(raw: Any) -> dict[str, Any]:
    """把（可能缺省/手改的）配置整理成 {base_url, token}。"""
    cfg = dict(DEFAULT_FITTING_CONFIG)
    if not isinstance(raw, dict):
        return cfg
    if "base_url" in raw:
        base = raw.get("base_url")
        if isinstance(base, str):
            cfg["base_url"] = base.strip().rstrip("/")
    token = raw.get("token")
    if isinstance(token, str):
        cfg["token"] = token.strip()
    return cfg


def effective_config(raw: Any) -> dict[str, Any]:
    """配置 + 环境变量覆盖：方便桌面快捷方式/脚本注入，不必把令牌写进文件。"""
    cfg = clean_fitting_config(raw)
    env_base = os.environ.get(ENV_BASE_URL)
    if env_base and env_base.strip():
        cfg["base_url"] = env_base.strip().rstrip("/")
    env_token = os.environ.get(ENV_TOKEN)
    if env_token and env_token.strip():
        cfg["token"] = env_token.strip()
    return cfg


def validate_base_url(url: Any) -> str:
    """校验并规范化试衣间服务器地址；只允许 https（本机 http 调试例外）。"""
    text = str(url or "").strip().rstrip("/")
    if not text:
        raise FittingRoomError("请先填写试衣间服务器地址。")
    try:
        parts = urllib.parse.urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError as exc:
        raise FittingRoomError("试衣间服务器地址格式不正确。") from exc
    if not host or parts.username or parts.password:
        raise FittingRoomError("试衣间服务器地址格式不正确。")
    scheme = parts.scheme.lower()
    if scheme != "https" and not (scheme == "http" and host in _LOCAL_HTTP_HOSTS):
        raise FittingRoomError(
            "试衣间服务器地址必须是 https:// 开头"
            "（仅本机 127.0.0.1 / localhost 允许 http 调试）。")
    if parts.query or parts.fragment:
        raise FittingRoomError("试衣间服务器地址不要带 ? 参数或 # 片段。")
    path = parts.path.rstrip("/")
    netloc = parts.netloc
    return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))


def pet_page_url(cfg: Any) -> str:
    """浏览器打开的桌宠页地址：${base}/#/pet。"""
    base = validate_base_url(clean_fitting_config(cfg).get("base_url"))
    return f"{base}/#/pet"


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is None:
        port = 443 if parts.scheme.lower() == "https" else 80
    return (parts.scheme.lower(), (parts.hostname or "").lower(), port)


def _same_origin(a: str, b: str) -> bool:
    return _origin(a) == _origin(b)


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    """只允许同源重定向，避免把 Authorization 个人令牌带到其他站点。"""

    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _same_origin(req.full_url, newurl):
            raise FittingRoomError(
                "服务器返回了跨源跳转，已拒绝（不会把个人令牌发送到其他站点）。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_error(exc: urllib.error.HTTPError) -> FittingRoomError:
    detail = ""
    try:
        body = exc.read(4096)
        parsed = json.loads(body.decode("utf-8"))
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
            detail = parsed["error"].strip()
    except Exception:  # noqa: BLE001 - 错误体可能不是 JSON
        detail = ""
    if exc.code == 401:
        return FittingRoomError(
            "个人令牌无效或已撤销：请到网页「桌宠」页 →「接入信息」重新生成令牌。")
    if exc.code == 403:
        return FittingRoomError(detail or "个人令牌无权访问这个接口。")
    if exc.code == 404:
        return FittingRoomError(detail or "这个桌宠皮肤不存在或还没生成完成。")
    if exc.code == 429:
        return FittingRoomNetworkError("请求过于频繁，请稍后再试。")
    msg = f"试衣间返回 HTTP {exc.code}"
    if detail:
        msg += f"：{detail}"
    return FittingRoomNetworkError(msg)


def _reason(exc: Exception | None) -> str:
    if exc is None:
        return "未知错误"
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        text = str(reason)
    else:
        text = str(exc)
    text = text.replace("\n", " ").strip()
    return (text[:120] or exc.__class__.__name__)


def _request(cfg: dict[str, Any], path: str, *, accept: str = "application/json",
             max_bytes: int = MAX_JSON_BYTES,
             timeout: float = TIMEOUT) -> bytes:
    """带 Bearer 令牌的 GET；拒绝跨源跳转，带有限重试与大小上限。"""
    base = validate_base_url(cfg.get("base_url"))
    token = str(cfg.get("token") or "").strip()
    if not token:
        raise FittingRoomError(
            "请先在设置里填写试衣间个人令牌"
            "（网页「桌宠」页 →「接入信息」生成）。")
    if not path.startswith("/api/pet/"):
        raise FittingRoomError("不允许访问桌宠以外的接口。")
    url = f"{base}{path}"
    last_exc: Exception | None = None
    for attempt in (1, 2):
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}",
            "Accept": accept,
            "User-Agent": UA,
        })
        opener = urllib.request.build_opener(_SameOriginRedirect())
        try:
            with opener.open(req, timeout=timeout) as resp:
                if not _same_origin(url, resp.geturl()):
                    raise FittingRoomError(
                        "服务器返回了跨源跳转，已拒绝。")
                data = resp.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise FittingRoomFormatError("试衣间返回内容超过大小上限。")
                return data
        except FittingRoomError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 1:
                time.sleep(1.5)
                continue
            raise _http_error(exc) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_exc = exc
            if attempt == 1:
                time.sleep(0.4)
                continue
    raise FittingRoomNetworkError(f"连接试衣间服务器失败：{_reason(last_exc)}")


def _get_json(cfg: dict[str, Any], path: str) -> dict[str, Any]:
    data = _request(cfg, path, accept="application/json",
                    max_bytes=MAX_JSON_BYTES)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise FittingRoomFormatError("试衣间返回的不是合法 JSON。") from exc
    if not isinstance(parsed, dict):
        raise FittingRoomFormatError("试衣间返回格式异常。")
    return parsed


@dataclass(frozen=True)
class SkinSummary:
    id: str
    display_name: str
    status: str
    created_at: str = ""
    updated_at: str = ""
    slot_label: str = ""
    idle_cycle: tuple[str, ...] = ()
    actions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    action_steps_ms: dict[str, int] = field(default_factory=dict)
    bundle_bytes: int = 0
    bundle_sha256: str = ""
    error: str = ""
    bundle_path: str = ""
    source_path: str = ""
    preview_path: str = ""
    render_kind: str = ""
    render_actions: tuple[str, ...] = ()
    expressions: tuple[str, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    def action_summary(self) -> str:
        if self.render_kind == "rig":
            parts = ["2.5D 骨骼"]
            names = [n for n in self.render_actions if n != "idle"]
            if names:
                parts.append("动作 " + "/".join(
                    _ACTION_LABELS.get(n, n) for n in names))
            if self.expressions:
                parts.append("表情 " + "/".join(
                    _EXPRESSION_LABELS.get(n, n) for n in self.expressions))
            return " · ".join(parts)
        if self.render_kind == "atlas":
            parts = ["动作图集（8×9）"]
            names = [n for n in self.render_actions if n != "idle"]
            if names:
                parts.append("动作 " + "/".join(
                    _ACTION_LABELS.get(n, n) for n in names))
            return " · ".join(parts)
        parts: list[str] = []
        if self.idle_cycle:
            parts.append(f"待机 {len(self.idle_cycle)} 帧")
        for name, keys in self.actions.items():
            parts.append(
                f"{_ACTION_LABELS.get(name, name)} {len(keys)} 帧")
        return " · ".join(parts)


def _parse_preview_path(item: dict[str, Any], skin_id: str) -> str:
    """只接受服务端为本皮肤给出的预览路径，拒绝任意地址。"""
    raw = item.get("previewUrl")
    if isinstance(raw, str) and raw == f"/api/pet/skins/{skin_id}/preview":
        return raw
    return ""


def _parse_skin(item: Any) -> SkinSummary | None:
    if not isinstance(item, dict):
        return None
    skin_id = str(item.get("id") or "").strip()
    if not skin_id:
        return None
    idle = item.get("idleCycle")
    idle_cycle = tuple(str(k) for k in idle) if isinstance(idle, list) else ()
    actions_raw = item.get("actions")
    actions: dict[str, tuple[str, ...]] = {}
    if isinstance(actions_raw, dict):
        for name, keys in actions_raw.items():
            if isinstance(name, str) and isinstance(keys, list):
                actions[name] = tuple(str(k) for k in keys)
    steps_raw = item.get("actionStepsMs")
    steps: dict[str, int] = {}
    if isinstance(steps_raw, dict):
        for name, value in steps_raw.items():
            if isinstance(name, str) and isinstance(value, (int, float)):
                steps[name] = int(value)
    try:
        bundle_bytes = int(item.get("bundleBytes") or 0)
    except (TypeError, ValueError):
        bundle_bytes = 0
    sha_raw = item.get("bundleSha256")
    bundle_sha256 = sha_raw.strip().lower() if isinstance(sha_raw, str) else ""
    if not _SHA256_RE.match(bundle_sha256):
        bundle_sha256 = ""
    render = item.get("render")
    render_kind = ""
    render_actions: tuple[str, ...] = ()
    expressions: tuple[str, ...] = ()
    if isinstance(render, dict) and render.get("kind") in ("rig", "atlas"):
        render_kind = str(render.get("kind"))
        acts = render.get("actions")
        if isinstance(acts, list):
            render_actions = tuple(str(a) for a in acts if isinstance(a, str) and a)
        exprs = render.get("expressions")
        if isinstance(exprs, list):
            expressions = tuple(str(e) for e in exprs if isinstance(e, str) and e)
    return SkinSummary(
        id=skin_id,
        display_name=str(item.get("displayName") or skin_id),
        status=str(item.get("status") or ""),
        created_at=str(item.get("createdAt") or ""),
        updated_at=str(item.get("updatedAt") or ""),
        slot_label=str(item.get("slotLabel") or ""),
        idle_cycle=idle_cycle,
        actions=actions,
        action_steps_ms=steps,
        bundle_bytes=max(0, bundle_bytes),
        bundle_sha256=bundle_sha256,
        error=str(item.get("error") or ""),
        bundle_path=str(item.get("bundleUrl") or ""),
        source_path=str(item.get("sourceUrl") or ""),
        preview_path=_parse_preview_path(item, skin_id),
        render_kind=render_kind,
        render_actions=render_actions,
        expressions=expressions,
        raw=dict(item),
    )


def list_skins(cfg: Any) -> list[SkinSummary]:
    """当前账号的桌宠皮肤列表（只读，不产生生图/AI 费用）。"""
    data = _get_json(effective_config(cfg), "/api/pet/skins")
    items = data.get("skins")
    if not isinstance(items, list):
        raise FittingRoomFormatError("试衣间返回的皮肤列表格式异常。")
    out: list[SkinSummary] = []
    for item in items:
        skin = _parse_skin(item)
        if skin is not None:
            out.append(skin)
    return out


def get_skin(cfg: Any, skin_id: str) -> SkinSummary:
    """单个皮肤状态 / 详情。"""
    if not isinstance(skin_id, str) or not _SKIN_ID_RE.match(skin_id):
        raise FittingRoomFormatError("皮肤 id 非法。")
    safe_id = urllib.parse.quote(skin_id, safe="")
    data = _get_json(effective_config(cfg),
                     f"/api/pet/skins/{safe_id}")
    skin = _parse_skin(data.get("skin"))
    if skin is None:
        raise FittingRoomFormatError("试衣间返回的皮肤详情格式异常。")
    return skin


def test_connection(cfg: Any) -> int:
    """测试连接：只拉皮肤列表验证地址和令牌；返回皮肤数量。"""
    return len(list_skins(cfg))


def download_bundle(cfg: Any, skin_id: str) -> bytes:
    """下载 bundle.zip（Authorization 鉴权，不需要公开链接）。"""
    if not isinstance(skin_id, str) or not _SKIN_ID_RE.match(skin_id):
        raise FittingRoomFormatError("皮肤 id 非法。")
    safe_id = urllib.parse.quote(skin_id, safe="")
    data = _request(effective_config(cfg),
                    f"/api/pet/skins/{safe_id}/bundle",
                    accept="application/zip", max_bytes=MAX_BUNDLE_BYTES)
    if not data.startswith(b"PK"):
        raise FittingRoomFormatError("下载的皮肤包不是 zip 文件。")
    return data


def skins_root(root: str | None = None) -> str:
    """已安装皮肤根目录（assets/pets；环境变量/测试可覆盖）。"""
    import pet.pet_skin as pet_skin
    if root:
        return os.path.abspath(root)
    return pet_skin.skins_root()


def _safe_member_name(name: str) -> str | None:
    """校验 zip 成员名：只允许单层文件名，拒绝绝对路径 / `..` / 反斜杠穿越。"""
    if not isinstance(name, str) or not name:
        return None
    norm = name.replace("\\", "/")
    if norm.endswith("/"):
        return None
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return None
    parts = [p for p in norm.split("/") if p]
    if len(parts) != 1:
        return None
    part = parts[0]
    if part in (".", ".."):
        return None
    return part


def skin_dir_name(skin_id: str, root: str | None = None) -> str | None:
    """试衣间皮肤 id -> fitting-<id> 目录名；同名不同源时加哈希后缀。"""
    import pet.pet_skin as pet_skin
    clean = pet_skin.sanitize_skin_name(skin_id)
    if not clean or not _SKIN_ID_RE.match(clean):
        return None
    name = f"{DIR_PREFIX}{clean}"[:60]
    target = os.path.join(skins_root(root), name)
    if os.path.isdir(target):
        try:
            with open(os.path.join(target, "pet.json"),
                      encoding="utf-8") as f:
                src = (json.load(f) or {}).get("source") or {}
            same = (src.get("provider") == "fitting-room"
                    and src.get("slug") == clean)
        except (OSError, ValueError):
            same = False
        if not same:
            digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:4]
            name = f"{name[:55]}-{digest}"
    return name


def _replace_dir(tmp: str, target: str) -> None:
    """用 tmp 原子替换 target；Windows 下先移走旧目录，失败回滚。"""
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
        raise FittingRoomError(f"写入皮肤目录失败：{exc}") from exc
    if backup:
        shutil.rmtree(backup, ignore_errors=True)


def _now_iso() -> str:
    """UTC ISO 时间戳（安装元数据用）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _verify_bundle_digest(bundle: bytes, expected_sha256: Any,
                          expected_bytes: Any) -> str:
    """校验下载包大小与 sha256（均可选）；返回实际 sha256。"""
    if expected_bytes is not None:
        try:
            want = int(expected_bytes)
        except (TypeError, ValueError):
            want = 0
        if want > 0 and len(bundle) != want:
            raise FittingRoomFormatError(
                f"皮肤包大小与服务器记录不一致（{len(bundle)} != {want}）。")
    digest = hashlib.sha256(bundle).hexdigest()
    if expected_sha256 is not None:
        want_sha = (expected_sha256.strip().lower()
                    if isinstance(expected_sha256, str) else "")
        if not _SHA256_RE.match(want_sha):
            raise FittingRoomFormatError("皮肤包校验和格式非法。")
        if digest != want_sha:
            raise FittingRoomFormatError("皮肤包校验和不匹配，请重新下载。")
    return digest


def _collect_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """收集 zip 成员：只允许扁平文件名，拒绝非法路径与重复文件。"""
    members: dict[str, zipfile.ZipInfo] = {}
    for info in archive.infolist():
        safe = _safe_member_name(info.filename)
        if safe is None:
            raise FittingRoomFormatError(
                f"皮肤包包含非法路径：{str(info.filename)[:80]}")
        if safe in members:
            raise FittingRoomFormatError(f"皮肤包包含重复文件：{safe[:80]}")
        members[safe] = info
    return members


def _read_bundle_manifest(archive: zipfile.ZipFile,
                          members: dict[str, zipfile.ZipInfo]
                          ) -> dict[str, Any]:
    """读取并解析皮肤包里的 pet.json。"""
    if "pet.json" not in members:
        raise FittingRoomFormatError("皮肤包缺少 pet.json。")
    try:
        manifest = json.loads(
            archive.read(members["pet.json"]).decode("utf-8"))
    except (ValueError, KeyError, UnicodeDecodeError, RuntimeError,
            zipfile.BadZipFile) as exc:
        raise FittingRoomFormatError("皮肤包里的 pet.json 无法解析。") from exc
    if not isinstance(manifest, dict):
        raise FittingRoomFormatError("皮肤包里的 pet.json 格式异常。")
    return manifest


def _check_bundle_source(manifest: dict[str, Any]) -> str:
    """确认皮肤包来自试衣间并返回合法皮肤 id。"""
    source = manifest.get("source")
    if not isinstance(source, dict) or source.get("provider") != "fitting-room":
        raise FittingRoomFormatError("皮肤包不是试衣间生成的桌宠皮肤。")
    skin_id = str(manifest.get("id") or "").strip()
    if not _SKIN_ID_RE.match(skin_id):
        raise FittingRoomFormatError("皮肤包里的皮肤 id 非法。")
    return skin_id


def _expected_members(manifest: dict[str, Any]) -> tuple[set[str], str]:
    """由 pet.json 推导皮肤包应有的全部文件与渲染类型（rig / atlas / 空）。"""
    render = manifest.get("render")
    kind = render.get("kind") if isinstance(render, dict) else ""
    if kind not in ("rig", "atlas"):
        kind = ""
    frames = manifest.get("frames")
    if kind == "atlas" and frames is None:
        frames = {}
    if not isinstance(frames, dict):
        raise FittingRoomFormatError("皮肤清单缺少动作帧。")
    if kind != "atlas" and not frames:
        raise FittingRoomFormatError("皮肤清单缺少动作帧。")
    expected = {"pet.json"}
    for fname in frames.values():
        if not isinstance(fname, str) or not fname:
            raise FittingRoomFormatError("皮肤清单里的帧文件名非法。")
        safe = _safe_member_name(fname)
        if safe is None or safe == "pet.json":
            raise FittingRoomFormatError(
                f"皮肤清单里的帧文件名非法：{fname[:80]}")
        expected.add(safe)
    mini = manifest.get("mini")
    if isinstance(mini, str) and mini:
        safe = _safe_member_name(mini)
        if safe is None or safe == "pet.json":
            raise FittingRoomFormatError(
                f"皮肤清单里的图标文件名非法：{mini[:80]}")
        expected.add(safe)
    if kind:
        label = "图集" if kind == "atlas" else "2.5D 部件"
        render_files = render.get("files")
        if not isinstance(render_files, list) or not render_files:
            raise FittingRoomFormatError(f"皮肤清单缺少{label}文件列表。")
        for fname in render_files:
            if not isinstance(fname, str) or not fname:
                raise FittingRoomFormatError(f"皮肤清单里的{label}文件名非法。")
            safe = _safe_member_name(fname)
            if safe is None or safe == "pet.json":
                raise FittingRoomFormatError(
                    f"皮肤清单里的{label}文件名非法：{fname[:80]}")
            expected.add(safe)
        keys = (("rig", "template") if kind == "rig"
                else ("manifest", "atlas"))
        for key in keys:
            ref = render.get(key)
            safe_ref = (_safe_member_name(ref)
                        if isinstance(ref, str) else None)
            if safe_ref is None or safe_ref not in expected:
                raise FittingRoomFormatError(
                    f"皮肤清单的 render.{key} 引用非法。")
    return expected, kind


def _check_members_exact(members: dict[str, zipfile.ZipInfo],
                         expected: set[str]) -> None:
    """拒绝未预期文件与缺失文件（精确文件集）。"""
    extra = sorted(set(members) - expected)
    if extra:
        raise FittingRoomFormatError(
            "皮肤包包含未预期的文件：" + "、".join(extra[:5]))
    missing = sorted(expected - set(members))
    if missing:
        raise FittingRoomFormatError(
            "皮肤包缺少文件：" + "、".join(missing[:5]))


def _check_limits(members: dict[str, zipfile.ZipInfo],
                  expected: set[str]) -> None:
    """解包前按 zip 头预检单文件与总解压大小上限。"""
    total = 0
    for safe in expected:
        size = max(0, int(members[safe].file_size or 0))
        if size > MAX_MEMBER_BYTES:
            raise FittingRoomFormatError(f"皮肤包里的文件过大：{safe[:80]}")
        total += size
    if total > MAX_TOTAL_UNCOMPRESSED_BYTES:
        raise FittingRoomFormatError("皮肤包解压后体积超过上限。")


def _extract_members(archive: zipfile.ZipFile,
                     members: dict[str, zipfile.ZipInfo],
                     expected: set[str], tmp: str) -> None:
    """按预期文件集解包到临时目录；按实际字节再检一次大小（防 zip 头谎报）。"""
    total = 0
    try:
        for safe in sorted(expected):
            payload = archive.read(members[safe])
            total += len(payload)
            if len(payload) > MAX_MEMBER_BYTES:
                raise FittingRoomFormatError(f"皮肤包里的文件过大：{safe[:80]}")
            if total > MAX_TOTAL_UNCOMPRESSED_BYTES:
                raise FittingRoomFormatError("皮肤包解压后体积超过上限。")
            with open(os.path.join(tmp, safe), "wb") as f:
                f.write(payload)
    except (RuntimeError, zipfile.BadZipFile, OSError) as exc:
        raise FittingRoomFormatError(f"皮肤包解压失败：{exc}") from exc


def install_skin(bundle: bytes, root: str | None = None,
                 progress: Callable[[str], None] | None = None, *,
                 expected_sha256: str | None = None,
                 expected_bytes: int | None = None,
                 source_updated_at: str = "") -> tuple[str, str]:
    """校验并安装试衣间皮肤包；返回 (目录名, 显示名)。失败不留半成品。"""
    import pet.pet_skin as pet_skin

    def say(msg: str) -> None:
        if progress:
            progress(msg)

    if not isinstance(bundle, (bytes, bytearray)) or not bundle.startswith(b"PK"):
        raise FittingRoomFormatError("皮肤包不是有效的 zip 文件。")
    digest = _verify_bundle_digest(bundle, expected_sha256, expected_bytes)
    try:
        archive = zipfile.ZipFile(io.BytesIO(bundle))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise FittingRoomFormatError("皮肤包不是有效的 zip 文件。") from exc

    with archive:
        members = _collect_members(archive)
        manifest = _read_bundle_manifest(archive, members)
        skin_id = _check_bundle_source(manifest)
        expected, kind = _expected_members(manifest)
        _check_members_exact(members, expected)
        _check_limits(members, expected)

        base = skins_root(root)
        os.makedirs(base, exist_ok=True)
        name = skin_dir_name(skin_id, root)
        if not name:
            raise FittingRoomFormatError(f"无法使用的皮肤 id：{skin_id}")
        target = os.path.join(base, name)
        tmp = tempfile.mkdtemp(prefix=".install-", dir=base)
        try:
            say("解包皮肤…")
            _extract_members(archive, members, expected, tmp)
            say("校验皮肤…")
            try:
                pet_skin.load_skin(tmp)
                if kind == "atlas":
                    import pet.atlas_pet as atlas_pet
                    atlas_pet.validate_atlas(tmp, manifest)
            except Exception as exc:  # noqa: BLE001 - SkinError 等
                raise FittingRoomFormatError(f"皮肤未通过校验：{exc}") from exc
            fitting_room_meta.write_meta(tmp, {
                "slug": skin_id,
                "bundle_sha256": digest,
                "source_updated_at": source_updated_at,
                "installed_at": _now_iso(),
            })
            _replace_dir(tmp, target)
            tmp = None
        finally:
            if tmp and os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)

    display = str(manifest.get("display_name") or skin_id)
    return name, display


def list_installed(root: str | None = None) -> list[dict[str, Any]]:
    """列出本地已安装的试衣间皮肤（assets/pets 下 provider=fitting-room）。"""
    base = skins_root(root)
    out: list[dict[str, Any]] = []
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        path = os.path.join(base, name)
        if not os.path.isdir(path):
            continue
        try:
            with open(os.path.join(path, "pet.json"),
                      encoding="utf-8") as f:
                man = json.load(f) or {}
            src = man.get("source") if isinstance(man.get("source"), dict) else {}
            if src.get("provider") != "fitting-room":
                continue
            meta = fitting_room_meta.read_meta(path)
            out.append({
                "id": name,
                "display_name": str(man.get("display_name") or name),
                "slug": str(src.get("slug") or man.get("id") or ""),
                "installed_at": meta["installed_at"],
                "source_updated_at": meta["source_updated_at"],
                "bundle_sha256": meta["bundle_sha256"],
            })
        except (OSError, ValueError):
            continue
    return out


def uninstall(skin_id: str, root: str | None = None) -> None:
    """删除本地试衣间皮肤；仅允许删 assets/pets 内、provider=fitting-room 的目录。"""
    import pet.pet_skin as pet_skin
    clean = pet_skin.sanitize_skin_name(skin_id)
    if not clean:
        raise FittingRoomError(f"非法的皮肤目录名：{skin_id}")
    base = os.path.realpath(skins_root(root))
    target = os.path.realpath(os.path.join(base, clean))
    try:
        common = os.path.commonpath([base, target])
    except ValueError as exc:
        raise FittingRoomError("皮肤目录越界，拒绝删除") from exc
    if os.path.normcase(common) != os.path.normcase(base):
        raise FittingRoomError("皮肤目录越界，拒绝删除")
    if not os.path.isdir(target):
        return
    try:
        with open(os.path.join(target, "pet.json"), encoding="utf-8") as f:
            provider = ((json.load(f) or {}).get("source") or {}).get("provider")
    except (OSError, ValueError):
        provider = None
    if provider != "fitting-room":
        raise FittingRoomError("只能删除从试衣间下载的皮肤")
    shutil.rmtree(target)


__all__ = [
    "FittingRoomError", "FittingRoomNetworkError", "FittingRoomFormatError",
    "SkinSummary", "DEFAULT_BASE_URL", "DEFAULT_FITTING_CONFIG",
    "ENV_BASE_URL", "ENV_TOKEN",
    "clean_fitting_config", "effective_config", "validate_base_url",
    "pet_page_url", "list_skins", "get_skin", "test_connection",
    "download_bundle", "skins_root", "skin_dir_name", "install_skin",
    "list_installed", "uninstall",
]