# -*- coding: utf-8 -*-
"""Claude Code 钩子安装 / 卸载与钩子脚本（纯逻辑）：写 settings.json、生成脚本内容。

设计目标：
- 不依赖 tkinter / Pillow，也不 import work_timer，可离线单测。
- 只有用户显式点击「安装」才写 ~/.claude/settings.json：首次修改前备份为
  settings.json.momoyu.bak；卸载只删除包含 momoyu-agent-hook.mjs 的条目。
- 钩子脚本只用 Node 内置模块，不联网；权限确认失败 / 超时 / 心跳失联一律输出空并
  exit 0，把确认交回 Claude Code 原生界面；allow 只能来自桌宠面板上的显式点击。
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile

import agent_permission  # 确认协议目录名与最长等待时长
import agent_state  # 钩子事件清单、超时与脚本标记

# 钩子事件文件（位于 momoyu 数据目录）
EVENTS_FILE_NAME = "agent_hook_events.jsonl"

# 安装到数据目录的 Node 钩子脚本（无依赖 ESM）：
# - 普通事件：stdin 读事件 JSON，追加一行到事件文件
# - PermissionRequest：经本地文件协议把请求交给桌宠，等待用户点击允许 / 拒绝 / 交给原生框
HOOK_SCRIPT = r"""// momoyu AI Agent 钩子：记录 Claude Code 事件；权限确认时把请求交给桌宠（不联网）
// 用法：node momoyu-agent-hook.mjs <事件名> <事件文件> [<确认目录> <最长等待秒数>]
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

const event = process.argv[2] || "Unknown";
const out = process.argv[3] || "";
const confirmDir = process.argv[4] || "";
const waitArg = Number(process.argv[5]);
const MAX_WAIT_S = Number.isFinite(waitArg) && waitArg > 0
  ? Math.min(waitArg, 540) : 540;

