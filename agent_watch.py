# -*- coding: utf-8 -*-
"""AI Agent 观察器：轮询 Claude Code 本地会话文件与钩子事件，按会话分别推导 Agent 状态。

设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 轮询只读本地文件（`~/.claude/projects/**/*.jsonl` 与本地钩子事件文件），不联网；
  只有用户点击「安装钩子」时才写 `~/.claude/settings.json`（先备份、可卸载）。
- 多会话：每个会话记录文件（含子代理归属父会话）与钩子事件按会话分别入库，再按优先级汇总；
  状态持续规则由 `agent_sessions.SessionStore` 统一维护。
- 权限确认：`AgentInbox` 维护桌宠心跳、扫描待确认请求并写回用户决定；只有
  「已启用 + 打开确认 + 桌宠可见（set_ui_attached）」时才写心跳。
- `poll()` 永不抛异常：出错时退回空状态并把原因写进 `error`。
"""

from __future__ import annotations

import glob
import os
import tempfile
import time

import agent_hooks  # Claude Code 钩子安装 / 卸载与脚本内容
import agent_permission  # 权限确认协议：心跳、请求 / 响应与清理
import agent_sessions  # 多会话状态存储与聚合
import agent_state  # Agent 状态解析（会话行 / 钩子事件）

# 配置：默认关闭；confirm 为「在桌宠旁弹出权限确认框」，默认也关闭
DEFAULT_CONFIG = {"enabled": False, "confirm": False}

# 钩子事件文件（位于 momoyu 数据目录）
EVENTS_FILE_NAME = agent_hooks.EVENTS_FILE_NAME
# 单次增量读取 / 首次 tail 的最大字节数
TRANSCRIPT_TAIL_BYTES = 65536
# 钩子事件文件超过该大小时截断，只保留最后若干行
EVENTS_MAX_BYTES = 262144
EVENTS_KEEP_LINES = 50
# 旧版单事件超时常量（保留兼容；实际安装用 agent_state.HOOK_EVENT_TIMEOUTS）
HOOK_TIMEOUT_S = 5
# 只跟踪最近 24 小时内修改过的会话记录文件，最多 64 个
TRANSCRIPT_FRESH_S = 86400.0
MAX_TRANSCRIPT_FILES = 64
# 会话记录行在同时间戳下的优先级
_TRANSCRIPT_PRECEDENCE = agent_sessions.SOURCE_PRECEDENCE["transcript"]

# 钩子脚本与安装函数（重导出，兼容旧调用方）
HOOK_SCRIPT = agent_hooks.HOOK_SCRIPT
find_node = agent_hooks.find_node
hook_command = agent_hooks.hook_command
hooks_installed = agent_hooks.hooks_installed
legacy_hooks_present = agent_hooks.legacy_hooks_present
install_hooks = agent_hooks.install_hooks
uninstall_hooks = agent_hooks.uninstall_hooks


def clean_config(raw: object) -> dict:
    """归一化 agent_watch 配置：只保留 enabled / confirm 布尔，非法 / 缺省为关闭。"""
    data = raw if isinstance(raw, dict) else {}
    return {
        "enabled": data.get("enabled") is True,
        "confirm": data.get("confirm") is True,
    }


def claude_dir(home: str | None = None) -> str:
    """Claude Code 配置目录：优先 CLAUDE_CONFIG_DIR 环境变量，否则 <home>/.claude。"""
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    if env:
        return env
    base = home if home else os.path.expanduser("~")
    return os.path.join(base, ".claude")


def claude_settings_path(home: str | None = None) -> str:
    """Claude Code 用户级 settings.json 路径。"""
    return os.path.join(claude_dir(home), "settings.json")


def transcript_paths(home: str | None = None) -> list[str]:
    """列出 Claude Code 会话记录文件（主会话 + 子代理会话）。"""
    projects = os.path.join(claude_dir(home), "projects")
    patterns = (
        os.path.join(projects, "*", "*.jsonl"),
        os.path.join(projects, "*", "*", "subagents", "*.jsonl"),
    )
    found: list[str] = []
    for pattern in patterns:
        try:
            found.extend(glob.glob(pattern))
        except OSError:
            continue
    return found


def read_tail(path: str, max_bytes: int = TRANSCRIPT_TAIL_BYTES) -> list[str]:
    """从文件末尾读取最多 max_bytes 字节，返回完整行列表；跨窗口的首行残片丢弃。"""
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        start = max(0, size - max_bytes)
        fh.seek(start)
        data = fh.read()
    lines = data.decode("utf-8", errors="replace").splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    return lines


