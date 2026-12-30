# -*- coding: utf-8 -*-
"""fitting_room_stream.py —— 试衣间皮肤包流式下载（纯标准库，无 Tk）。

职责：
    分块读取 bundle.zip，按 Content-Length 回调进度 progress(bytes_read, total_or_0)，
    通过 cancel() 在读取间隙中止下载；保留 Bearer 鉴权、同源跳转拒绝、429/网络有限重试
    与大小上限（读取 client.MAX_BUNDLE_BYTES）。
由 fitting_room_client.download_bundle 延迟导入调用；不导入 tkinter，不在导入时联网。
"""

from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

import fitting_room.fitting_room_client as client  # 复用配置/鉴权/同源/错误分类/大小上限

DOWNLOAD_CHUNK_BYTES = 64 * 1024      # 流式下载每次读取的块大小
_ZIP_MAGIC = b"PK"                    # zip 文件头魔数


def _content_length(headers: Any, max_bytes: int) -> int:
    """从响应头取 Content-Length 作进度总量；缺失 / 非法 / 大于上限返回 0（按不确定态）。"""
    try:
        raw = headers.get("Content-Length") if headers is not None else None
        value = int(raw) if raw is not None else 0
    except (TypeError, ValueError, AttributeError):
        return 0
    return value if 0 < value <= max_bytes else 0


def _read_stream(resp: Any, max_bytes: int,
                 progress: Callable[[int, int], None] | None,
                 cancel: Callable[[], bool] | None, total: int) -> bytes:
    """分块读取响应体：累计超限报错、cancel() 为真报「已取消下载」、每块回调进度。"""
    chunks: list[bytes] = []
    received = 0
    while True:
        if cancel is not None and cancel():
            raise client.FittingRoomError("已取消下载。")
        chunk = resp.read(DOWNLOAD_CHUNK_BYTES)
        if not chunk:
            break
        received += len(chunk)
        if received > max_bytes:
            raise client.FittingRoomFormatError("试衣间返回内容超过大小上限。")
        chunks.append(chunk)
        if progress is not None:
            try:
                progress(received, total)
            except Exception:
                pass      # 进度回调异常不影响下载本身
    return b"".join(chunks)


def _request_stream(cfg: dict[str, Any], path: str, *, accept: str,
                    max_bytes: int, progress: Callable[[int, int], None] | None,
                    cancel: Callable[[], bool] | None) -> bytes:
    """带 Bearer 令牌的流式 GET：同源 / 鉴权 / 大小上限 / 有限重试，支持进度与取消。"""
    base = client.validate_base_url(cfg.get("base_url"))
    token = str(cfg.get("token") or "").strip()
    if not token:
        raise client.FittingRoomError(
            "请先在设置里填写试衣间个人令牌"
            "（网页「桌宠」页 →「接入信息」生成）。")
    if not path.startswith("/api/pet/"):
        raise client.FittingRoomError("不允许访问桌宠以外的接口。")
    url = f"{base}{path}"
    last_exc: Exception | None = None
    for attempt in (1, 2):
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}",
            "Accept": accept,
            "User-Agent": client.UA,
        })
        opener = urllib.request.build_opener(client._SameOriginRedirect())
        try:
            with opener.open(req, timeout=client.TIMEOUT) as resp:
                if not client._same_origin(url, resp.geturl()):
                    raise client.FittingRoomError(
                        "服务器返回了跨源跳转，已拒绝。")
                total = _content_length(getattr(resp, "headers", None), max_bytes)
                return _read_stream(resp, max_bytes, progress, cancel, total)
        except client.FittingRoomError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 1:
                client.time.sleep(1.5)
                continue
            raise client._http_error(exc) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_exc = exc
            if cancel is not None and cancel():
                raise client.FittingRoomError("已取消下载。") from None
            if attempt == 1:
                client.time.sleep(0.4)
                continue
    raise client.FittingRoomNetworkError(
        f"连接试衣间服务器失败：{client._reason(last_exc)}")


def download_bundle(cfg: Any, skin_id: str, *,
                    progress: Callable[[int, int], None] | None = None,
                    cancel: Callable[[], bool] | None = None) -> bytes:
    """下载 bundle.zip（Authorization 鉴权，不需要公开链接）。

    progress(bytes_read, total_or_0)：分块回调（total 取 Content-Length，未知为 0）；
    cancel() 返回真时尽快中止并报「已取消下载」。保留同源、鉴权、大小上限与有限重试。
    """
    if not isinstance(skin_id, str) or not client._SKIN_ID_RE.match(skin_id):
        raise client.FittingRoomFormatError("皮肤 id 非法。")
    safe_id = urllib.parse.quote(skin_id, safe="")
    data = _request_stream(client.effective_config(cfg),
                           f"/api/pet/skins/{safe_id}/bundle",
                           accept="application/zip",
                           max_bytes=client.MAX_BUNDLE_BYTES,
                           progress=progress, cancel=cancel)
    if not data.startswith(_ZIP_MAGIC):
        raise client.FittingRoomFormatError("下载的皮肤包不是 zip 文件。")
    return data


__all__ = ["DOWNLOAD_CHUNK_BYTES", "download_bundle"]