const HEARTBEAT_FRESH_S = 8;
const HEARTBEAT_LOST_MS = 2000;
const POLL_MS = 150;
const KNOWN_EVENTS = new Set([
  "UserPromptSubmit", "Notification", "Stop", "SessionEnd", "PermissionRequest",
]);
const SKIP_TOOLS = new Set(["AskUserQuestion", "ExitPlanMode"]);
const SENSITIVE_PARTS = [
  "apikey", "token", "password", "passwd", "secret",
  "authorization", "cookie", "privatekey", "credential",
];
const ENV_ASSIGN_RE = /\b([A-Z][A-Z0-9_]{2,})=([^\s"'&;|]+)/g;
const KEY_ASSIGN_RE = /\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^\s"'&;|]+)/g;
const BEARER_RE = /\bBearer\s+[A-Za-z0-9._\-]+/gi;
const ALLOW_JSON =
  '{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}';
const DENY_JSON =
  '{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"用户在 momoyu 桌宠中拒绝了此次权限请求"}}}';

const TOOL_FIELDS = {
  Bash: ["command"],
  Read: ["file_path"],
  Write: ["file_path"],
  Edit: ["file_path"],
  MultiEdit: ["file_path"],
  NotebookEdit: ["notebook_path"],
  Glob: ["pattern", "path"],
  Grep: ["pattern", "path"],
  WebFetch: ["url"],
  WebSearch: ["query"],
  Task: ["description"],
  Agent: ["description"],
  Skill: ["skill"],
};

function nowS() {
  return Date.now() / 1000;
}

function cleanText(value, max) {
  return String(value == null ? "" : value)
    .replace(/[\x00-\x1f\x7f]/g, "")
    .trim()
    .slice(0, max);
}

function oneLine(text, max) {
  return String(text).replace(/\s+/g, " ").trim().slice(0, max);
}

function appendEvent(obj) {
  if (!out) return;
  try {
    fs.appendFileSync(out, JSON.stringify(obj) + "\n");
  } catch {
    // 写失败不影响 Claude Code
  }
}

function readInput() {
  try {
    if (process.stdin.isTTY) return {};
    const raw = fs.readFileSync(0, "utf8");
    const obj = JSON.parse(raw || "{}");
    return obj && typeof obj === "object" && !Array.isArray(obj) ? obj : {};
  } catch {
    return {};
  }
}

function sessionFromInput(input) {
  const tp = typeof input.transcript_path === "string" ? input.transcript_path : "";
  if (tp) {
    const parts = tp.split(/[\\/]+/).filter((p) => p && p !== ".");
    if (parts.length >= 2 && parts[parts.length - 2].toLowerCase() === "subagents") {
      if (parts.length >= 4) return cleanText(parts[parts.length - 3], 128);
    } else if (parts.length >= 1 && parts[parts.length - 1].toLowerCase().endsWith(".jsonl")) {
      return cleanText(parts[parts.length - 1].slice(0, -6), 128);
    }
  }
  return cleanText(input.session_id, 128);
}

function projectFromInput(input) {
  const tp = typeof input.transcript_path === "string" ? input.transcript_path : "";
  if (tp) {
    const parts = tp.split(/[\\/]+/).filter((p) => p && p !== ".");
    for (let i = parts.length - 2; i >= 0; i--) {
      if (parts[i].toLowerCase() === "projects" && i + 1 < parts.length) {
        return cleanText(parts[i + 1], 80);
      }
    }
  }
  const cwd = typeof input.cwd === "string" ? input.cwd : "";
  if (cwd) {
    const parts = cwd.split(/[\\/]+/).filter((p) => p && p !== ".");
    if (parts.length) return cleanText(parts[parts.length - 1], 80);
  }
  return "";
}

function isSensitiveKey(key) {
  const norm = String(key).toLowerCase().replace(/[^a-z0-9]/g, "");
  return SENSITIVE_PARTS.some((part) => norm.includes(part));
}

function redactString(value) {
  let text = String(value);
  text = text.replace(ENV_ASSIGN_RE, "$1=***");
  text = text.replace(KEY_ASSIGN_RE, (match, key) =>
    isSensitiveKey(key) ? `${key}=***` : match);
  text = text.replace(BEARER_RE, "Bearer ***");
  return text;
}

function redactValue(value, depth) {
  if (depth > 4) return "…";
  if (typeof value === "string") return redactString(value);
  if (Array.isArray(value)) return value.slice(0, 30).map((v) => redactValue(v, depth + 1));
  if (value && typeof value === "object") {
    const out = {};
    for (const [key, val] of Object.entries(value).slice(0, 40)) {
      out[key] = isSensitiveKey(key) ? "***" : redactValue(val, depth + 1);
    }
    return out;
  }
  return value;
}

function buildSummaryDetail(toolName, input) {
  const toolInput = input.tool_input && typeof input.tool_input === "object"
    && !Array.isArray(input.tool_input) ? input.tool_input : {};
  const fields = TOOL_FIELDS[toolName] || [];
  const parts = [];
  for (const key of fields) {
    const val = toolInput[key];
    if (typeof val === "string" && val.trim()) {
      parts.push([key, redactString(val.trim())]);
    }
  }
  let summary = "";
  let detail = "";
  if (parts.length > 0) {
    const primary = parts[0][1].split(/\r?\n/)[0];
    summary = oneLine(`${toolName} · ${primary}`, 160);
    detail = parts.length === 1
      ? parts[0][1]
      : parts.map(([key, val]) => `${key}: ${val}`).join("\n");
  } else {
    let body = "";
    try {
      body = JSON.stringify(redactValue(toolInput, 0));
    } catch {
      body = "";
    }
    if (!body || body === "{}") body = toolName;
    summary = oneLine(`${toolName} · ${body}`, 160);
    detail = body;
  }
  if (!summary) summary = toolName;
  if (!detail) detail = summary;
  return { summary: summary.slice(0, 160), detail: detail.slice(0, 800) };
}

function buildRequest(input, toolName, session, project) {
  const { summary, detail } = buildSummaryDetail(toolName, input);
  const created = nowS();
  return {
    v: 1,
    id: "r_" + crypto.randomUUID(),
    nonce: crypto.randomBytes(16).toString("hex"),
    created_ts: created,
    expires_ts: created + MAX_WAIT_S,
    session,
    project,
    tool_name: toolName,
    tool_use_id: cleanText(input.tool_use_id, 128),
    summary,
    detail,
  };
}

function heartbeatFresh() {
  if (!confirmDir) return false;
  try {
    const raw = fs.readFileSync(path.join(confirmDir, "heartbeat.json"), "utf8");
    const hb = JSON.parse(raw);
    if (!hb || typeof hb !== "object") return false;
    if (hb.v !== 1 || hb.confirm !== true) return false;
    if (typeof hb.ts !== "number" || !Number.isFinite(hb.ts)) return false;
    const age = nowS() - hb.ts;
    return age >= 0 && age <= HEARTBEAT_FRESH_S;
  } catch {
    return false;
  }
}

function writeAtomic(target, obj) {
  const dir = path.dirname(target);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const tmp = path.join(
    dir, ".momoyu-" + process.pid + "-" + crypto.randomBytes(6).toString("hex"));
  try {
    fs.writeFileSync(tmp, JSON.stringify(obj), { encoding: "utf8", mode: 0o600 });
    fs.renameSync(tmp, target);
  } catch (err) {
    try {
      fs.unlinkSync(tmp);
    } catch {
      // 忽略
    }
    throw err;
  }
}

function readResponse(request, respPath) {
  try {
    const resp = JSON.parse(fs.readFileSync(respPath, "utf8"));
    if (!resp || typeof resp !== "object") return "";
    if (resp.v !== 1 || resp.id !== request.id || resp.nonce !== request.nonce) return "";
    if (resp.decision === "allow" || resp.decision === "deny"
        || resp.decision === "defer") {
      return resp.decision;
    }
    return "";
  } catch {
    return "";
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForDecision(request, respPath) {
  const deadline = Date.now() + MAX_WAIT_S * 1000;
  let lastBeatOk = Date.now();
  while (Date.now() < deadline) {
    const decision = readResponse(request, respPath);
    if (decision) return decision;
    if (heartbeatFresh()) {
      lastBeatOk = Date.now();
    } else if (Date.now() - lastBeatOk > HEARTBEAT_LOST_MS) {
      return "defer";
    }
    await sleep(POLL_MS);
  }
  return "defer";
}

function unlinkQuiet(target) {
  try {
    fs.unlinkSync(target);
  } catch {
    // 忽略
  }
}

function writeStdout(text) {
  try {
    fs.writeSync(1, text);
  } catch {
    // 忽略
  }
}

async function run() {
  const input = readInput();
  const session = sessionFromInput(input);
  const ts = nowS();
  if (event === "PermissionRequest") {
    const toolName = cleanText(input.tool_name, 80);
    if (!toolName || SKIP_TOOLS.has(toolName)) return;
    appendEvent({ v: 1, ts, event, session });
    if (!heartbeatFresh()) return;
    const request = buildRequest(input, toolName, session, projectFromInput(input));
    const reqPath = path.join(confirmDir, "requests", request.id + ".json");
    const respPath = path.join(confirmDir, "responses", request.id + ".json");
    let decision = "defer";
    try {
      writeAtomic(reqPath, request);
      decision = await waitForDecision(request, respPath);
    } catch {
      decision = "defer";
    } finally {
      unlinkQuiet(reqPath);
      unlinkQuiet(respPath);
    }
    if (decision === "allow" || decision === "deny") {
      appendEvent({
        v: 1, ts: nowS(), event: "PermissionResolved", session, decision,
      });
      writeStdout(decision === "allow" ? ALLOW_JSON : DENY_JSON);
    }
    return;
  }
  if (!KNOWN_EVENTS.has(event)) return;
  const line = { v: 1, ts, event, session };
  if (event === "Notification") {
    const ntype = cleanText(input.notification_type, 80);
    if (ntype) line.type = ntype;
  }
  appendEvent(line);
}

function finish() {
  process.exit(0);
}

run().then(finish, finish);
"""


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

    PermissionRequest 事件额外附带确认目录与最长等待秒数（默认 540）。
    """
    args = [node_path, script_path, event, events_path]
    if event == "PermissionRequest":
        args.append(confirm_dir or "")
        wait = agent_permission.MAX_WAIT_S if wait_s is None else wait_s
        args.append(str(int(wait)))
    return " ".join(f'"{arg}"' for arg in args)


def _hook_entry(command: str, timeout: int) -> dict:
    return {"hooks": [{"type": "command", "command": command,
                       "timeout": timeout}]}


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
    """5 个事件里是否都已装好 momoyu 的钩子命令（旧版 3 事件视为未完整安装）。"""
    data, _err = _read_settings(settings_path)
    if data is None:
        return False
    hooks_section = data.get("hooks")
    if not isinstance(hooks_section, dict):
        return False
    for event in agent_state.INSTALLED_HOOK_EVENTS:
        entries = hooks_section.get(event)
        if not isinstance(entries, list) or not any(_is_ours(e) for e in entries):
            return False
    return True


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
            confirm_dir=confirm_dir if event == "PermissionRequest" else "")
        timeout = agent_state.HOOK_EVENT_TIMEOUTS.get(event, 5)
        entries.append(_hook_entry(command, timeout))
    updated = dict(data)
    updated["hooks"] = new_hooks
    try:
        payload = json.dumps(updated, ensure_ascii=False, indent=2).encode("utf-8")
        os.makedirs(os.path.dirname(settings_path) or ".", exist_ok=True)
        _write_atomic(settings_path, payload)
    except OSError as exc:
        return (False, f"写入 {settings_path} 失败：{exc}")
    return (True, "已安装 Claude Code 钩子（UserPromptSubmit / Notification / Stop / "
                  "SessionEnd / PermissionRequest）")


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
    "HOOK_SCRIPT",
    "find_node",
    "hook_command",
    "hooks_installed",
    "legacy_hooks_present",
    "install_hooks",
    "uninstall_hooks",
]
