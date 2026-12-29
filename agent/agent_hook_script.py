# -*- coding: utf-8 -*-
"""安装到数据目录的 Node 钩子脚本（纯文本常量）。

HOOK_SCRIPT 为 ESM 文本，只用 node:fs / node:path / node:crypto，不联网、不写 console；
独立成模块以避免 agent_hooks.py 超过 800 行上限，由 agent_hooks 导入并写入数据目录。
"""

from __future__ import annotations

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
  "PreToolUse",
]);
// PermissionRequest 里跳过 AskUserQuestion（提问改由 PreToolUse 拦截）
const SKIP_TOOLS = new Set(["AskUserQuestion"]);
// PreToolUse 只拦截 AskUserQuestion；ExitPlanMode 走 PermissionRequest
const PRE_TOOL_TOOLS = new Set(["AskUserQuestion"]);
const PLAN_MAX_CHARS = 12000;
const MAX_QUESTIONS = 4;
const OPTIONS_MIN = 1;
const OPTIONS_MAX = 6;
const QUESTION_MAX_CHARS = 500;
const HEADER_MAX_CHARS = 40;
const LABEL_MAX_CHARS = 120;
const DESC_MAX_CHARS = 300;
const SUGGESTION_MAX_ENTRIES = 4;
const SUGGESTION_RULES_MAX = 8;
const RULE_NAME_MAX_CHARS = 80;
const RULE_CONTENT_MAX_CHARS = 500;
const PERMISSION_DESTINATIONS = new Set([
  "session", "localSettings", "projectSettings", "userSettings",
]);
const EDIT_RULE_TOOLS = new Set(["Write", "MultiEdit", "NotebookEdit"]);
const DENY_PLAN_MSG = "用户在 momoyu 桌宠中拒绝了该计划；请继续规划或修改方案，不要开始执行";
const DENY_QUESTION_MSG = "用户在 momoyu 桌宠中拒绝了此次选择";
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

function rawStr(value, max) {
  if (typeof value !== "string" || value.length > max) return null;
  if (value.indexOf("\x00") >= 0) return null;
  return value;
}

function optionalRawStr(value, max) {
  if (value == null) return "";
  return rawStr(value, max);
}

function normalizeQuestions(toolInput) {
  const raw = toolInput && Array.isArray(toolInput.questions)
    ? toolInput.questions : null;
  if (!raw || raw.length < 1 || raw.length > MAX_QUESTIONS) return null;
  const out = [];
  const seen = new Set();
  for (const item of raw) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return null;
    const question = rawStr(item.question, QUESTION_MAX_CHARS);
    const header = optionalRawStr(item.header, HEADER_MAX_CHARS);
    if (question == null || !question.trim() || header == null) return null;
    if (seen.has(question)) return null;
    seen.add(question);
    if (typeof item.multiSelect !== "boolean") return null;
    const optsRaw = Array.isArray(item.options) ? item.options : null;
    if (!optsRaw || optsRaw.length < OPTIONS_MIN
        || optsRaw.length > OPTIONS_MAX) return null;
    const options = [];
    const labels = new Set();
    for (const opt of optsRaw) {
      if (!opt || typeof opt !== "object" || Array.isArray(opt)) return null;
      const label = rawStr(opt.label, LABEL_MAX_CHARS);
      const desc = optionalRawStr(opt.description, DESC_MAX_CHARS);
      if (label == null || !label.trim() || desc == null
          || labels.has(label)) return null;
      labels.add(label);
      options.push({ label, description: desc });
    }
    out.push({
      question,
      header,
      multi_select: item.multiSelect,
      options,
    });
  }
  return out;
}

function ruleToolName(value) {
  if (typeof value !== "string") return null;
  if (/[\x00-\x1f\x7f]/.test(value)) return null;
  const text = value.trim();
  if (!text || text.length > RULE_NAME_MAX_CHARS) return null;
  // Claude Code 的 Write / MultiEdit / NotebookEdit 规则由 Edit 规则统一管理
  return EDIT_RULE_TOOLS.has(text) ? "Edit" : text;
}

function ruleContent(value) {
  if (value == null) return "";
  if (typeof value !== "string") return null;
  if (/[\x00-\x1f\x7f]/.test(value)) return null;
  const text = value.trim();
  if (text.length > RULE_CONTENT_MAX_CHARS) return null;
  return text;
}

