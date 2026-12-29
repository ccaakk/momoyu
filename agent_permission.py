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
# 请求种类：普通工具权限 / AskUserQuestion 提问选择 / ExitPlanMode 计划批准
REQUEST_KINDS = ("permission", "question", "plan")
DEFAULT_REQUEST_KIND = "permission"
# 请求 id / nonce 格式（同时用于防止路径穿越）
REQUEST_ID_RE = re.compile(r"^r_[A-Za-z0-9_-]{8,80}$")
NONCE_RE = re.compile(r"^[0-9a-f]{16,128}$")

# 大小与时效限制
REQUEST_MAX_BYTES = 65536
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
# 计划与提问结构限制（与钩子脚本保持一致）
PLAN_MAX_CHARS = 12000
MAX_QUESTIONS = 4
OPTIONS_MIN = 1
OPTIONS_MAX = 6
QUESTION_MAX_CHARS = 500
HEADER_MAX_CHARS = 40
LABEL_MAX_CHARS = 120
DESC_MAX_CHARS = 300
ANSWER_MAX_CHARS = 1000
# 「总是允许」规则建议（PermissionUpdate.addRules）限制与允许的写入位置
PERMISSION_DESTINATIONS = ("session", "localSettings", "projectSettings",
                           "userSettings")
SUGGESTION_MAX_ENTRIES = 4
SUGGESTION_RULES_MAX = 8
RULE_CONTENT_MAX_CHARS = 500
TOOL_RULE_NAME_MAX_CHARS = 80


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


def _raw_text(value: object, max_chars: int, *, required: bool = False) -> str | None:
    """校验需原样保留的文本（问题原文 / 选项 label）：不裁剪，含 NUL 或超长返回 None。"""
    if not isinstance(value, str) or "\x00" in value:
        return None
    if required and not value.strip():
        return None
    if len(value) > max_chars:
        return None
    return value


def _optional_raw_text(value: object, max_chars: int) -> str | None:
    """可选原样文本：None / 缺失按空串；非字符串或非法返回 None。"""
    if value is None:
        return ""
    return _raw_text(value, max_chars)


def validate_questions(raw: object) -> list[dict] | None:
    """校验提问请求的 questions 列表；非法返回 None。

    每项：question 原文（唯一，作为 answers 的键）、header、multi_select（严格 bool）、
    options（1–6 项，label 非空且同题唯一，description 可空）。
    """
    if not isinstance(raw, list) or not (1 <= len(raw) <= MAX_QUESTIONS):
        return None
    out: list[dict] = []
    seen_texts: set = set()
    for item in raw:
        if not isinstance(item, dict):
            return None
        question = _raw_text(item.get("question"), QUESTION_MAX_CHARS,
                             required=True)
        header = _optional_raw_text(item.get("header"), HEADER_MAX_CHARS)
        if question is None or header is None or question in seen_texts:
            return None
        seen_texts.add(question)
        multi = item.get("multi_select")
        if not isinstance(multi, bool):
            return None
        options_raw = item.get("options")
        if (not isinstance(options_raw, list)
                or not (OPTIONS_MIN <= len(options_raw) <= OPTIONS_MAX)):
            return None
        options: list[dict] = []
        labels: set = set()
        for opt in options_raw:
            if not isinstance(opt, dict):
                return None
            label = _raw_text(opt.get("label"), LABEL_MAX_CHARS, required=True)
            desc = _optional_raw_text(opt.get("description"), DESC_MAX_CHARS)
            if label is None or desc is None or label in labels:
                return None
            labels.add(label)
            options.append({"label": label, "description": desc})
        out.append({
            "question": question,
            "header": header,
            "multi_select": multi,
            "options": options,
        })
    return out


def _custom_answer_ok(value: object) -> bool:
    """自定义输入答案（「Type something」）：非空、无首尾空白、无控制字符、≤ ANSWER_MAX_CHARS。"""
    if not isinstance(value, str) or not value or len(value) > ANSWER_MAX_CHARS:
        return False
    if value != value.strip():
        return False
    return not any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value)


def _label_join_ok(value: str, labels: list[str]) -> bool:
    """是否按选项原顺序、不重复的若干 label 以 ", " 连接。"""
    n = len(labels)
    if n <= 0 or n > 12:
        return False
    for mask in range(1, 1 << n):
        picked = [labels[i] for i in range(n) if mask & (1 << i)]
        if ", ".join(picked) == value:
            return True
    return False


