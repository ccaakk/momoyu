# -*- coding: utf-8 -*-
"""AI Agent 权限确认协议（纯逻辑）：心跳、请求校验、响应写入与过期清理。

协议目录位于 momoyu 数据目录：
    <data_dir>/agent_confirm/heartbeat.json
    <data_dir>/agent_confirm/requests/<id>.json
    <data_dir>/agent_confirm/responses/<id>.json

设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 只做本地文件读写；allow 只能由用户显式操作触发，非法 / 过期数据一律忽略。
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import time

# 目录 / 文件名与协议版本
CONFIRM_DIR_NAME = "agent_confirm"
HEARTBEAT_NAME = "heartbeat.json"
REQUESTS_DIR_NAME = "requests"
RESPONSES_DIR_NAME = "responses"
PROTOCOL_VERSION = 1

# 用户可作出的决定（allow 只来自面板上的「允许」按钮）
DECISIONS = ("allow", "deny", "defer")
# 请求 id / nonce 格式（同时用于防止路径穿越）
REQUEST_ID_RE = re.compile(r"^r_[A-Za-z0-9_-]{8,80}$")
NONCE_RE = re.compile(r"^[0-9a-f]{16,128}$")

# 大小与时效限制
REQUEST_MAX_BYTES = 16384
HEARTBEAT_FRESH_S = 8.0
MAX_WAIT_S = 540.0
EXPIRY_GRACE_S = 60.0
ORPHAN_RESPONSE_S = 60.0
TMP_MAX_AGE_S = 600.0
SUMMARY_MAX_CHARS = 240
DETAIL_MAX_CHARS = 1200
TOOL_NAME_MAX_CHARS = 80
SESSION_MAX_CHARS = 128
PROJECT_MAX_CHARS = 80


def _finite(value: object) -> float | None:
    """有限数值 → float；bool / 非数值 / NaN / inf 返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    return num if math.isfinite(num) else None


