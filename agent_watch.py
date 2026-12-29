# -*- coding: utf-8 -*-
"""AI Agent 观察器：轮询 Claude Code 本地会话文件与钩子事件，推导当前 Agent 状态；负责 Claude Code 钩子的安装 / 卸载。

设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 轮询只读本地文件（`~/.claude/projects/**/*.jsonl` 与本地钩子事件文件），不联网；
  只有用户点击「安装钩子」时才写 `~/.claude/settings.json`（先备份、可卸载）。
- `poll()` 永不抛异常：出错时退回空状态并把原因写进 `error`。
"""

from __future__ import annotations

import copy
import glob
import json
import os
import shutil
import tempfile
import time

import agent_state  # Agent 状态解析与合并（纯逻辑）

# 配置：默认关闭，由用户在设置页手动开启
DEFAULT_CONFIG = {"enabled": False}

# 钩子事件文件（位于 momoyu 数据目录）
EVENTS_FILE_NAME = "agent_hook_events.jsonl"
# 单次增量读取 / 首次 tail 的最大字节数
TRANSCRIPT_TAIL_BYTES = 65536
# 钩子事件文件超过该大小时截断，只保留最后若干行
EVENTS_MAX_BYTES = 262144
EVENTS_KEEP_LINES = 50
# 写入 settings.json 的钩子命令超时（秒）
HOOK_TIMEOUT_S = 5

# 安装到数据目录的 Node 钩子脚本（无依赖 ESM）：stdin 读事件 JSON，追加一行到事件文件
HOOK_SCRIPT = """// momoyu AI Agent 钩子：把 Claude Code 事件追加到本地事件文件（不联网）
// 用法：node momoyu-agent-hook.mjs <事件名> <事件文件路径>；事件 JSON 由 stdin 传入
import fs from "node:fs";

const event = process.argv[2] || "Unknown";
const out = process.argv[3] || "";
let session = "";
try {
  if (!process.stdin.isTTY) {
    const raw = fs.readFileSync(0, "utf8");
    try {
      session = String(JSON.parse(raw || "{}").session_id || "");
    } catch {
      session = "";
    }
  }
} catch {
  session = "";
}
try {
  if (out) {
    fs.appendFileSync(out, JSON.stringify({
      ts: Date.now() / 1000, event, session,
    }) + "\\n");
  }
} catch {
  // 写失败不影响 Claude Code
}
process.exit(0);
"""