function normalizeSuggestions(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const item of raw) {
    if (out.length >= SUGGESTION_MAX_ENTRIES) break;
    if (!item || typeof item !== "object" || Array.isArray(item)) continue;
    if (item.type !== "addRules" || item.behavior !== "allow") continue;
    if (!PERMISSION_DESTINATIONS.has(item.destination)) continue;
    if (!Array.isArray(item.rules)) continue;
    const rules = [];
    for (const rule of item.rules) {
      if (rules.length >= SUGGESTION_RULES_MAX) break;
      if (!rule || typeof rule !== "object" || Array.isArray(rule)) continue;
      const toolName = ruleToolName(rule.toolName);
      if (!toolName) continue;
      const content = ruleContent(rule.ruleContent);
      if (content == null) continue;
      const clean = { toolName };
      if (content) clean.ruleContent = content;
      rules.push(clean);
    }
    if (rules.length === 0) continue;
    out.push({
      type: "addRules",
      rules,
      behavior: "allow",
      destination: item.destination,
    });
  }
  return out;
}

function buildPreToolRequest(input, toolName, session, project) {
  const ti = input.tool_input && typeof input.tool_input === "object"
    && !Array.isArray(input.tool_input) ? input.tool_input : null;
  if (!ti) return null;
  const created = nowS();
  const base = {
    v: 1,
    id: "r_" + crypto.randomUUID(),
    nonce: crypto.randomBytes(16).toString("hex"),
    created_ts: created,
    expires_ts: created + MAX_WAIT_S,
    session,
    project,
    tool_name: toolName,
    tool_use_id: cleanText(input.tool_use_id, 128),
  };
  if (toolName === "ExitPlanMode") {
    const plan = rawStr(ti.plan, PLAN_MAX_CHARS);
    if (plan == null || !plan.trim()) return null;
    const pathName = typeof ti.planFilePath === "string"
      ? ti.planFilePath.split(/[\\/]/).filter((p) => p).pop() || "" : "";
    const firstLine = plan.split(/\r?\n/).find((l) => l.trim()) || "计划";
    const summary = oneLine("ExitPlanMode · " + (pathName || firstLine), 160);
    const detail = plan.slice(0, 800);
    return Object.assign(base, {
      kind: "plan",
      plan,
      summary: (summary || "ExitPlanMode").slice(0, 160),
      detail: detail || summary || "ExitPlanMode",
    });
  }
  const questions = normalizeQuestions(ti);
  if (!questions) return null;
  const summary = oneLine("AskUserQuestion · " + questions.length + " 个问题", 160);
  let detail = "";
  try {
    detail = JSON.stringify(questions.map((q) => ({
      question: q.question,
      options: q.options.map((o) => o.label),
    })));
  } catch {
    detail = "";
  }
  detail = detail.slice(0, 800);
  if (!detail.trim()) detail = summary;
  return Object.assign(base, {
    kind: "question",
    questions,
    summary: (summary || "AskUserQuestion").slice(0, 160),
    detail,
  });
}

function customAnswerOk(value) {
  if (typeof value !== "string" || !value || value.length > 1000) return false;
  if (value !== value.trim()) return false;
  for (let i = 0; i < value.length; i++) {
    const c = value.charCodeAt(i);
    if (c < 0x20 || c === 0x7f) return false;
  }
  return true;
}

function labelJoinOk(labels, value) {
  const n = labels.length;
  if (n <= 0 || n > 12) return false;
  for (let mask = 1; mask < (1 << n); mask++) {
    const picked = [];
    for (let i = 0; i < n; i++) {
      if (mask & (1 << i)) picked.push(labels[i]);
    }
    if (picked.join(", ") === value) return true;
  }
  return false;
}

function allPartsAreLabels(labels, value) {
  const parts = value.split(", ");
  return parts.length > 0 && parts.every((p) => labels.includes(p));
}