def _all_parts_are_labels(value: str, labels: list[str]) -> bool:
    """按 ", " 拆开后是否每一段都是选项 label（纯选项名拼接，可能是乱序 / 重复）。"""
    parts = value.split(", ")
    return bool(parts) and all(part in labels for part in parts)


def _multi_answer_ok(value: str, labels: list[str]) -> bool:
    """多选答案：选项顺序拼接、选项顺序拼接后追加 ", 自定义文本"，或纯自定义文本。

    纯选项名却乱序 / 重复拼接（如 "丙, 甲"、"甲, 甲"）仍判非法。
    """
    if _label_join_ok(value, labels):
        return True
    n = len(labels)
    if n <= 0 or n > 12:
        return False
    for mask in range(1, 1 << n):
        picked = [labels[i] for i in range(n) if mask & (1 << i)]
        prefix = ", ".join(picked) + ", "
        if not value.startswith(prefix):
            continue
        tail = value[len(prefix):]
        if _custom_answer_ok(tail) and not _all_parts_are_labels(tail, labels):
            return True
    if not _custom_answer_ok(value):
        return False
    return not _all_parts_are_labels(value, labels)


def validate_answers(req: object, answers: object) -> dict | None:
    """校验 question 请求的作答：全部问题已答且值合法时返回归一化 dict；否则 None。

    单选接受选项 label 或自定义文本（「Type something」）；多选接受选项顺序拼接、
    选项拼接后追加自定义文本或纯自定义文本（规则与钩子 JS validateAnswers 一致）。
    """
    if not isinstance(req, dict) or req.get("kind") != "question":
        return None
    questions = req.get("questions")
    if not isinstance(questions, list) or not questions:
        return None
    if not isinstance(answers, dict):
        return None
    keys = {q.get("question") for q in questions if isinstance(q, dict)}
    if len(keys) != len(questions) or set(answers.keys()) != keys:
        return None
    out: dict = {}
    for q in questions:
        key = q["question"]
        value = answers.get(key)
        if not isinstance(value, str) or len(value) > ANSWER_MAX_CHARS:
            return None
        options = q.get("options")
        if not isinstance(options, list) or not options:
            return None
        labels = [o.get("label") for o in options if isinstance(o, dict)]
        if len(labels) != len(options) or any(
                not isinstance(label, str) for label in labels):
            return None
        if q.get("multi_select") is True:
            if not _multi_answer_ok(value, labels):
                return None
        elif value not in labels and not _custom_answer_ok(value):
            return None
        out[key] = value
    return out


def _valid_tool_name(value: object) -> str | None:
    """规则里的工具名：非空、≤80、不含控制字符（换行 / NUL 等）的字符串；非法返回 None。"""
    if not isinstance(value, str):
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value):
        return None
    text = value.strip()
    if not text or len(text) > TOOL_RULE_NAME_MAX_CHARS:
        return None
    return text


def validate_suggestions(raw: object) -> list[dict] | None:
    """校验「总是允许」规则建议（PermissionUpdate 子集）；无合法项返回 None。

    只接受 type=="addRules"、behavior=="allow"、destination 在白名单内的条目；
    每条规则仅保留 toolName 与可选 ruleContent（空则省略），重建对象只包含已知键，
    避免夹带 setMode / addDirectories 等其它更新。非法项逐个丢弃，
    上限 SUGGESTION_MAX_ENTRIES 条 × 每条 SUGGESTION_RULES_MAX 条规则。
    """
    if not isinstance(raw, list):
        return None
    out: list[dict] = []
    for item in raw:
        if len(out) >= SUGGESTION_MAX_ENTRIES:
            break
        if not isinstance(item, dict):
            continue
        if item.get("type") != "addRules" or item.get("behavior") != "allow":
            continue
        destination = item.get("destination")
        if not isinstance(destination, str) or destination not in PERMISSION_DESTINATIONS:
            continue
        rules_raw = item.get("rules")
        if not isinstance(rules_raw, list):
            continue
        rules: list[dict] = []
        for rule in rules_raw:
            if len(rules) >= SUGGESTION_RULES_MAX:
                break
            if not isinstance(rule, dict):
                continue
            tool_name = _valid_tool_name(rule.get("toolName"))
            if tool_name is None:
                continue
            raw_content = rule.get("ruleContent")
            content = ("" if raw_content is None
                       else _text(raw_content, RULE_CONTENT_MAX_CHARS))
            if content is None:
                continue
            clean = {"toolName": tool_name}
            if content:
                clean["ruleContent"] = content
            rules.append(clean)
        if not rules:
            continue
        out.append({
            "type": "addRules",
            "rules": rules,
            "behavior": "allow",
            "destination": destination,
        })
    return out or None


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
    kind = raw.get("kind", DEFAULT_REQUEST_KIND)
    if not isinstance(kind, str) or kind not in REQUEST_KINDS:
        return None
    out = {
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
        "kind": kind,
    }
    if kind == "plan":
        plan = _raw_text(raw.get("plan"), PLAN_MAX_CHARS, required=True)
        if plan is None:
            return None
        out["plan"] = plan
    elif kind == "question":
        questions = validate_questions(raw.get("questions"))
        if questions is None:
            return None
        out["questions"] = questions
    elif kind == "permission":
        suggestions = validate_suggestions(raw.get("suggestions"))
        if suggestions:
            out["suggestions"] = suggestions
    return out