def clean_config(raw: object) -> dict:
    """归一化 agent_watch 配置：只保留 enabled 布尔，非法 / 缺省为关闭。"""
    enabled = raw.get("enabled") if isinstance(raw, dict) else False
    return {"enabled": enabled if isinstance(enabled, bool) else False}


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
    """读取钩子事件文件最后一条有效事件；文件不存在 / 全是非法行返回 None。"""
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
    """轮询本地 Claude Code 会话与钩子事件，推导当前 Agent 状态。

    cfg 可传配置 dict，或返回 dict 的无参 callable（每次 poll 读取，设置页开关即时生效）。
    poll() 永不抛异常；未启用或出错时返回空串。
    """

    def __init__(self, data_dir: str, cfg=None, home: str | None = None,
                 clock=time.time):
        self._data_dir = data_dir
        self._cfg = cfg if callable(cfg) else (lambda: cfg)
        self._home = home
        self._clock = clock
        self._tr = {"path": "", "offset": 0, "latest": None}
        self.state = ""
        self.source = ""
        self.age_s: float | None = None
        self.file = ""
        self.error = ""

    # ---- 路径 ----
    def data_dir(self) -> str:
        """momoyu 数据目录（钩子脚本与事件文件所在目录）。"""
        return self._data_dir

    def events_path(self) -> str:
        """本机钩子事件文件路径。"""
        return os.path.join(self._data_dir, EVENTS_FILE_NAME)

    def script_path(self) -> str:
        """钩子脚本路径（安装时写入数据目录）。"""
        return os.path.join(self._data_dir, agent_state.HOOK_MARKER)

    def _enabled(self) -> bool:
        try:
            return bool(clean_config(self._cfg()).get("enabled"))
        except Exception:
            return False

    # ---- 轮询 ----
    def poll(self) -> str:
        """轮询一次并返回当前 Agent 状态：""/"thinking"/"working"/"waiting"/"done"。"""
        if not self._enabled():
            self._clear()
            return ""
        try:
            now = self._clock()
            tr = self._poll_transcript()
            hook = self._poll_hooks()
            state = agent_state.merge_state([tr, hook], now)
            self._apply(state, tr, hook, now)
            self.error = ""
            return state
        except Exception as exc:  # 观察器不影响桌宠主流程
            self.error = f"{type(exc).__name__}: {exc}"
            self._clear()
            return ""

    def _clear(self) -> None:
        self.state = ""
        self.source = ""
        self.age_s = None

    def _apply(self, state: str, tr, hook, now: float) -> None:
        """记录状态、来源与事件年龄（同状态时取时间戳更新者）。"""
        best = None
        for label, item in (("transcript", tr), ("hook", hook)):
            if not item or item[0] != state:
                continue
            ts = item[1]
            if best is None or ts > best[2]:
                best = (label, max(0.0, now - ts), ts)
        self.state = state
        self.source = best[0] if best else ""
        self.age_s = best[1] if best else None

    def _poll_transcript(self):
        """增量读取最近修改的会话文件，返回其最新 (状态, 时间戳)。"""
        newest, newest_mtime = "", None
        for path in transcript_paths(self._home):
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if newest_mtime is None or mtime > newest_mtime:
                newest, newest_mtime = path, mtime
        tr = self._tr
        if newest != tr["path"]:
            tr = {"path": newest, "offset": 0, "latest": None}
            self._tr = tr
        self.file = newest
        if not newest:
            return None
        try:
            size = os.path.getsize(newest)
        except OSError:
            return tr["latest"]
        if size < tr["offset"]:
            tr["offset"], tr["latest"] = 0, None
        if size - tr["offset"] > TRANSCRIPT_TAIL_BYTES:
            tr["offset"] = size - TRANSCRIPT_TAIL_BYTES
        if size > tr["offset"]:
            try:
                with open(newest, "rb") as fh:
                    fh.seek(tr["offset"])
                    data = fh.read(size - tr["offset"])
            except OSError:
                return tr["latest"]
            cut = data.rfind(b"\n")
            if cut >= 0:
                complete = data[:cut + 1]
                tr["offset"] += len(complete)
                text = complete.decode("utf-8", errors="replace")
                for line in text.splitlines():
                    parsed = agent_state.parse_transcript_line(line)
                    if parsed and (tr["latest"] is None
                                   or parsed[1] >= tr["latest"][1]):
                        tr["latest"] = parsed
        return tr["latest"]

    def _poll_hooks(self):
        """读取钩子事件文件的最后一条有效事件（文件过大时先截断）。"""
        path = self.events_path()
        try:
            if os.path.getsize(path) > EVENTS_MAX_BYTES:
                self._truncate_events(path)
        except OSError:
            return None
        return read_last_event(path)

    def _truncate_events(self, path: str) -> None:
        """钩子事件文件过大时只保留最后若干行，避免无限增长。"""
        try:
            lines = read_tail(path, EVENTS_MAX_BYTES)
            keep = lines[-EVENTS_KEEP_LINES:]
            payload = "".join(line + "\n" for line in keep).encode("utf-8")
            _write_atomic(path, payload)
        except OSError:
            pass

    # ---- 设置页状态 ----
    def status(self) -> dict:
        """给设置页展示用：是否启用、当前状态、来源、事件年龄与最近会话文件。"""
        return {
            "enabled": self._enabled(),
            "state": self.state,
            "source": self.source,
            "age_s": self.age_s,
            "file": self.file,
            "error": self.error,
        }


# ---------------------------------------------------------------- Claude Code 钩子安装

def find_node() -> str | None:
    """查找 node 可执行文件；找不到返回 None。"""
    try:
        return shutil.which("node") or shutil.which("node.exe")
    except Exception:
        return None


def hook_command(node_path: str, script_path: str, event: str,
                 events_path: str) -> str:
    """生成单条 Claude Code 钩子命令（各参数双引号包裹，兼容带空格路径）。"""
    args = (node_path, script_path, event, events_path)
    return " ".join(f'"{arg}"' for arg in args)


def _hook_entry(command: str) -> dict:
    return {"hooks": [{"type": "command", "command": command,
                       "timeout": HOOK_TIMEOUT_S}]}


def _is_ours(entry: object) -> bool:
    """matcher 组里是否含 momoyu 写入的钩子命令。"""
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return False
    return any(isinstance(item, dict)
               and agent_state.HOOK_MARKER in str(item.get("command", ""))
               for item in entry["hooks"])


def _strip_our_hooks(hooks_section: dict) -> dict:
    """移除 momoyu 写入的钩子命令（保留同组其它命令与其它钩子），清理空列表。"""
    cleaned: dict = {}
    for event, entries in hooks_section.items():
        if not isinstance(entries, list):
            cleaned[event] = entries
            continue
        kept_entries = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
                kept_entries.append(entry)
                continue
            items = entry["hooks"]
            remaining = [
                item for item in items
                if not (isinstance(item, dict)
                        and agent_state.HOOK_MARKER in str(item.get("command", "")))]
            if len(remaining) == len(items):
                kept_entries.append(entry)
            elif remaining:
                kept = dict(entry)
                kept["hooks"] = remaining
                kept_entries.append(kept)
        if kept_entries:
            cleaned[event] = kept_entries
    return cleaned


