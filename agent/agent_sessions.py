# -*- coding: utf-8 -*-
"""AI Agent 多会话状态存储（纯逻辑）：按 Claude Code 会话分别维护状态，再按优先级汇总。

设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 只保存「状态 + 时间戳 + 来源」，不保存消息正文；非法输入一律忽略返回 False。
- 持续规则：thinking / working 保持到下一事件（30 分钟无活动才失效）；waiting 保持到
  被 PermissionResolved / 同会话新事件 / SessionEnd 解除（24 小时无活动清理）；done 仅
  展示 20 秒。SessionEnd 留下 tombstone，只有更晚的事件才能让该会话复活。
"""

from __future__ import annotations

import math
import re
import time
from typing import NamedTuple

import agent.agent_state as agent_state  # Agent 状态取值、HookEvent 与持续时长常量

# 状态优先级（等待确认 > 忙碌 > 思考 > 刚完成）
STATE_PRIORITY = {"waiting": 3, "working": 2, "thinking": 1, "done": 0}
# 状态中文名（摘要 / 会话列表展示用）
STATE_LABELS = {
    "waiting": "等待确认",
    "working": "忙碌",
    "thinking": "思考",
    "done": "刚完成",
}
# 桌宠常驻气泡文案（单会话时）；多会话用 format_summary 汇总
BUBBLE_LABELS = {
    "thinking": "思考中…",
    "working": "忙碌中…",
    "waiting": "等你确认！",
    "done": "刚完成",
}
# 来源中文名（摘要 / 状态快照）
SOURCE_LABELS = {
    "transcript": "会话文件",
    "hook": "钩子事件",
    "resolved": "确认结果",
    "permission_request": "权限请求",
    "session_end": "会话结束",
}
# 同时间戳下的优先级：权限结果 / 会话结束 > 会话文件 > 普通钩子 > 权限请求
SOURCE_PRECEDENCE = {
    "session_end": 4,
    "resolved": 4,
    "transcript": 3,
    "hook": 2,
    "permission_request": 1,
}
# 摘要里状态的展示顺序
SUMMARY_ORDER = ("waiting", "working", "thinking", "done")

# 会话 / 项目标识长度上限
SESSION_MAX_CHARS = 128
PROJECT_MAX_CHARS = 80
SHORT_ID_CHARS = 8

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


class SessionRef(NamedTuple):
    """从会话记录路径推导出的 (会话 id, 项目名)。"""

    session: str
    project: str


def _clean_text(value: object, max_chars: int) -> str:
    """去掉控制字符与首尾空白并限制长度；非法返回空串。"""
    if not isinstance(value, str):
        return ""
    text = _CTRL_RE.sub("", value).strip()
    return text[:max_chars]