function multiAnswerOk(labels, value) {
  if (labelJoinOk(labels, value)) return true;
  const n = labels.length;
  if (n <= 0 || n > 12) return false;
  for (let mask = 1; mask < (1 << n); mask++) {
    const picked = [];
    for (let i = 0; i < n; i++) {
      if (mask & (1 << i)) picked.push(labels[i]);
    }
    const prefix = picked.join(", ") + ", ";
    if (!value.startsWith(prefix)) continue;
    const tail = value.slice(prefix.length);
    if (customAnswerOk(tail) && !allPartsAreLabels(labels, tail)) return true;
  }
  if (!customAnswerOk(value)) return false;
  return !allPartsAreLabels(labels, value);
}

function validateAnswers(request, answers) {
  if (!Array.isArray(request.questions) || !answers
      || typeof answers !== "object" || Array.isArray(answers)) return null;
  const keys = Object.keys(answers);
  if (keys.length !== request.questions.length) return null;
  const out = {};
  for (const q of request.questions) {
    if (!Object.prototype.hasOwnProperty.call(answers, q.question)) return null;
    const value = answers[q.question];
    if (typeof value !== "string" || value.length > 1000) return null;
    const labels = q.options.map((o) => o.label);
    if (q.multi_select) {
      if (!multiAnswerOk(labels, value)) return null;
    } else if (!labels.includes(value) && !customAnswerOk(value)) {
      return null;
    }
    out[q.question] = value;
  }
  return out;
}

function writePretoolAllow(updatedInput) {
  writeStdout(JSON.stringify({
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "allow",
      updatedInput,
    },
  }));
}

function writePretoolDeny(reason) {
  writeStdout(JSON.stringify({
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: reason,
    },
  }));
}

function writePermissionAllow(updatedPermissions, updatedInput) {
  const decision = { behavior: "allow" };
  if (Array.isArray(updatedPermissions) && updatedPermissions.length > 0) {
    decision.updatedPermissions = updatedPermissions;
  }
  if (updatedInput && typeof updatedInput === "object" && !Array.isArray(updatedInput)) {
    decision.updatedInput = updatedInput;
  }
  writeStdout(JSON.stringify({
    hookSpecificOutput: {
      hookEventName: "PermissionRequest",
      decision,
    },
  }));
}

function writePermissionDeny(message) {
  writeStdout(JSON.stringify({
    hookSpecificOutput: {
      hookEventName: "PermissionRequest",
      decision: { behavior: "deny", message },
    },
  }));
}