def _read_settings(settings_path: str) -> tuple[dict | None, str]:
    """读取 settings.json；不存在返回空 dict；损坏 / 非对象返回 (None, 原因)。"""
    if not os.path.exists(settings_path):
        return {}, ""
    try:
        with open(settings_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, f"无法解析 {settings_path}：{exc}"
    if not isinstance(data, dict):
        return None, f"{settings_path} 不是 JSON 对象，未做任何修改"
    return data, ""


def hooks_installed(settings_path: str) -> bool:
    """3 个低频事件里是否都已装好 momoyu 的钩子命令。"""
    data, _err = _read_settings(settings_path)
    if data is None:
        return False
    hooks_section = data.get("hooks")
    if not isinstance(hooks_section, dict):
        return False
    for event in agent_state.HOOK_EVENTS:
        entries = hooks_section.get(event)
        if not isinstance(entries, list) or not any(_is_ours(e) for e in entries):
            return False
    return True


def install_hooks(settings_path: str, data_dir: str) -> tuple[bool, str]:
    """安装 Claude Code 钩子（改 settings.json 前首次备份为 .momoyu.bak；重复安装原地更新）。

    返回 (是否成功, 提示文案)；settings.json 损坏、hooks 非法或找不到 Node.js 时不动原文件。
    """
    node = find_node()
    if not node:
        return (False, "未找到 Node.js：npm 版 momoyu 自带 Node，请确认 node 在 PATH 中")
    data, err = _read_settings(settings_path)
    if data is None:
        return (False, err)
    hooks_section = data.get("hooks")
    if hooks_section is not None and not isinstance(hooks_section, dict):
        return (False, "settings.json 里的 hooks 不是对象，未做任何修改")
    if os.path.exists(settings_path):
        backup = settings_path + ".momoyu.bak"
        if not os.path.exists(backup):
            try:
                shutil.copyfile(settings_path, backup)
            except OSError as exc:
                return (False, f"备份 {settings_path} 失败：{exc}")
    script_path = os.path.join(data_dir, agent_state.HOOK_MARKER)
    events_path = os.path.join(data_dir, EVENTS_FILE_NAME)
    try:
        os.makedirs(data_dir, exist_ok=True)
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(HOOK_SCRIPT)
    except OSError as exc:
        return (False, f"写入钩子脚本失败：{exc}")
    new_hooks = _strip_our_hooks(copy.deepcopy(hooks_section or {}))
    for event in agent_state.HOOK_EVENTS:
        entries = new_hooks.get(event)
        if not isinstance(entries, list):
            entries = []
            new_hooks[event] = entries
        command = hook_command(node, script_path, event, events_path)
        entries.append(_hook_entry(command))
    updated = dict(data)
    updated["hooks"] = new_hooks
    try:
        payload = json.dumps(updated, ensure_ascii=False, indent=2).encode("utf-8")
        os.makedirs(os.path.dirname(settings_path) or ".", exist_ok=True)
        _write_atomic(settings_path, payload)
    except OSError as exc:
        return (False, f"写入 {settings_path} 失败：{exc}")
    return (True, "已安装 Claude Code 钩子（UserPromptSubmit / Notification / Stop）")


def uninstall_hooks(settings_path: str) -> tuple[bool, str]:
    """卸载 momoyu 写入的钩子；只删自己加的条目，其它钩子与设置原样保留。"""
    if not os.path.exists(settings_path):
        return (True, "未发现 Claude Code 设置文件，无需卸载")
    data, err = _read_settings(settings_path)
    if data is None:
        return (False, err)
    hooks_section = data.get("hooks")
    if not isinstance(hooks_section, dict):
        return (True, "没有安装过 momoyu 钩子")
    new_hooks = _strip_our_hooks(copy.deepcopy(hooks_section))
    if new_hooks == hooks_section:
        return (True, "没有安装过 momoyu 钩子")
    updated = dict(data)
    if new_hooks:
        updated["hooks"] = new_hooks
    else:
        updated.pop("hooks", None)
    try:
        payload = json.dumps(updated, ensure_ascii=False, indent=2).encode("utf-8")
        _write_atomic(settings_path, payload)
    except OSError as exc:
        return (False, f"写入 {settings_path} 失败：{exc}")
    return (True, "已卸载 momoyu 写入的 Claude Code 钩子")


__all__ = [
    "DEFAULT_CONFIG",
    "EVENTS_FILE_NAME",
    "TRANSCRIPT_TAIL_BYTES",
    "EVENTS_MAX_BYTES",
    "EVENTS_KEEP_LINES",
    "HOOK_TIMEOUT_S",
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
    "install_hooks",
    "uninstall_hooks",
]