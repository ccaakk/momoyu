# -*- coding: utf-8 -*-
"""Claude Code 钩子安装 / 卸载（纯逻辑）：写 settings.json、生成安装命令。

钩子脚本文本放在 agent_hook_script.HOOK_SCRIPT（独立模块，避免本文件超 800 行）。
设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 只有用户显式点击「安装」才写 ~/.claude/settings.json：首次修改前备份为
  settings.json.momoyu.bak；卸载只删除包含 momoyu-agent-hook.mjs 的条目。
- 钩子脚本只用 Node 内置模块，不联网；权限 / 计划 / 提问确认失败、超时或心跳失联
  一律输出空并 exit 0，把确认交回 Claude Code 原生界面；allow / deny 只能来自
  桌宠面板上的显式点击。
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile

import agent.agent_permission as agent_permission  # 确认协议目录名与最长等待时长
import agent.agent_state as agent_state  # 钩子事件清单、超时与脚本标记
from agent.agent_hook_script import HOOK_SCRIPT  # Node 钩子脚本文本（独立模块）

# 钩子事件文件（位于 momoyu 数据目录）
EVENTS_FILE_NAME = "agent_hook_events.jsonl"
# 需要等待用户在桌宠面板决定的钩子事件（附带确认目录与最长等待秒数）
CONFIRM_HOOK_EVENTS = ("PermissionRequest", "PreToolUse")
# PreToolUse 只在这些工具调用时触发 momoyu 钩子（提问选择；计划批准走 PermissionRequest）
PRETOOL_MATCHER = "AskUserQuestion"


def find_node() -> str | None:
    """查找 node 可执行文件；找不到返回 None。"""
    try:
        return shutil.which("node") or shutil.which("node.exe")
    except Exception:
        return None


def hook_command(node_path: str, script_path: str, event: str,
                 events_path: str, confirm_dir: str = "",
                 wait_s: float | None = None) -> str:
    """生成单条 Claude Code 钩子命令（各参数双引号包裹，兼容带空格路径）。

    PermissionRequest / PreToolUse 事件额外附带确认目录与最长等待秒数（默认 540）。
    """
    args = [node_path, script_path, event, events_path]
    if event in CONFIRM_HOOK_EVENTS:
        args.append(confirm_dir or "")
        wait = agent_permission.MAX_WAIT_S if wait_s is None else wait_s
        args.append(str(int(wait)))
    return " ".join(f'"{arg}"' for arg in args)


def _hook_entry(command: str, timeout: int, matcher: str | None = None) -> dict:
    entry = {"hooks": [{"type": "command", "command": command,
                        "timeout": timeout}]}
    if matcher:
        entry["matcher"] = matcher
    return entry


def _is_ours(entry: object, matcher: str | None = None) -> bool:
    """matcher 组里是否含 momoyu 写入的钩子命令；给定 matcher 时还需 matcher 一致。"""
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return False
    if matcher is not None and entry.get("matcher") != matcher:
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


def hooks_installed(settings_path: str) -> bool:
    """6 个事件里是否都已装好 momoyu 的钩子命令（旧版 3 / 5 事件视为未完整安装）。"""
    data, _err = _read_settings(settings_path)
    if data is None:
        return False
    hooks_section = data.get("hooks")
    if not isinstance(hooks_section, dict):
        return False
    for event in agent_state.INSTALLED_HOOK_EVENTS:
        entries = hooks_section.get(event)
        if not isinstance(entries, list):
            return False
        matcher = PRETOOL_MATCHER if event == "PreToolUse" else None
        if not any(_is_ours(e, matcher) for e in entries):
            return False
    return True


def partial_hooks_present(settings_path: str) -> bool:
    """是否存在任意未完整安装的 momoyu 钩子条目（旧版 3 事件或 5 事件等）。"""
    data, _err = _read_settings(settings_path)
    if data is None:
        return False
    hooks_section = data.get("hooks")
    if not isinstance(hooks_section, dict):
        return False
    for entries in hooks_section.values():
        if isinstance(entries, list) and any(_is_ours(e) for e in entries):
            return True
    return False


def legacy_hooks_present(settings_path: str) -> bool:
    """是否装有 momoyu 写入的旧版 3 事件（UserPromptSubmit / Notification / Stop）钩子。"""
    data, _err = _read_settings(settings_path)
    if data is None:
        return False
    hooks_section = data.get("hooks")
    if not isinstance(hooks_section, dict):
        return False
    for event in agent_state.HOOK_EVENTS:
        entries = hooks_section.get(event)
        if isinstance(entries, list) and any(_is_ours(e) for e in entries):
            return True
    return False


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
    confirm_dir = os.path.join(data_dir, agent_permission.CONFIRM_DIR_NAME)
    try:
        os.makedirs(data_dir, exist_ok=True)
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(HOOK_SCRIPT)
    except OSError as exc:
        return (False, f"写入钩子脚本失败：{exc}")
    new_hooks = _strip_our_hooks(copy.deepcopy(hooks_section or {}))
    for event in agent_state.INSTALLED_HOOK_EVENTS:
        entries = new_hooks.get(event)
        if not isinstance(entries, list):
            entries = []
            new_hooks[event] = entries
        command = hook_command(
            node, script_path, event, events_path,
            confirm_dir=confirm_dir if event in CONFIRM_HOOK_EVENTS else "")
        timeout = agent_state.HOOK_EVENT_TIMEOUTS.get(event, 5)
        matcher = PRETOOL_MATCHER if event == "PreToolUse" else None
        entries.append(_hook_entry(command, timeout, matcher))
    updated = dict(data)
    updated["hooks"] = new_hooks
    try:
        payload = json.dumps(updated, ensure_ascii=False, indent=2).encode("utf-8")
        os.makedirs(os.path.dirname(settings_path) or ".", exist_ok=True)
        _write_atomic(settings_path, payload)
    except OSError as exc:
        return (False, f"写入 {settings_path} 失败：{exc}")
    return (True, "已安装 Claude Code 钩子（UserPromptSubmit / Notification / Stop / "
                  "SessionEnd / PermissionRequest / PreToolUse）")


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
    "EVENTS_FILE_NAME",
    "CONFIRM_HOOK_EVENTS",
    "PRETOOL_MATCHER",
    "HOOK_SCRIPT",
    "find_node",
    "hook_command",
    "hooks_installed",
    "partial_hooks_present",
    "legacy_hooks_present",
    "install_hooks",
    "uninstall_hooks",
]