def _text(value: object, max_chars: int, *, required: bool = False) -> str | None:
    """校验字符串字段：去首尾空白、长度上限；非法返回 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if required and not text:
        return None
    if len(text) > max_chars:
        return None
    return text


def write_json_atomic(path: str, obj: object, mode: int = 0o600) -> None:
    """同目录临时文件 + os.replace 原子写 JSON（失败清理临时文件）。"""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".momoyu-", dir=directory)
    try:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def heartbeat_ok(path: str, now: float) -> bool:
    """心跳文件是否存在且新鲜（v==1、confirm===true、0 <= now-ts <= 8 秒）。"""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    version = data.get("v")
    if isinstance(version, bool) or version != PROTOCOL_VERSION:
        return False
    if data.get("confirm") is not True:
        return False
    ts = _finite(data.get("ts"))
    if ts is None:
        return False
    return 0.0 <= now - ts <= HEARTBEAT_FRESH_S


def validate_request(raw: object, expected_id: str, now: float | None = None) -> dict | None:
    """校验单个请求对象；结构非法、id 不匹配或已过期（给定 now 时）返回 None。"""
    if not isinstance(raw, dict):
        return None
    version = raw.get("v")
    if isinstance(version, bool) or version != PROTOCOL_VERSION:
        return None
    req_id = raw.get("id")
    if (not isinstance(req_id, str) or req_id != expected_id
            or not REQUEST_ID_RE.match(req_id)):
        return None
    nonce = raw.get("nonce")
    if not isinstance(nonce, str) or not NONCE_RE.match(nonce):
        return None
    created = _finite(raw.get("created_ts"))
    expires = _finite(raw.get("expires_ts"))
    if created is None or expires is None:
        return None
    if created > expires or expires - created > MAX_WAIT_S + 1.0:
        return None
    if now is not None and expires <= now:
        return None
    session = _text(raw.get("session") or "", SESSION_MAX_CHARS)
    project = _text(raw.get("project") or "", PROJECT_MAX_CHARS)
    tool_name = _text(raw.get("tool_name"), TOOL_NAME_MAX_CHARS, required=True)
    tool_use_id = _text(raw.get("tool_use_id") or "", 128)
    summary = _text(raw.get("summary"), SUMMARY_MAX_CHARS, required=True)
    detail = _text(raw.get("detail"), DETAIL_MAX_CHARS, required=True)
    if None in (session, project, tool_name, tool_use_id, summary, detail):
        return None
    return {
        "v": PROTOCOL_VERSION,
        "id": req_id,
        "nonce": nonce,
        "created_ts": created,
        "expires_ts": expires,
        "session": session,
        "project": project,
        "tool_name": tool_name,
        "tool_use_id": tool_use_id,
        "summary": summary,
        "detail": detail,
    }


class AgentInbox:
    """桌宠侧确认收件箱：维护心跳、扫描待确认请求、写回用户决定并清理过期文件。"""

    def __init__(self, data_dir: str, clock=time.time):
        self._data_dir = data_dir
        self._clock = clock

    # ---- 路径 ----
    def confirm_dir(self) -> str:
        """确认协议目录（<data_dir>/agent_confirm）。"""
        return os.path.join(self._data_dir, CONFIRM_DIR_NAME)

    def heartbeat_path(self) -> str:
        """桌宠心跳文件路径。"""
        return os.path.join(self.confirm_dir(), HEARTBEAT_NAME)

    def requests_dir(self) -> str:
        """请求目录（每个钩子进程一个文件）。"""
        return os.path.join(self.confirm_dir(), REQUESTS_DIR_NAME)

    def responses_dir(self) -> str:
        """响应目录（用户点击后写回）。"""
        return os.path.join(self.confirm_dir(), RESPONSES_DIR_NAME)

    def request_path(self, req_id: str) -> str:
        """指定请求 id 的请求文件路径。"""
        return os.path.join(self.requests_dir(), req_id + ".json")

    def response_path(self, req_id: str) -> str:
        """指定请求 id 的响应文件路径。"""
        return os.path.join(self.responses_dir(), req_id + ".json")

    def _ensure_dirs(self) -> None:
        for directory in (self.confirm_dir(), self.requests_dir(),
                          self.responses_dir()):
            os.makedirs(directory, mode=0o700, exist_ok=True)

    def _now(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    # ---- 心跳 ----
    def heartbeat(self, now: float | None = None) -> bool:
        """原子写入桌宠心跳（确认功能可用且桌宠可见时调用）；失败返回 False。"""
        try:
            ts = self._now(now)
            self._ensure_dirs()
            write_json_atomic(self.heartbeat_path(), {
                "v": PROTOCOL_VERSION, "ts": ts, "pid": os.getpid(),
                "confirm": True,
            })
            return True
        except Exception:
            return False

    def offline(self) -> None:
        """删除心跳文件（关闭确认 / 关闭桌宠 / 退出时调用）；不存在时忽略。"""
        try:
            os.unlink(self.heartbeat_path())
        except OSError:
            pass

    def heartbeat_fresh(self, now: float | None = None) -> bool:
        """当前心跳是否新鲜有效。"""
        try:
            ts = self._now(now)
        except Exception:
            return False
        return heartbeat_ok(self.heartbeat_path(), ts)

    # ---- 请求 / 响应 ----
    def pending(self, now: float | None = None) -> list[dict]:
        """扫描 requests/ 返回全部合法且未过期的请求，按 (created_ts, id) 排序。"""
        ts = self._now(now)
        directory = self.requests_dir()
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            return []
        found: list[dict] = []
        for name in names:
            if not name.endswith(".json") or name.startswith("."):
                continue
            req_id = name[:-5]
            if not REQUEST_ID_RE.match(req_id):
                continue
            path = os.path.join(directory, name)
            raw = self._read_json(path)
            req = validate_request(raw, req_id, ts)
            if req is not None:
                found.append(req)
        found.sort(key=lambda r: (r["created_ts"], r["id"]))
        return found

    def respond(self, req: dict, decision: str, now: float | None = None) -> bool:
        """把用户决定（allow / deny / defer）原子写入响应文件；非法参数返回 False。"""
        if not isinstance(req, dict) or decision not in DECISIONS:
            return False
        req_id = req.get("id")
        nonce = req.get("nonce")
        if not isinstance(req_id, str) or not REQUEST_ID_RE.match(req_id):
            return False
        if not isinstance(nonce, str) or not NONCE_RE.match(nonce):
            return False
        try:
            ts = self._now(now)
        except Exception:
            return False
        path = self.response_path(req_id)
        existing = self._read_json(path)
        if isinstance(existing, dict) and existing.get("nonce") == nonce:
            return True
        payload = {
            "v": PROTOCOL_VERSION,
            "id": req_id,
            "nonce": nonce,
            "decision": decision,
            "ts": ts,
            "reason": "user",
        }
        try:
            self._ensure_dirs()
            write_json_atomic(path, payload)
            return True
        except Exception:
            return False

    # ---- 清理 ----
    def cleanup(self, now: float | None = None) -> int:
        """清理过期请求、孤儿响应、旧临时文件与过期心跳；返回删除的文件数。"""
        try:
            ts = self._now(now)
        except Exception:
            return 0
        removed = self._cleanup_requests(ts)
        removed += self._cleanup_responses(ts)
        removed += self._cleanup_heartbeat(ts)
        return removed

    def _cleanup_requests(self, now: float) -> int:
        """删除过期 / 非法且老旧的请求文件与残留临时文件。"""
        directory = self.requests_dir()
        try:
            names = os.listdir(directory)
        except OSError:
            return 0
        removed = 0
        for name in names:
            path = os.path.join(directory, name)
            if name.startswith(".momoyu-"):
                if self._unlink_old(path, now, TMP_MAX_AGE_S):
                    removed += 1
                continue
            if not name.endswith(".json"):
                continue
            raw = self._read_json(path)
            expires = _finite(raw.get("expires_ts")) if isinstance(raw, dict) else None
            if expires is not None:
                if expires + EXPIRY_GRACE_S < now and self._unlink(path):
                    removed += 1
            elif self._unlink_old(path, now, TMP_MAX_AGE_S):
                removed += 1
        return removed

    def _cleanup_responses(self, now: float) -> int:
        """删除对应请求已不存在的孤儿响应与残留临时文件。"""
        directory = self.responses_dir()
        try:
            names = os.listdir(directory)
        except OSError:
            return 0
        removed = 0
        for name in names:
            path = os.path.join(directory, name)
            if name.startswith(".momoyu-"):
                if self._unlink_old(path, now, TMP_MAX_AGE_S):
                    removed += 1
                continue
            if not name.endswith(".json"):
                continue
            req_id = name[:-5]
            if not REQUEST_ID_RE.match(req_id):
                if self._unlink_old(path, now, TMP_MAX_AGE_S):
                    removed += 1
                continue
            if os.path.exists(self.request_path(req_id)):
                continue
            if self._unlink_old(path, now, ORPHAN_RESPONSE_S):
                removed += 1
        return removed

    def _cleanup_heartbeat(self, now: float) -> int:
        """删除已过期且老旧的残留心跳文件。"""
        path = self.heartbeat_path()
        if not os.path.exists(path):
            return 0
        if heartbeat_ok(path, now):
            return 0
        return 1 if self._unlink_old(path, now, HEARTBEAT_FRESH_S) else 0

    @staticmethod
    def _read_json(path: str):
        """读取小 JSON 文件；缺失 / 过大 / 损坏返回 None。"""
        try:
            if os.path.getsize(path) > REQUEST_MAX_BYTES:
                return None
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    @staticmethod
    def _unlink(path: str) -> bool:
        try:
            os.unlink(path)
            return True
        except OSError:
            return False

    @classmethod
    def _unlink_old(cls, path: str, now: float, max_age_s: float) -> bool:
        """仅当文件修改时间早于 now - max_age_s 时删除。"""
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return False
        if now - mtime < max_age_s:
            return False
        return cls._unlink(path)


__all__ = [
    "CONFIRM_DIR_NAME",
    "HEARTBEAT_NAME",
    "REQUESTS_DIR_NAME",
    "RESPONSES_DIR_NAME",
    "PROTOCOL_VERSION",
    "DECISIONS",
    "REQUEST_ID_RE",
    "NONCE_RE",
    "REQUEST_MAX_BYTES",
    "HEARTBEAT_FRESH_S",
    "MAX_WAIT_S",
    "EXPIRY_GRACE_S",
    "ORPHAN_RESPONSE_S",
    "TMP_MAX_AGE_S",
    "SUMMARY_MAX_CHARS",
    "DETAIL_MAX_CHARS",
    "write_json_atomic",
    "heartbeat_ok",
    "validate_request",
    "AgentInbox",
]
