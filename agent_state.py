# -*- coding: utf-8 -*-
"""AI 编程 Agent 状态推导：把 Claude Code 会话记录行 / 钩子事件行解析成「思考/忙碌/等你确认/刚完成」。

设计目标：
- 纯逻辑、确定性映射：输入行文本 → (状态, 时间戳)，再按新鲜度合并；不依赖 tkinter / Pillow，
  也不 import work_timer，可离线单测。
- 只解析事件类型与时间戳，不读消息正文；非法输入一律返回 None / 空串，不抛异常。
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import NamedTuple

# Agent 状态取值（空串表示无活跃会话）
AGENT_STATES = ("thinking", "working", "waiting", "done")

# 各状态的新鲜度上限（秒）：超过后视为陈旧，不再展示
THINKING_TTL_S = 60
WORKING_TTL_S = 180
WAITING_TTL_S = 600
DONE_TTL_S = 20
STATE_TTL_S = {
    "thinking": THINKING_TTL_S,
    "working": WORKING_TTL_S,
    "waiting": WAITING_TTL_S,
    "done": DONE_TTL_S,
}

# Claude Code 钩子事件 → Agent 状态（旧版 3 个低频事件，保留兼容）
HOOK_EVENT_STATES = {
    "UserPromptSubmit": "thinking",
    "Notification": "waiting",
    "Stop": "done",
}
HOOK_EVENTS = tuple(HOOK_EVENT_STATES)

# 新版安装的 6 个钩子事件（含会话结束、权限确认与计划 / 提问交互）
INSTALLED_HOOK_EVENTS = (
    "UserPromptSubmit",
    "Notification",
    "Stop",
    "SessionEnd",
    "PermissionRequest",
    "PreToolUse",
)
# 写入 settings.json 的钩子命令超时（秒）：权限确认 / 计划 / 提问要等用户点击
HOOK_EVENT_TIMEOUTS = {
    "UserPromptSubmit": 5,
    "Notification": 5,
    "Stop": 5,
    "SessionEnd": 5,
    "PermissionRequest": 600,
    "PreToolUse": 600,
}

# 新版钩子事件 → 状态效果（"clear" 表示清除该会话）
HOOK_EVENT_EFFECTS = {
    "UserPromptSubmit": "thinking",
    "Notification": "waiting",
    "Stop": "done",
    "SessionEnd": "clear",
    "PermissionRequest": "waiting",
}
PERMISSION_RESOLVED_EFFECTS = {"allow": "working", "deny": "thinking"}

# Notification 钩子里真正需要用户处理的通知类型（空 / 缺失按旧格式仍算等待）
WAITING_NOTIFICATION_TYPES = frozenset({
    "permission_prompt",
    "idle_prompt",
    "agent_needs_input",
    "elicitation_dialog",
})

# 多会话状态的持续规则：思考 / 忙碌 30 分钟无活动失效；等待最长 24 小时清理
SESSION_IDLE_S = 1800
SESSION_PRUNE_S = 86400
MAX_TRACKED_SESSIONS = 64

# 钩子命令里用来识别 / 卸载 momoyu 写入条目的脚本文件名
HOOK_MARKER = "momoyu-agent-hook.mjs"

# 时间戳允许的超前量（秒），容忍本机与写入方之间的轻微时钟偏差
FUTURE_TOLERANCE_S = 5.0

# 会话行里 assistant 结束一轮的 stop_reason 取值
TURN_END_REASONS = ("end_turn", "stop_sequence")


class HookEvent(NamedTuple):
    """一条钩子事件解析结果：状态效果、时间戳、会话与原始事件名。"""

    effect: str
    ts: float
    session: str = ""
    event: str = ""
    decision: str = ""
    notification_type: str = ""


def normalize_state(value: object) -> str:
    """把任意值归一化为合法 Agent 状态；非法 / 空值返回空串。"""
    if isinstance(value, str) and value in AGENT_STATES:
        return value
    return ""


def parse_iso_ts(value: object) -> float | None:
    """ISO-8601 时间字符串 → epoch 秒；无时区按 UTC 处理，非法返回 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def parse_transcript_line(line: str) -> tuple[str, float] | None:
    """解析 Claude Code 会话 JSONL 的一行 → (状态, 时间戳)。

    - user 输入（字符串内容或文本 / tool_result 列表）→ thinking
    - assistant 发起了工具调用 → working；正常结束一轮 → done
    - system turn_duration → done
    - 元数据行、无时间戳、非法 JSON → None
    """
    if not isinstance(line, str):
        return None
    try:
        obj = json.loads(line)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    ts = parse_iso_ts(obj.get("timestamp"))
    if ts is None:
        return None
    kind = obj.get("type")
    msg = obj.get("message")
    if kind == "user" and isinstance(msg, dict):
        content = msg.get("content")
        if isinstance(content, str):
            return ("thinking", ts)
        if isinstance(content, list):
            item_types = {
                it.get("type") for it in content if isinstance(it, dict)}
            if "tool_result" in item_types or "text" in item_types:
                return ("thinking", ts)
        return None
    if kind == "assistant" and isinstance(msg, dict):
        content = msg.get("content")
        item_types = {
            it.get("type") for it in content if isinstance(it, dict)
        } if isinstance(content, list) else set()
        if "tool_use" in item_types or msg.get("stop_reason") == "tool_use":
            return ("working", ts)
        if msg.get("stop_reason") in TURN_END_REASONS:
            return ("done", ts)
        return None
    if kind == "system" and obj.get("subtype") == "turn_duration":
        return ("done", ts)
    return None