class AgentInbox:
    """桌宠侧确认收件箱：维护心跳、扫描待确认请求、写回用户决定并清理过期文件。"""

    def __init__(self, data_dir: str, clock=time.time):
        self._data_dir = data_dir
        self._clock = clock
        self._dirs_ready = False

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
        """创建协议目录；成功一次后缓存，避免每次写心跳都重复 makedirs。"""
        if self._dirs_ready:
            return
        for directory in (self.confirm_dir(), self.requests_dir(),
                          self.responses_dir()):
            os.makedirs(directory, mode=0o700, exist_ok=True)
        self._dirs_ready = True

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
            self._dirs_ready = False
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

    def respond(self, req: dict, decision: str, answers: dict | None = None,
                now: float | None = None, *, always: bool = False) -> bool:
        """把用户决定（allow / deny / defer）原子写入响应文件；非法参数返回 False。

        question 请求在 decision == "allow" 时必须带通过 validate_answers 的 answers，
        响应文件会写出 "answers"；defer 不需要 answers（交回原生界面）。
        always 仅对 kind=="permission" 的 allow 有效且要求请求带合法 suggestions，
        响应文件写出 "always": true（钩子据此回传 updatedPermissions）。
        """
        if not isinstance(req, dict) or decision not in DECISIONS:
            return False
        if not isinstance(always, bool):
            return False
        req_id = req.get("id")
        nonce = req.get("nonce")
        if not isinstance(req_id, str) or not REQUEST_ID_RE.match(req_id):
            return False
        if not isinstance(nonce, str) or not NONCE_RE.match(nonce):
            return False
        normalized = None
        if req.get("kind") == "question" and decision == "allow":
            normalized = validate_answers(req, answers)
            if normalized is None:
                return False
        persist = always
        if persist:
            if (decision != "allow"
                    or req.get("kind", DEFAULT_REQUEST_KIND) != "permission"
                    or not validate_suggestions(req.get("suggestions"))):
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
        if normalized is not None:
            payload["answers"] = normalized
        if persist:
            payload["always"] = True
        try:
            self._ensure_dirs()
            write_json_atomic(path, payload)
            return True
        except Exception:
            self._dirs_ready = False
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
    "REQUEST_KINDS",
    "DEFAULT_REQUEST_KIND",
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
    "PLAN_MAX_CHARS",
    "MAX_QUESTIONS",
    "OPTIONS_MIN",
    "OPTIONS_MAX",
    "QUESTION_MAX_CHARS",
    "HEADER_MAX_CHARS",
    "LABEL_MAX_CHARS",
    "DESC_MAX_CHARS",
    "ANSWER_MAX_CHARS",
    "PERMISSION_DESTINATIONS",
    "SUGGESTION_MAX_ENTRIES",
    "SUGGESTION_RULES_MAX",
    "RULE_CONTENT_MAX_CHARS",
    "TOOL_RULE_NAME_MAX_CHARS",
    "write_json_atomic",
    "heartbeat_ok",
    "validate_questions",
    "validate_answers",
    "validate_suggestions",
    "validate_request",
    "AgentInbox",
]