// 批准计划：请求 Claude Code 把会话权限模式切到 auto（同原生默认 "Yes, and use auto mode"）
function planExitPermissions(input) {
  if (cleanText(input.permission_mode, 40) !== "plan") return [];
  return [{ type: "setMode", mode: "auto", destination: "session" }];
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
  const request = {
    v: 1,
    id: "r_" + crypto.randomUUID(),
    nonce: crypto.randomBytes(16).toString("hex"),
    created_ts: created,
    expires_ts: created + MAX_WAIT_S,
    session,
    project,
    tool_name: toolName,
    tool_use_id: cleanText(input.tool_use_id, 128),
    kind: "permission",
    summary,
    detail,
  };
  const suggestions = normalizeSuggestions(input.permission_suggestions);
  if (suggestions.length > 0) request.suggestions = suggestions;
  return request;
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
    if (!resp || typeof resp !== "object") return null;
    if (resp.v !== 1 || resp.id !== request.id || resp.nonce !== request.nonce) {
      return null;
    }
    if (resp.decision === "allow" || resp.decision === "deny"
        || resp.decision === "defer") {
      return {
        decision: resp.decision,
        answers: request.kind === "question" && resp.answers
          && typeof resp.answers === "object" && !Array.isArray(resp.answers)
          ? resp.answers : null,
        always: resp.decision === "allow" && resp.always === true,
      };
    }
    return null;
  } catch {
    return null;
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForDecision(request, respPath) {
  const deadline = Date.now() + MAX_WAIT_S * 1000;
  let lastBeatOk = Date.now();
  while (Date.now() < deadline) {
    const result = readResponse(request, respPath);
    if (result) return result;
    if (heartbeatFresh()) {
      lastBeatOk = Date.now();
    } else if (Date.now() - lastBeatOk > HEARTBEAT_LOST_MS) {
      return { decision: "defer", answers: null, always: false };
    }
    await sleep(POLL_MS);
  }
  return { decision: "defer", answers: null, always: false };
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

async function handlePreToolUse(input, session, ts) {
  const toolName = cleanText(input.tool_name, 80);
  if (!PRE_TOOL_TOOLS.has(toolName)) return;
  // 等待状态沿用 PermissionRequest 事件语义（等用户回答问题）
  appendEvent({ v: 1, ts, event: "PermissionRequest", session });
  if (!heartbeatFresh()) return;
  const request = buildPreToolRequest(
    input, toolName, session, projectFromInput(input));
  if (!request) return;
  const reqPath = path.join(confirmDir, "requests", request.id + ".json");
  const respPath = path.join(confirmDir, "responses", request.id + ".json");
  let result = { decision: "defer", answers: null };
  try {
    writeAtomic(reqPath, request);
    result = await waitForDecision(request, respPath);
  } catch {
    result = { decision: "defer", answers: null };
  } finally {
    unlinkQuiet(reqPath);
    unlinkQuiet(respPath);
  }
  const decision = result && result.decision;
  if (decision === "allow") {
    const answers = validateAnswers(request, result.answers);
    if (!answers) return;
    const toolInput = input.tool_input && typeof input.tool_input === "object"
      && !Array.isArray(input.tool_input) ? input.tool_input : {};
    appendEvent({
      v: 1, ts: nowS(), event: "PermissionResolved", session, decision: "allow",
    });
    writePretoolAllow(Object.assign({}, toolInput, { answers }));
    return;
  }
  if (decision === "deny") {
    appendEvent({
      v: 1, ts: nowS(), event: "PermissionResolved", session, decision: "deny",
    });
    writePretoolDeny(DENY_QUESTION_MSG);
  }
}

// PermissionRequest 的决策输出：计划走 setMode allow / 计划拒绝文案，普通工具保持原样
function writePermissionDecision(input, toolName, request, result) {
  const decision = result && result.decision;
  if (decision !== "allow" && decision !== "deny") return;
  if (toolName === "ExitPlanMode") {
    if (decision === "allow") {
      // 必须原样回传 updatedInput：ExitPlanMode 是 requiresUserInteraction 工具，
      // 不带 updatedInput 的 allow 会被 Claude Code 直接丢弃（原生框仍要手按回车）
      const ti = input.tool_input && typeof input.tool_input === "object"
        && !Array.isArray(input.tool_input) ? input.tool_input : null;
      writePermissionAllow(planExitPermissions(input), ti);
    } else {
      writePermissionDeny(DENY_PLAN_MSG);
    }
    return;
  }
  if (decision === "allow" && result.always === true
      && Array.isArray(request.suggestions)
      && request.suggestions.length > 0) {
    writePermissionAllow(request.suggestions);
  } else {
    writeStdout(decision === "allow" ? ALLOW_JSON : DENY_JSON);
  }
}

async function run() {
  const input = readInput();
  const session = sessionFromInput(input);
  const ts = nowS();
  if (event === "PreToolUse") {
    await handlePreToolUse(input, session, ts);
    return;
  }
  if (event === "PermissionRequest") {
    const toolName = cleanText(input.tool_name, 80);
    if (!toolName || SKIP_TOOLS.has(toolName)) return;
    appendEvent({ v: 1, ts, event, session });
    if (!heartbeatFresh()) return;
    const isPlan = toolName === "ExitPlanMode";
    const request = isPlan
      ? buildPreToolRequest(input, toolName, session, projectFromInput(input))
      : buildRequest(input, toolName, session, projectFromInput(input));
    if (!request) return;
    const reqPath = path.join(confirmDir, "requests", request.id + ".json");
    const respPath = path.join(confirmDir, "responses", request.id + ".json");
    let result = { decision: "defer", answers: null };
    try {
      writeAtomic(reqPath, request);
      result = await waitForDecision(request, respPath);
    } catch {
      result = { decision: "defer", answers: null };
    } finally {
      unlinkQuiet(reqPath);
      unlinkQuiet(respPath);
    }
    const decision = result && result.decision;
    if (decision === "allow" || decision === "deny") {
      appendEvent({
        v: 1, ts: nowS(), event: "PermissionResolved", session, decision,
      });
      writePermissionDecision(input, toolName, request, result);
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

__all__ = ["HOOK_SCRIPT"]