def parse_hook_line(line: str) -> tuple[str, float] | None:
    """解析钩子事件 JSONL 的一行 `{"ts": epoch, "event": 事件名}` → (状态, 时间戳)。"""
    if not isinstance(line, str):
        return None
    try:
        obj = json.loads(line)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    state = HOOK_EVENT_STATES.get(obj.get("event"))
    ts = obj.get("ts")
    if state is None or isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    ts = float(ts)
    if not math.isfinite(ts):
        return None
    return (state, ts)


def notification_is_waiting(value: object) -> bool:
    """Notification 的 notification_type 是否代表需要用户处理（空 / 缺失按旧格式算等待）。"""
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    text = value.strip()
    return not text or text in WAITING_NOTIFICATION_TYPES


def _clean_session(value: object) -> str:
    """清洗会话标识：去掉控制字符、压缩空白并限制长度；非法返回空串。"""
    if not isinstance(value, str):
        return ""
    text = "".join(ch for ch in value if ch >= " " and ch != "\x7f").strip()
    return text[:128]


def parse_hook_event(line: object) -> HookEvent | None:
    """解析新版钩子事件 JSONL 的一行 → HookEvent；兼容无 session / type 的旧行。"""
    if not isinstance(line, str):
        return None
    try:
        obj = json.loads(line)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    ts = obj.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    ts = float(ts)
    if not math.isfinite(ts):
        return None
    event = obj.get("event")
    if not isinstance(event, str):
        return None
    session = _clean_session(obj.get("session"))
    if event == "PermissionResolved":
        decision = obj.get("decision")
        effect = (PERMISSION_RESOLVED_EFFECTS.get(decision)
                  if isinstance(decision, str) else None)
        if effect is None:
            return None
        return HookEvent(effect, ts, session, event, decision)
    effect = HOOK_EVENT_EFFECTS.get(event)
    if effect is None:
        return None
    ntype = ""
    if event == "Notification":
        raw_type = obj.get("type")
        if not notification_is_waiting(raw_type):
            return None
        if isinstance(raw_type, str):
            ntype = raw_type.strip()
    return HookEvent(effect, ts, session, event, "", ntype)


def _fresh(state: str, ts: float, now: float) -> bool:
    """候选事件是否仍在 TTL 内且时间戳不离谱。"""
    ttl = STATE_TTL_S.get(state)
    if ttl is None:
        return False
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return False
    if math.isnan(ts) or ts > now + FUTURE_TOLERANCE_S:
        return False
    return now - ts <= ttl


def merge_state(candidates: list, now: float) -> str:
    """从多个候选 (状态, 时间戳) 中挑最新且仍在 TTL 内的状态；没有则返回空串。"""
    best_state = ""
    best_ts = None
    for item in candidates or ():
        if not item or len(item) != 2:
            continue
        state, ts = item
        if not isinstance(state, str) or state not in AGENT_STATES:
            continue
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            continue
        if not _fresh(state, ts, now):
            continue
        if best_ts is None or ts > best_ts:
            best_state, best_ts = state, ts
    return best_state


__all__ = [
    "AGENT_STATES",
    "THINKING_TTL_S",
    "WORKING_TTL_S",
    "WAITING_TTL_S",
    "DONE_TTL_S",
    "STATE_TTL_S",
    "HOOK_EVENT_STATES",
    "HOOK_EVENTS",
    "INSTALLED_HOOK_EVENTS",
    "HOOK_EVENT_TIMEOUTS",
    "HOOK_EVENT_EFFECTS",
    "PERMISSION_RESOLVED_EFFECTS",
    "WAITING_NOTIFICATION_TYPES",
    "SESSION_IDLE_S",
    "SESSION_PRUNE_S",
    "MAX_TRACKED_SESSIONS",
    "HOOK_MARKER",
    "FUTURE_TOLERANCE_S",
    "TURN_END_REASONS",
    "HookEvent",
    "normalize_state",
    "parse_iso_ts",
    "parse_transcript_line",
    "parse_hook_line",
    "notification_is_waiting",
    "parse_hook_event",
    "merge_state",
]