def _finite(value: object) -> float | None:
    """有限数值 → float；bool / 非数值 / NaN / inf 返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    return num if math.isfinite(num) else None


def _has_projects_marker(dirs: list[str]) -> bool:
    """目录片段里是否出现 Claude Code 的 projects 标记目录。"""
    return any(d.lower() == "projects" for d in dirs)


def _project_from(dirs: list[str]) -> str:
    """从目录片段里找 projects/<项目> 的项目名；找不到退回最后一级目录名。"""
    for idx in range(len(dirs) - 1, -1, -1):
        if dirs[idx].lower() == "projects":
            if idx + 1 < len(dirs):
                return _clean_text(dirs[idx + 1], PROJECT_MAX_CHARS)
            return ""
    return _clean_text(dirs[-1], PROJECT_MAX_CHARS) if dirs else ""


def session_ref_from_path(path: object) -> SessionRef:
    """从 Claude Code 会话记录路径推导 (会话 id, 项目名)。

    - 主会话 `.../projects/<project>/<session>.jsonl` → session = 文件 stem
    - 子代理 `.../projects/<project>/<session>/subagents/agent-*.jsonl` → 归属父会话
    - 兼容 Windows 反斜杠；非法 / 空路径返回 ("", "")。
    """
    if not isinstance(path, str) or not path.strip():
        return SessionRef("", "")
    parts = [p for p in re.split(r"[\\/]+", path.strip()) if p and p != "."]
    if not parts:
        return SessionRef("", "")
    name = parts[-1]
    if len(parts) >= 2 and parts[-2].lower() == "subagents":
        if len(parts) < 4:
            return SessionRef("", "")
        session = _clean_text(parts[-3], SESSION_MAX_CHARS)
        if not session or session.lower() == "subagents":
            return SessionRef("", "")
        dirs = parts[:-3]
        project = _project_from(dirs)
        if _has_projects_marker(dirs) and not project:
            return SessionRef("", "")
        return SessionRef(session, project)
    if not name.lower().endswith(".jsonl"):
        return SessionRef("", "")
    session = _clean_text(name[:-6], SESSION_MAX_CHARS)
    if not session:
        return SessionRef("", "")
    return SessionRef(session, _project_from(parts[:-1]))


def short_session_id(session: object, length: int = SHORT_ID_CHARS) -> str:
    """会话 id 的前若干位（摘要 / 状态快照展示用）。"""
    text = _clean_text(session, SESSION_MAX_CHARS)
    return text[:max(1, int(length))]


def format_summary(counts: dict) -> str:
    """把各状态计数拼成摘要，例如「4 个活跃会话：1 等待确认 · 2 忙碌 · 1 思考」。"""
    if not isinstance(counts, dict):
        return ""
    safe = {state: counts.get(state, 0) for state in SUMMARY_ORDER}
    total = sum(v for v in safe.values() if isinstance(v, int) and v > 0)
    if total <= 0:
        return ""
    parts = [f"{safe[state]} {STATE_LABELS[state]}"
             for state in SUMMARY_ORDER if isinstance(safe[state], int) and safe[state] > 0]
    return f"{total} 个活跃会话：" + " · ".join(parts)


def bubble_text(state: object, counts: object = None) -> str:
    """桌宠常驻状态气泡文案；无/未知状态返回空串。

    单个活跃会话（或 counts 缺失 / 非法）→「思考中…」；
    多个活跃会话 →「3 个活跃会话：1 等待确认 · 2 忙碌」（复用 format_summary）。
    """
    if not isinstance(state, str) or state not in STATE_LABELS:
        return ""
    active = 0
    if isinstance(counts, dict):
        for value in counts.values():
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                active += value
    if active > 1:
        summary = format_summary(counts)
        if summary:
            return summary
    return BUBBLE_LABELS.get(state, STATE_LABELS[state])


class SessionRecord:
    """单个会话的状态记录。"""

    __slots__ = ("session", "project", "state", "state_ts",
                 "last_activity_ts", "source", "last_key", "ended_ts")

    def __init__(self, session: str):
        self.session = session
        self.project = ""
        self.state = ""
        self.state_ts = 0.0
        self.last_activity_ts = 0.0
        self.source = ""
        self.last_key = (-1.0, -1)
        self.ended_ts: float | None = None


def _is_active(rec: SessionRecord, now: float) -> bool:
    """记录在 now 时刻是否仍应展示（按状态各自的持续规则）。"""
    state = rec.state
    if state == "done":
        return now - rec.state_ts <= agent_state.DONE_TTL_S
    if state == "waiting":
        return now - rec.last_activity_ts <= agent_state.SESSION_PRUNE_S
    if state in ("thinking", "working"):
        return now - rec.last_activity_ts <= agent_state.SESSION_IDLE_S
    return False


class SessionStore:
    """多会话 Agent 状态存储：apply 单条事件、按优先级聚合、清理过期记录。"""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._records: dict[str, SessionRecord] = {}

    def _now(self, now: float | None) -> float:
        if now is None:
            return float(self._clock())
        return float(now)

    def clear(self) -> None:
        """清空全部记录。"""
        self._records.clear()

    def __len__(self) -> int:
        return len(self._records)

    def apply(self, session: object, effect: object, ts: object, *,
              source: str = "hook", project: object = "",
              now: float | None = None) -> bool:
        """应用一条事件；非法、乱序、已被 SessionEnd 结束的旧事件返回 False。"""
        if not isinstance(effect, str):
            return False
        if effect != "clear" and effect not in agent_state.AGENT_STATES:
            return False
        ts_val = _finite(ts)
        if ts_val is None or ts_val < 0:
            return False
        prec = SOURCE_PRECEDENCE.get(source)
        if prec is None:
            return False
        try:
            now_val = self._now(now)
        except Exception:
            return False
        if ts_val > now_val + agent_state.FUTURE_TOLERANCE_S:
            return False
        sid = _clean_text(session, SESSION_MAX_CHARS)
        key = (ts_val, prec)
        rec = self._records.get(sid)
        if rec is not None:
            if key <= rec.last_key:
                return False
            if rec.ended_ts is not None and ts_val <= rec.ended_ts:
                return False
        if rec is None:
            rec = SessionRecord(sid)
        clean_project = _clean_text(project, PROJECT_MAX_CHARS)
        if clean_project:
            rec.project = clean_project
        rec.last_key = key
        rec.state_ts = ts_val
        rec.last_activity_ts = ts_val
        if effect == "clear":
            rec.ended_ts = ts_val
            rec.state = ""
            rec.source = "session_end"
        else:
            rec.ended_ts = None
            rec.state = effect
            rec.source = source
        self._records[sid] = rec
        self._enforce_cap()
        return True

    def apply_event(self, event: agent_state.HookEvent,
                    project: object = "", now: float | None = None) -> bool:
        """应用一条解析好的钩子事件（含 PermissionResolved / SessionEnd）。"""
        if not isinstance(event, agent_state.HookEvent):
            return False
        source = _event_source(event.event)
        effect = "clear" if event.event == "SessionEnd" else event.effect
        return self.apply(event.session, effect, event.ts, source=source,
                          project=project, now=now)

    def apply_transcript(self, session: object, state: object, ts: object,
                         project: object = "", now: float | None = None) -> bool:
        """应用一条会话记录行解析出的 (状态, 时间戳)。"""
        return self.apply(session, state, ts, source="transcript",
                          project=project, now=now)

    def _enforce_cap(self) -> None:
        """记录数超过上限时，丢弃最久没有活动的会话。"""
        overflow = len(self._records) - agent_state.MAX_TRACKED_SESSIONS
        if overflow <= 0:
            return
        oldest = sorted(
            self._records.values(),
            key=lambda r: (r.last_activity_ts, r.session))[:overflow]
        for rec in oldest:
            self._records.pop(rec.session, None)

    def prune(self, now: float | None = None) -> int:
        """删除已过期 / 已结束太久的记录；返回删除数量。"""
        try:
            now_val = self._now(now)
        except Exception:
            return 0
        removed = 0
        for sid, rec in list(self._records.items()):
            if rec.ended_ts is not None:
                expired = now_val - rec.ended_ts > agent_state.SESSION_PRUNE_S
            else:
                expired = not _is_active(rec, now_val)
            if expired:
                self._records.pop(sid, None)
                removed += 1
        return removed

    def ended_sessions(self, now: float | None = None) -> list[str]:
        """仍在 tombstone 保留期内的已结束会话 id 列表。"""
        try:
            now_val = self._now(now)
        except Exception:
            return []
        found = []
        for sid, rec in self._records.items():
            if rec.ended_ts is None or not sid:
                continue
            if now_val - rec.ended_ts <= agent_state.SESSION_PRUNE_S:
                found.append(sid)
        found.sort()
        return found

    def aggregate(self, now: float | None = None) -> dict | None:
        """按优先级汇总当前状态；没有活跃会话返回 None。"""
        try:
            now_val = self._now(now)
        except Exception:
            return None
        best = None
        for rec in self._records.values():
            if not _is_active(rec, now_val):
                continue
            rank = (STATE_PRIORITY[rec.state], rec.state_ts, rec.session)
            if best is None or rank > best[0]:
                best = (rank, rec)
        if best is None:
            return None
        rec = best[1]
        return {
            "state": rec.state,
            "source": rec.source,
            "session": rec.session,
            "project": rec.project,
            "age_s": max(0.0, now_val - rec.state_ts),
        }

    def state(self, now: float | None = None) -> str:
        """当前聚合状态（"" 表示没有活跃会话）。"""
        agg = self.aggregate(now)
        return agg["state"] if agg else ""

    def snapshot(self, now: float | None = None) -> list[dict]:
        """所有活跃会话的列表，按 优先级 → 状态时间 → 会话 id 排序。"""
        try:
            now_val = self._now(now)
        except Exception:
            return []
        rows = []
        for rec in self._records.values():
            if not _is_active(rec, now_val):
                continue
            rows.append(rec)
        rows.sort(key=lambda r: (-STATE_PRIORITY[r.state], -r.state_ts, r.session))
        return [{
            "session": rec.session,
            "project": rec.project,
            "state": rec.state,
            "source": rec.source,
            "age_s": max(0.0, now_val - rec.state_ts),
            "activity_age_s": max(0.0, now_val - rec.last_activity_ts),
        } for rec in rows]

    def counts(self, now: float | None = None) -> dict:
        """各状态活跃会话数量（四个状态键总是存在）。"""
        result = {state: 0 for state in SUMMARY_ORDER}
        try:
            now_val = self._now(now)
        except Exception:
            return result
        for rec in self._records.values():
            if _is_active(rec, now_val):
                result[rec.state] += 1
        return result

    def summary(self, now: float | None = None) -> str:
        """多会话摘要文案（没有活跃会话时返回空串）。"""
        return format_summary(self.counts(now))


def _event_source(event: object) -> str:
    """钩子事件名 → 来源 / 优先级键；未知事件按普通钩子处理。"""
    if event == "PermissionResolved":
        return "resolved"
    if event == "SessionEnd":
        return "session_end"
    if event == "PermissionRequest":
        return "permission_request"
    return "hook"


def event_precedence(event: object) -> int:
    """钩子事件名 → 同时间戳下的优先级（未知事件按普通钩子）。"""
    return SOURCE_PRECEDENCE.get(_event_source(event), SOURCE_PRECEDENCE["hook"])


__all__ = [
    "STATE_PRIORITY",
    "STATE_LABELS",
    "BUBBLE_LABELS",
    "SOURCE_LABELS",
    "SOURCE_PRECEDENCE",
    "SUMMARY_ORDER",
    "SESSION_MAX_CHARS",
    "PROJECT_MAX_CHARS",
    "SHORT_ID_CHARS",
    "SessionRef",
    "session_ref_from_path",
    "short_session_id",
    "format_summary",
    "bubble_text",
    "event_precedence",
    "SessionRecord",
    "SessionStore",
]