def read_last_event(events_path: str) -> tuple[str, float] | None:
    """读取钩子事件文件最后一条有效事件（旧 API）；文件不存在 / 全是非法行返回 None。"""
    try:
        lines = read_tail(events_path, 8192)
    except OSError:
        return None
    for line in reversed(lines):
        parsed = agent_state.parse_hook_line(line)
        if parsed:
            return parsed
    return None


def _write_atomic(path: str, data: bytes) -> None:
    """先写同目录临时文件再替换，避免写一半留下损坏文件。"""
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".momoyu-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class AgentWatcher:
    """轮询本地 Claude Code 会话与钩子事件，按会话推导并聚合当前 Agent 状态。

    cfg 可传配置 dict，或返回 dict 的无参 callable（每次 poll 读取，设置页开关即时生效）。
    poll() 永不抛异常；未启用或出错时返回空串。
    """

    def __init__(self, data_dir: str, cfg=None, home: str | None = None,
                 clock=time.time):
        self._data_dir = data_dir
        self._cfg = cfg if callable(cfg) else (lambda: cfg)
        self._home = home
        self._clock = clock
        self._store = agent_sessions.SessionStore(clock=clock)
        self._inbox = agent_permission.AgentInbox(data_dir, clock=clock)
        self._cursors: dict[str, dict] = {}
        self._session_files: dict[str, str] = {}
        self._session_projects: dict[str, str] = {}
        self._events_offset = 0
        self._ui_attached = False
        self.state = ""
        self.source = ""
        self.age_s: float | None = None
        self.file = ""
        self.error = ""

    # ---- 路径 / 配置 ----
    def data_dir(self) -> str:
        """momoyu 数据目录（钩子脚本与事件文件所在目录）。"""
        return self._data_dir

    def events_path(self) -> str:
        """本机钩子事件文件路径。"""
        return os.path.join(self._data_dir, EVENTS_FILE_NAME)

    def script_path(self) -> str:
        """钩子脚本路径（安装时写入数据目录）。"""
        return os.path.join(self._data_dir, agent_state.HOOK_MARKER)

    def inbox(self) -> agent_permission.AgentInbox:
        """权限确认收件箱（心跳 / 请求 / 响应）。"""
        return self._inbox

    def set_ui_attached(self, attached: bool) -> None:
        """设置桌宠确认面板当前是否附着（由 AgentBridge 每次 poll 前更新）。"""
        self._ui_attached = bool(attached)

    def _enabled(self) -> bool:
        try:
            return bool(clean_config(self._cfg()).get("enabled"))
        except Exception:
            return False

    def _confirm(self) -> bool:
        try:
            return bool(clean_config(self._cfg()).get("confirm"))
        except Exception:
            return False

    # ---- 轮询 ----
    def poll(self) -> str:
        """轮询一次并返回聚合后的 Agent 状态：""/"thinking"/"working"/"waiting"/"done"。"""
        try:
            now = self._clock()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self._clear()
            return ""
        if not self._enabled():
            self._reset_disabled()
            self._safe_cleanup(now)
            return ""
        try:
            events = self._poll_transcripts(now)
            events.extend(self._poll_hooks())
            self._apply_events(events, now)
            self._store.prune(now)
            self._sync_heartbeat(now)
            self._safe_cleanup(now)
            agg = self._store.aggregate(now)
            if agg:
                self.state = agg["state"]
                self.source = agg["source"]
                self.age_s = agg["age_s"]
            else:
                self._clear()
            self.error = ""
            return self.state
        except Exception as exc:  # 观察器不影响桌宠主流程
            self.error = f"{type(exc).__name__}: {exc}"
            self._clear()
            return ""

    def _clear(self) -> None:
        self.state = ""
        self.source = ""
        self.age_s = None

    def _reset_disabled(self) -> None:
        """未启用时清空状态、跳过旧事件并撤销心跳。"""
        self._clear()
        self.file = ""
        self._store.clear()
        self._cursors.clear()
        self._session_files.clear()
        self._session_projects.clear()
        try:
            self._events_offset = os.path.getsize(self.events_path())
        except OSError:
            self._events_offset = 0
        self._ui_attached = False
        self._inbox.offline()

    def _select_transcripts(self, now: float) -> list[tuple[float, str]]:
        """挑出最近 24 小时内修改过的会话记录文件，按修改时间倒序最多 64 个。"""
        try:
            paths = transcript_paths(self._home)
        except Exception:
            return []
        fresh: list[tuple[float, str]] = []
        for path in paths:
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if now - mtime > TRANSCRIPT_FRESH_S:
                continue
            fresh.append((mtime, path))
        fresh.sort(reverse=True)
        return fresh[:MAX_TRANSCRIPT_FILES]

    def _poll_transcripts(self, now: float) -> list[tuple]:
        """增量读取所有活跃会话文件，返回待入库的 (ts, 优先级, 类型, ...) 事件。"""
        selected = self._select_transcripts(now)
        self.file = selected[0][1] if selected else ""
        active = {path for _mtime, path in selected}
        for path in list(self._cursors):
            if path not in active:
                self._cursors.pop(path, None)
        self._session_files = {}
        self._session_projects = {}
        events: list[tuple] = []
        for _mtime, path in selected:
            ref = agent_sessions.session_ref_from_path(path)
            if not ref.session:
                continue
            self._session_files[ref.session] = path
            if ref.project:
                self._session_projects[ref.session] = ref.project
            cursor = self._cursors.get(path)
            if cursor is None:
                cursor = {"offset": 0, "skip_partial": False}
                self._cursors[path] = cursor
            for line in self._read_new_lines(path, cursor):
                parsed = agent_state.parse_transcript_line(line)
                if parsed:
                    state, ts = parsed
                    events.append((ts, _TRANSCRIPT_PRECEDENCE, "transcript",
                                   ref.session, state, ref.project))
        return events

    def _read_new_lines(self, path: str, cursor: dict) -> list[str]:
        """从游标 offset 起读取完整新行（首行残片丢弃），并推进游标。"""
        try:
            size = os.path.getsize(path)
        except OSError:
            return []
        if size < cursor["offset"]:
            cursor["offset"] = 0
            cursor["skip_partial"] = False
        if cursor["offset"] == 0 and size > TRANSCRIPT_TAIL_BYTES:
            cursor["offset"] = size - TRANSCRIPT_TAIL_BYTES
            cursor["skip_partial"] = True
        if size - cursor["offset"] > TRANSCRIPT_TAIL_BYTES:
            cursor["offset"] = size - TRANSCRIPT_TAIL_BYTES
            cursor["skip_partial"] = True
        if size <= cursor["offset"]:
            return []
        try:
            with open(path, "rb") as fh:
                fh.seek(cursor["offset"])
                data = fh.read(size - cursor["offset"])
        except OSError:
            return []
        if cursor["skip_partial"]:
            nl = data.find(b"\n")
            if nl < 0:
                return []
            cursor["offset"] += nl + 1
            data = data[nl + 1:]
            cursor["skip_partial"] = False
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        complete = data[:cut + 1]
        cursor["offset"] += len(complete)
        return complete.decode("utf-8", errors="replace").splitlines()

    def _poll_hooks(self) -> list[tuple]:
        """从事件文件游标起增量读取全部新行（文件过大时先截断）。"""
        path = self.events_path()
        try:
            size = os.path.getsize(path)
        except OSError:
            return []
        if size > EVENTS_MAX_BYTES:
            self._truncate_events(path)
            self._events_offset = 0
            try:
                size = os.path.getsize(path)
            except OSError:
                return []
        if size < self._events_offset:
            self._events_offset = 0
        if size <= self._events_offset:
            return []
        try:
            with open(path, "rb") as fh:
                fh.seek(self._events_offset)
                data = fh.read(size - self._events_offset)
        except OSError:
            return []
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        complete = data[:cut + 1]
        self._events_offset += len(complete)
        events: list[tuple] = []
        for line in complete.decode("utf-8", errors="replace").splitlines():
            ev = agent_state.parse_hook_event(line)
            if ev is not None:
                events.append((ev.ts, agent_sessions.event_precedence(ev.event),
                               "hook", ev))
        return events

    def _truncate_events(self, path: str) -> None:
        """钩子事件文件过大时只保留最后若干行，避免无限增长。"""
        try:
            lines = read_tail(path, EVENTS_MAX_BYTES)
            keep = lines[-EVENTS_KEEP_LINES:]
            payload = "".join(line + "\n" for line in keep).encode("utf-8")
            _write_atomic(path, payload)
        except OSError:
            pass

    def _apply_events(self, events: list[tuple], now: float) -> None:
        """按 (时间戳, 优先级) 排序后逐条写入会话状态存储。"""
        events.sort(key=lambda item: (item[0], item[1]))
        for item in events:
            if item[2] == "transcript":
                _ts, _prec, _kind, session, state, project = item
                self._store.apply_transcript(session, state, item[0],
                                             project, now=now)
            else:
                ev = item[3]
                project = self._session_projects.get(ev.session, "")
                self._store.apply_event(ev, project=project, now=now)

    def _sync_heartbeat(self, now: float) -> None:
        """仅在桌宠确认面板附着且打开了确认开关时写心跳，否则立即删除。"""
        if self._ui_attached and self._confirm():
            self._inbox.heartbeat(now)
        else:
            self._inbox.offline()

    def _safe_cleanup(self, now: float) -> None:
        """清理过期请求 / 孤儿响应 / 残留心跳；失败不影响轮询。"""
        try:
            self._inbox.cleanup(now)
        except Exception:
            pass

    # ---- 权限确认 ----
    def pending_requests(self) -> list[dict]:
        """待用户确认的请求列表（未启用 / 未打开确认 / 出错时返回空列表）。"""
        if not self._enabled() or not self._confirm():
            return []
        try:
            return self._inbox.pending(self._clock())
        except Exception:
            return []

    def respond_request(self, req: object, decision: object) -> bool:
        """写回用户决定（allow / deny / defer）；未启用或未打开确认时不写任何文件。"""
        if not self._enabled() or not self._confirm():
            return False
        if not isinstance(decision, str) or decision not in agent_permission.DECISIONS:
            return False
        try:
            now = self._clock()
        except Exception:
            return False
        return self._inbox.respond(req, decision, now)

    # ---- 设置页状态 ----
    def _session_rows(self, now: float) -> list[dict]:
        """活跃会话展示行：在存储快照上补充短 id / 标签 / 状态中文名 / 文件路径。"""
        rows = []
        for item in self._store.snapshot(now):
            sid = item["session"]
            short = agent_sessions.short_session_id(sid)
            project = item["project"]
            if project and short:
                label = f"{project} · {short}"
            else:
                label = project or short or "会话"
            row = dict(item)
            row.update({
                "id": sid,
                "short_id": short,
                "label": label,
                "state_label": agent_sessions.STATE_LABELS.get(
                    item["state"], item["state"]),
                "source_label": agent_sessions.SOURCE_LABELS.get(
                    item["source"], item["source"]),
                "file": self._session_files.get(sid, ""),
            })
            rows.append(row)
        return rows

    def status(self) -> dict:
        """给设置页展示用：开关、聚合状态、多会话摘要 / 列表与确认附着状态。"""
        enabled = self._enabled()
        confirm = self._confirm()
        try:
            now = self._clock()
            counts = self._store.counts(now)
            sessions = self._session_rows(now)
            summary = agent_sessions.format_summary(counts)
        except Exception:
            counts = {state: 0 for state in agent_sessions.SUMMARY_ORDER}
            sessions = []
            summary = ""
        pending = 0
        if enabled and confirm:
            try:
                pending = len(self._inbox.pending(self._clock()))
            except Exception:
                pending = 0
        return {
            "enabled": enabled,
            "confirm": confirm,
            "state": self.state,
            "source": self.source,
            "age_s": self.age_s,
            "file": self.file,
            "error": self.error,
            "ui_attached": self._ui_attached,
            "counts": counts,
            "active_count": sum(counts.values()),
            "summary": summary,
            "sessions": sessions,
            "pending": pending,
        }


__all__ = [
    "DEFAULT_CONFIG",
    "EVENTS_FILE_NAME",
    "TRANSCRIPT_TAIL_BYTES",
    "EVENTS_MAX_BYTES",
    "EVENTS_KEEP_LINES",
    "HOOK_TIMEOUT_S",
    "TRANSCRIPT_FRESH_S",
    "MAX_TRANSCRIPT_FILES",
    "HOOK_SCRIPT",
    "clean_config",
    "claude_dir",
    "claude_settings_path",
    "transcript_paths",
    "read_tail",
    "read_last_event",
    "AgentWatcher",
    "find_node",
    "hook_command",
    "hooks_installed",
    "legacy_hooks_present",
    "install_hooks",
    "uninstall_hooks",
]
