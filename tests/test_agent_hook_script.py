# -*- coding: utf-8 -*-
"""钩子脚本真实 Node 集成测试：普通事件、权限 / 计划 / 提问确认、心跳与并发。

需要本机有 node；没有则整体跳过。全部使用临时目录，不触碰真实 ~/.claude。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

import agent.agent_hooks as agent_hooks
import agent.agent_permission as agent_permission
import agent.agent_state as agent_state

ALLOW_JSON = ('{"hookSpecificOutput":{"hookEventName":"PermissionRequest",'
              '"decision":{"behavior":"allow"}}}')


class HookScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = agent_hooks.find_node()
        if not cls.node:
            raise unittest.SkipTest("未找到 node，跳过钩子脚本集成测试")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-hs-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        self.script = os.path.join(self.data, agent_state.HOOK_MARKER)
        with open(self.script, "w", encoding="utf-8") as fh:
            fh.write(agent_hooks.HOOK_SCRIPT)
        self.events = os.path.join(self.data, agent_hooks.EVENTS_FILE_NAME)
        self.confirm = os.path.join(self.data, agent_permission.CONFIRM_DIR_NAME)
        self.requests = os.path.join(self.confirm, "requests")
        self.responses = os.path.join(self.confirm, "responses")
        self.inbox = agent_permission.AgentInbox(self.data)

    # ---- 辅助 ----
    def _write_heartbeat(self, ts: float | None = None,
                         confirm: bool = True, version: int = 1) -> None:
        os.makedirs(self.confirm, exist_ok=True)
        with open(self.inbox.heartbeat_path(), "w", encoding="utf-8") as fh:
            json.dump({"v": version, "ts": time.time() if ts is None else ts,
                       "pid": 1, "confirm": confirm}, fh)

    def _args(self, event: str, wait_s: str = "30") -> list[str]:
        args = [self.node, self.script, event, self.events]
        if event in agent_hooks.CONFIRM_HOOK_EVENTS:
            args += [self.confirm, wait_s]
        return args

    def _run(self, event: str, payload: dict, wait_s: str = "30",
             timeout: float = 15.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            self._args(event, wait_s), input=json.dumps(payload),
            capture_output=True, text=True, encoding="utf-8", timeout=timeout)

    def _start(self, event: str, payload: dict, wait_s: str = "30"):
        proc = subprocess.Popen(
            self._args(event, wait_s), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8")
        proc.stdin.write(json.dumps(payload))
        proc.stdin.close()
        self.addCleanup(self._cleanup_proc, proc)
        return proc

    @staticmethod
    def _cleanup_proc(proc) -> None:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except Exception:
                pass

    def _finish(self, proc, timeout: float = 15.0) -> tuple[int, str, str]:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err

    def _events_lines(self) -> list[dict]:
        if not os.path.exists(self.events):
            return []
        with open(self.events, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def _wait_requests(self, count: int = 1,
                       timeout: float = 8.0) -> list[dict]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if os.path.isdir(self.requests):
                names = sorted(
                    n for n in os.listdir(self.requests)
                    if n.endswith(".json") and not n.startswith("."))
                if len(names) >= count:
                    found = []
                    for name in names:
                        try:
                            with open(os.path.join(self.requests, name),
                                      encoding="utf-8") as fh:
                                found.append(json.load(fh))
                        except (OSError, ValueError):
                            continue
                    if len(found) >= count:
                        return found
            time.sleep(0.05)
        self.fail("等待请求文件超时")

    def _write_response(self, req: dict, decision: str,
                        nonce: str | None = None,
                        answers: dict | None = None,
                        always: bool = False) -> None:
        os.makedirs(self.responses, exist_ok=True)
        payload = {
            "v": 1, "id": req["id"],
            "nonce": req["nonce"] if nonce is None else nonce,
            "decision": decision, "ts": time.time(), "reason": "user",
        }
        if answers is not None:
            payload["answers"] = answers
        if always:
            payload["always"] = True
        path = os.path.join(self.responses, req["id"] + ".json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)

    def _perm_payload(self, tool_name: str = "Bash", tool_input=None,
                      **extra) -> dict:
        data = {
            "session_id": "sess-1",
            "transcript_path": "/x/.claude/projects/myproj/abc-123.jsonl",
            "cwd": "/work/myproj",
            "permission_mode": "default",
            "hook_event_name": "PermissionRequest",
            "tool_name": tool_name,
            "tool_input": {"command": "npm test"} if tool_input is None else tool_input,
            "tool_use_id": "toolu_1",
        }
        data.update(extra)
        return data

    def _pretool_payload(self, tool_name: str, tool_input,
                         **extra) -> dict:
        data = {
            "session_id": "sess-1",
            "transcript_path": "/x/.claude/projects/myproj/abc-123.jsonl",
            "cwd": "/work/myproj",
            "permission_mode": "plan",
            "hook_event_name": "PreToolUse",
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_use_id": "toolu_9",
        }
        data.update(extra)
        return data

    def _plan_input(self) -> dict:
        return {"plan": "# 计划\n1. 改 A\n2. 改 B", "planFilePath": "/x/plan.md"}

    def _question_input(self) -> dict:
        return {"questions": [
            {"question": "选哪个方案？", "header": "方案", "multiSelect": False,
             "options": [
                 {"label": "方案 A", "description": "先改 A"},
                 {"label": "方案 B", "description": "先改 B"},
             ]},
            {"question": "要哪些功能？", "header": "功能", "multiSelect": True,
             "options": [
                 {"label": "甲", "description": ""},
                 {"label": "乙", "description": ""},
                 {"label": "丙", "description": ""},
             ]},
        ]}

    # ---- 普通事件 ----
    def test_normal_events_append_and_exit_silently(self):
        for event in ("UserPromptSubmit", "Notification", "Stop", "SessionEnd"):
            payload = {"session_id": f"sid-{event}",
                       "hook_event_name": event}
            res = self._run(event, payload)
            self.assertEqual(res.returncode, 0, event)
            self.assertEqual(res.stdout, "", event)
        lines = self._events_lines()
        self.assertEqual([l["event"] for l in lines],
                         ["UserPromptSubmit", "Notification", "Stop",
                          "SessionEnd"])
        for line, event in zip(lines, ("UserPromptSubmit", "Notification",
                                       "Stop", "SessionEnd")):
            self.assertEqual(line["v"], 1)
            self.assertEqual(line["session"], f"sid-{event}")
            self.assertIsInstance(line["ts"], (int, float))
            self.assertNotIn("type", line)

    def test_notification_records_type(self):
        res = self._run("Notification", {
            "session_id": "s1", "notification_type": "permission_prompt",
            "message": "needs permission"})
        self.assertEqual(res.stdout, "")
        line = self._events_lines()[0]
        self.assertEqual(line["type"], "permission_prompt")
        self.assertNotIn("message", line)

    def test_session_from_transcript_path(self):
        self._run("Stop", {"session_id": "sid-1",
                           "transcript_path":
                               r"C:\u\.claude\projects\proj-x\parent-1\subagents\agent-9.jsonl"})
        self.assertEqual(self._events_lines()[0]["session"], "parent-1")
        self._run("Stop", {"session_id": "sid-2",
                           "transcript_path": "/u/.claude/projects/p/main-2.jsonl"})
        self.assertEqual(self._events_lines()[1]["session"], "main-2")
        self._run("Stop", {"session_id": "fallback-3"})
        self.assertEqual(self._events_lines()[2]["session"], "fallback-3")

    def test_unknown_event_and_bad_stdin_are_ignored(self):
        res = self._run("PreToolUse", {"session_id": "s1"})
        self.assertEqual((res.returncode, res.stdout), (0, ""))
        res = subprocess.run(self._args("Stop"), input="{bad json",
                             capture_output=True, text=True, encoding="utf-8",
                             timeout=10)
        self.assertEqual((res.returncode, res.stdout), (0, ""))
        lines = self._events_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["session"], "")

    # ---- 权限确认：立即回退 ----
    def test_special_tools_exit_immediately_without_event(self):
        self._write_heartbeat()
        res = self._run("PermissionRequest",
                        self._perm_payload(tool_name="AskUserQuestion"))
        self.assertEqual((res.returncode, res.stdout), (0, ""))
        res = self._run("PermissionRequest", self._perm_payload(tool_name=""))
        self.assertEqual((res.returncode, res.stdout), (0, ""))
        self.assertEqual(self._events_lines(), [])

    def test_no_heartbeat_defers_immediately(self):
        start = time.time()
        res = self._run("PermissionRequest", self._perm_payload())
        self.assertLess(time.time() - start, 3.0)
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout, "")
        lines = self._events_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["event"], "PermissionRequest")
        self.assertEqual(lines[0]["session"], "abc-123")
        self.assertFalse(os.path.exists(self.requests) and os.listdir(self.requests))

    def test_stale_or_invalid_heartbeat_defers(self):
        for kwargs in ({"ts": time.time() - 100}, {"confirm": False},
                       {"version": 2}):
            self._write_heartbeat(**kwargs)
            res = self._run("PermissionRequest", self._perm_payload())
            self.assertEqual((res.returncode, res.stdout), (0, ""), kwargs)
            self.assertFalse(os.path.exists(self.requests)
                             and os.listdir(self.requests))

    # ---- 权限确认：用户决策 ----
    def test_allow_flow(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        req = self._wait_requests()[0]
        self.assertRegex(req["id"], agent_permission.REQUEST_ID_RE)
        self.assertRegex(req["nonce"], agent_permission.NONCE_RE)
        self.assertEqual(req["session"], "abc-123")
        self.assertEqual(req["project"], "myproj")
        self.assertEqual(req["tool_name"], "Bash")
        self.assertEqual(req["tool_use_id"], "toolu_1")
        self.assertIn("npm test", req["summary"])
        self.assertEqual(req["detail"], "npm test")
        self.assertIsNotNone(agent_permission.validate_request(req, req["id"]))
        self.assertTrue(self.inbox.respond(req, "allow"))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, ALLOW_JSON)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                         {"behavior": "allow"})
        self.assertFalse(os.path.exists(
            os.path.join(self.requests, req["id"] + ".json")))
        self.assertFalse(os.path.exists(
            os.path.join(self.responses, req["id"] + ".json")))
        resolved = [l for l in self._events_lines()
                    if l["event"] == "PermissionResolved"]
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0]["decision"], "allow")
        self.assertEqual(resolved[0]["session"], "abc-123")

    def test_deny_flow(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        req = self._wait_requests()[0]
        self.assertTrue(self.inbox.respond(req, "deny"))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        decision = json.loads(out)["hookSpecificOutput"]["decision"]
        self.assertEqual(decision["behavior"], "deny")
        self.assertIn("momoyu", decision["message"])
        resolved = [l for l in self._events_lines()
                    if l["event"] == "PermissionResolved"]
        self.assertEqual(resolved[0]["decision"], "deny")

    def test_defer_flow_writes_nothing_to_stdout(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        req = self._wait_requests()[0]
        self.assertTrue(self.inbox.respond(req, "defer"))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertFalse(os.path.exists(
            os.path.join(self.requests, req["id"] + ".json")))
        self.assertFalse(any(l["event"] == "PermissionResolved"
                             for l in self._events_lines()))

    def test_wrong_nonce_or_bad_decision_ignored(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        req = self._wait_requests()[0]
        self._write_response(req, "allow", nonce="0" * 32)
        self._write_response(req, "yes")
        time.sleep(0.5)
        self.assertIsNone(proc.poll())
        self.assertTrue(self.inbox.respond(req, "defer"))
        code, out, _err = self._finish(proc)
        self.assertEqual((code, out), (0, ""))
        self.assertFalse(any(l["event"] == "PermissionResolved"
                             for l in self._events_lines()))

    def test_heartbeat_loss_mid_wait_defers(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        self._wait_requests()
        os.unlink(self.inbox.heartbeat_path())
        start = time.time()
        code, out, _err = self._finish(proc, timeout=10)
        elapsed = time.time() - start
        self.assertEqual((code, out), (0, ""))
        self.assertGreaterEqual(elapsed, 1.8)
        self.assertLess(elapsed, 6.0)
        self.assertFalse(os.path.exists(self.requests)
                         and os.listdir(self.requests))

    def test_timeout_defers_with_empty_stdout(self):
        self._write_heartbeat()
        start = time.time()
        res = self._run("PermissionRequest", self._perm_payload(), wait_s="1")
        elapsed = time.time() - start
        self.assertEqual((res.returncode, res.stdout), (0, ""))
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertLess(elapsed, 6.0)
        self.assertFalse(os.path.exists(self.requests)
                         and os.listdir(self.requests))

    def test_concurrent_requests_do_not_cross(self):
        self._write_heartbeat()
        p1 = self._start("PermissionRequest", self._perm_payload(
            session_id="sess-A",
            transcript_path="/x/.claude/projects/projA/aaa.jsonl",
            tool_input={"command": "echo A"}))
        p2 = self._start("PermissionRequest", self._perm_payload(
            session_id="sess-B",
            transcript_path="/x/.claude/projects/projB/bbb.jsonl",
            tool_input={"command": "echo B"}))
        reqs = self._wait_requests(2)
        by_session = {r["session"]: r for r in reqs}
        self.assertEqual(set(by_session), {"aaa", "bbb"})
        self.inbox.respond(by_session["bbb"], "deny")
        self.inbox.respond(by_session["aaa"], "allow")
        code1, out1, _ = self._finish(p1)
        code2, out2, _ = self._finish(p2)
        self.assertEqual((code1, out1), (0, ALLOW_JSON))
        decision2 = json.loads(out2)["hookSpecificOutput"]["decision"]
        self.assertEqual(code2, 0)
        self.assertEqual(decision2["behavior"], "deny")
        resolved = {l["session"]: l["decision"] for l in self._events_lines()
                    if l["event"] == "PermissionResolved"}
        self.assertEqual(resolved, {"aaa": "allow", "bbb": "deny"})

    # ---- 权限确认：permission_suggestions / 总是允许 ----
    def _perm_suggestions(self) -> list[dict]:
        return [
            {"type": "addRules",
             "rules": [{"toolName": "Bash", "ruleContent": "npm test",
                        "extra": 1}],
             "behavior": "allow", "destination": "localSettings",
             "mode": "acceptEdits"},
            {"type": "setMode", "mode": "acceptEdits", "destination": "session"},
            {"type": "addRules",
             "rules": [{"toolName": "Write", "ruleContent": "/src/**/*.ts"}],
             "behavior": "allow", "destination": "session"},
            {"type": "addRules", "rules": [{"toolName": "Bash"}],
             "behavior": "deny", "destination": "session"},
            {"type": "addRules", "rules": [{"toolName": "Read"}],
             "behavior": "allow", "destination": "notADestination"},
        ]

    def _expected_suggestions(self) -> list[dict]:
        return [
            {"type": "addRules",
             "rules": [{"toolName": "Bash", "ruleContent": "npm test"}],
             "behavior": "allow", "destination": "localSettings"},
            {"type": "addRules",
             "rules": [{"toolName": "Edit", "ruleContent": "/src/**/*.ts"}],
             "behavior": "allow", "destination": "session"},
        ]

    def test_permission_suggestions_normalized_in_request(self):
        self._write_heartbeat()
        payload = self._perm_payload(permission_suggestions=self._perm_suggestions())
        proc = self._start("PermissionRequest", payload)
        req = self._wait_requests()[0]
        self.assertEqual(req["suggestions"], self._expected_suggestions())
        self.assertIsNotNone(agent_permission.validate_request(req, req["id"]))
        self.assertTrue(self.inbox.respond(req, "defer"))
        self._finish(proc)

    def test_permission_without_suggestions_omits_field(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        req = self._wait_requests()[0]
        self.assertNotIn("suggestions", req)
        self.assertTrue(self.inbox.respond(req, "defer"))
        self._finish(proc)

    def test_permission_allow_always_outputs_updated_permissions(self):
        self._write_heartbeat()
        payload = self._perm_payload(permission_suggestions=self._perm_suggestions())
        proc = self._start("PermissionRequest", payload)
        req = self._wait_requests()[0]
        self.assertTrue(self.inbox.respond(req, "allow", always=True))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        result = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(result["hookEventName"], "PermissionRequest")
        decision = result["decision"]
        self.assertEqual(decision["behavior"], "allow")
        self.assertEqual(decision["updatedPermissions"],
                         self._expected_suggestions())
        self.assertEqual(set(decision), {"behavior", "updatedPermissions"})
        resolved = [l for l in self._events_lines()
                    if l["event"] == "PermissionResolved"]
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0]["decision"], "allow")

    def test_permission_always_without_suggestions_outputs_allow_json(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        req = self._wait_requests()[0]
        self.assertNotIn("suggestions", req)
        self._write_response(req, "allow", always=True)
        code, out, _err = self._finish(proc)
        self.assertEqual((code, out), (0, ALLOW_JSON))

    def test_permission_deny_or_defer_ignores_always(self):
        self._write_heartbeat()
        payload = self._perm_payload(permission_suggestions=self._perm_suggestions())
        proc = self._start("PermissionRequest", payload)
        req = self._wait_requests()[0]
        self._write_response(req, "deny", always=True)
        code, out, _err = self._finish(proc)
        self.assertEqual(code, 0)
        decision = json.loads(out)["hookSpecificOutput"]["decision"]
        self.assertEqual(decision["behavior"], "deny")
        self.assertNotIn("updatedPermissions", decision)
        proc = self._start("PermissionRequest", payload)
        req = self._wait_requests()[0]
        self._write_response(req, "defer", always=True)
        code, out, _err = self._finish(proc)
        self.assertEqual((code, out), (0, ""))

    # ---- PermissionRequest：计划批准（ExitPlanMode）----
    def test_permission_plan_allow_requests_auto_mode(self):
        self._write_heartbeat()
        plan_input = self._plan_input()
        proc = self._start("PermissionRequest", self._perm_payload(
            tool_name="ExitPlanMode", tool_input=plan_input,
            permission_mode="plan"))
        req = self._wait_requests()[0]
        self.assertEqual(req["kind"], "plan")
        self.assertEqual(req["plan"], plan_input["plan"])
        self.assertEqual(req["tool_name"], "ExitPlanMode")
        self.assertIn("ExitPlanMode", req["summary"])
        self.assertNotIn("suggestions", req)
        self.assertIsNotNone(agent_permission.validate_request(req, req["id"]))
        self._write_response(req, "allow", always=True)  # 计划批准不认 always
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        result = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(result["hookEventName"], "PermissionRequest")
        decision = result["decision"]
        self.assertEqual(decision["behavior"], "allow")
        self.assertEqual(decision["updatedPermissions"],
                         [{"type": "setMode", "mode": "auto",
                           "destination": "session"}])
        # 必须原样回传 updatedInput：ExitPlanMode requiresUserInteraction，
        # 不带 updatedInput 的 allow 会被 Claude Code 丢弃，原生框仍要手按回车
        self.assertEqual(decision["updatedInput"], plan_input)
        self.assertEqual(set(decision),
                         {"behavior", "updatedInput", "updatedPermissions"})
        resolved = [l for l in self._events_lines()
                    if l["event"] == "PermissionResolved"]
        self.assertEqual(resolved[-1]["decision"], "allow")
        self.assertFalse(os.path.exists(
            os.path.join(self.requests, req["id"] + ".json")))

    def test_permission_plan_allow_outside_plan_mode_is_plain_allow(self):
        self._write_heartbeat()
        plan_input = self._plan_input()
        proc = self._start("PermissionRequest", self._perm_payload(
            tool_name="ExitPlanMode", tool_input=plan_input,
            permission_mode="default"))
        req = self._wait_requests()[0]
        self.assertTrue(self.inbox.respond(req, "allow"))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        decision = json.loads(out)["hookSpecificOutput"]["decision"]
        self.assertEqual(decision, {"behavior": "allow",
                                    "updatedInput": plan_input})

    def test_permission_plan_invalid_structure_falls_back_to_native(self):
        self._write_heartbeat()
        for tool_input in ({}, {"plan": "   "}, {"plan": "x" * 13000}):
            res = self._run("PermissionRequest", self._perm_payload(
                tool_name="ExitPlanMode", tool_input=tool_input,
                permission_mode="plan"), wait_s="1")
            self.assertEqual((res.returncode, res.stdout), (0, ""),
                             tool_input)
        self.assertFalse(os.path.exists(self.requests)
                         and os.listdir(self.requests))
        self.assertFalse(any(l["event"] == "PermissionResolved"
                             for l in self._events_lines()))

    def test_permission_plan_deny_and_defer(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload(
            tool_name="ExitPlanMode", tool_input=self._plan_input(),
            permission_mode="plan"))
        req = self._wait_requests()[0]
        self.assertTrue(self.inbox.respond(req, "deny"))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        decision = json.loads(out)["hookSpecificOutput"]["decision"]
        self.assertEqual(decision["behavior"], "deny")
        self.assertIn("momoyu", decision["message"])
        self.assertIn("计划", decision["message"])
        self.assertNotIn("updatedPermissions", decision)
        resolved = [l for l in self._events_lines()
                    if l["event"] == "PermissionResolved"]
        self.assertEqual(resolved[-1]["decision"], "deny")
        proc = self._start("PermissionRequest", self._perm_payload(
            tool_name="ExitPlanMode", tool_input=self._plan_input(),
            permission_mode="plan"))
        req = self._wait_requests()[0]
        self.assertTrue(self.inbox.respond(req, "defer"))
        code, out, _err = self._finish(proc)
        self.assertEqual((code, out), (0, ""))

    # ---- PreToolUse：提问选择（ExitPlanMode 不再走此事件）----
    def test_pretool_other_tool_and_missing_tool_are_ignored(self):
        self._write_heartbeat()
        for payload in (self._pretool_payload("Bash", {"command": "ls"}),
                        self._pretool_payload("", {}),
                        self._pretool_payload("ExitPlanMode",
                                              self._plan_input())):
            res = self._run("PreToolUse", payload)
            self.assertEqual((res.returncode, res.stdout), (0, ""))
        self.assertEqual(self._events_lines(), [])
        self.assertFalse(os.path.exists(self.requests) and os.listdir(self.requests))

    def test_pretool_no_heartbeat_defers_immediately(self):
        start = time.time()
        res = self._run("PreToolUse", self._pretool_payload(
            "AskUserQuestion", self._question_input()))
        self.assertLess(time.time() - start, 3.0)
        self.assertEqual((res.returncode, res.stdout), (0, ""))
        lines = self._events_lines()
        self.assertEqual([l["event"] for l in lines], ["PermissionRequest"])
        self.assertFalse(os.path.exists(self.requests) and os.listdir(self.requests))

    def test_pretool_invalid_structure_falls_back_to_native(self):
        self._write_heartbeat()
        bad_inputs = (
            ("AskUserQuestion", {"questions": []}),
            ("AskUserQuestion", {"questions": [
                {"question": "重复", "header": "", "multiSelect": False,
                 "options": [{"label": "A"}]},
                {"question": "重复", "header": "", "multiSelect": False,
                 "options": [{"label": "A"}]},
            ]}),
            ("AskUserQuestion", {"questions": [
                {"question": "Q", "header": "", "multiSelect": False,
                 "options": [{"label": "A"}, {"label": "A"}]},
            ]}),
            ("AskUserQuestion", {"questions": [
                {"question": "Q", "header": "", "multiSelect": "yes",
                 "options": [{"label": "A"}]},
            ]}),
        )
        for tool, tool_input in bad_inputs:
            res = self._run("PreToolUse",
                            self._pretool_payload(tool, tool_input), wait_s="1")
            self.assertEqual((res.returncode, res.stdout), (0, ""), tool_input)
        self.assertFalse(os.path.exists(self.requests) and os.listdir(self.requests))

    def test_pretool_question_allow_with_answers(self):
        self._write_heartbeat()
        q_input = self._question_input()
        proc = self._start("PreToolUse", self._pretool_payload(
            "AskUserQuestion", q_input))
        req = self._wait_requests()[0]
        self.assertEqual(req["kind"], "question")
        self.assertEqual(req["questions"][0]["question"], "选哪个方案？")
        self.assertFalse(req["questions"][0]["multi_select"])
        self.assertTrue(req["questions"][1]["multi_select"])
        self.assertIsNotNone(agent_permission.validate_request(req, req["id"]))
        answers = {"选哪个方案？": "方案 B", "要哪些功能？": "甲, 丙"}
        self.assertTrue(self.inbox.respond(req, "allow", answers))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        result = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(result["hookEventName"], "PreToolUse")
        self.assertEqual(result["permissionDecision"], "allow")
        self.assertEqual(result["updatedInput"]["answers"], answers)
        self.assertEqual(result["updatedInput"]["questions"], q_input["questions"])
        resolved = [l for l in self._events_lines()
                    if l["event"] == "PermissionResolved"]
        self.assertEqual(resolved[-1]["decision"], "allow")

    def test_pretool_question_allow_with_custom_typed_answers(self):
        self._write_heartbeat()
        q_input = self._question_input()
        proc = self._start("PreToolUse", self._pretool_payload(
            "AskUserQuestion", q_input))
        req = self._wait_requests()[0]
        answers = {"选哪个方案？": "方案 C", "要哪些功能？": "甲, 我自己写"}
        self.assertTrue(self.inbox.respond(req, "allow", answers))
        code, out, err = self._finish(proc)
        self.assertEqual(code, 0, err)
        result = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(result["permissionDecision"], "allow")
        self.assertEqual(result["updatedInput"]["answers"], answers)
        resolved = [l for l in self._events_lines()
                    if l["event"] == "PermissionResolved"]
        self.assertEqual(resolved[-1]["decision"], "allow")

    def test_pretool_question_invalid_answers_fall_back_to_native(self):
        self._write_heartbeat()
        for bad in ({"选哪个方案？": "方案 B"},  # 缺题
                    {"选哪个方案？": "方案 A", "要哪些功能？": "丙, 甲"},  # 乱序
                    {"选哪个方案？": "方案 A", "要哪些功能？": "甲, 甲"},  # 重复
                    {"选哪个方案？": "方案 A", "要哪些功能？": ""},
                    {"选哪个方案？": "   ", "要哪些功能？": "甲"},
                    {"选哪个方案？": "x" * 1001, "要哪些功能？": "甲"}):
            proc = self._start("PreToolUse", self._pretool_payload(
                "AskUserQuestion", self._question_input()))
            req = self._wait_requests()[0]
            self._write_response(req, "allow", answers=bad)
            code, out, _err = self._finish(proc)
            self.assertEqual((code, out), (0, ""), bad)
        self.assertFalse(any(l["event"] == "PermissionResolved"
                             for l in self._events_lines()))
        self.assertFalse(os.path.exists(self.requests) and os.listdir(self.requests))

    # ---- 摘要脱敏与截断 ----
    def test_secrets_redacted_from_request(self):
        self._write_heartbeat()
        cmd = ('API_KEY=supersecret123 curl -H "Authorization: Bearer tok_abc" '
               'https://example.com')
        payload = self._perm_payload(tool_input={
            "command": cmd, "password": "hunter2",
            "env": {"MY_TOKEN": "tok_xyz"}})
        proc = self._start("PermissionRequest", payload)
        req = self._wait_requests()[0]
        blob = json.dumps(req, ensure_ascii=False)
        for secret in ("supersecret123", "tok_abc", "hunter2", "tok_xyz"):
            self.assertNotIn(secret, blob)
        self.assertIn("***", req["detail"])
        self.assertNotIn("tool_input", blob)
        self.assertNotIn("password", blob)
        self.assertTrue(self.inbox.respond(req, "defer"))
        self._finish(proc)

    def test_non_bash_tool_fields_and_redaction(self):
        self._write_heartbeat()
        payload = self._perm_payload(
            tool_name="Write",
            tool_input={"file_path": "/work/a.txt", "content": "hello"})
        proc = self._start("PermissionRequest", payload)
        req = self._wait_requests()[0]
        self.assertIn("Write", req["summary"])
        self.assertIn("/work/a.txt", req["summary"])
        self.assertEqual(req["detail"], "/work/a.txt")
        self.assertNotIn("hello", json.dumps(req))
        self.inbox.respond(req, "defer")
        self._finish(proc)

    def test_unknown_tool_and_long_input_truncated(self):
        self._write_heartbeat()
        long_cmd = "x" * 2000
        proc = self._start("PermissionRequest", self._perm_payload(
            tool_name="CustomTool",
            tool_input={"note": "line1\nline2", "big": long_cmd}))
        req = self._wait_requests()[0]
        self.assertLessEqual(len(req["summary"]), 160)
        self.assertLessEqual(len(req["detail"]), 800)
        self.assertNotIn("\n", req["summary"])
        self.assertIsNotNone(agent_permission.validate_request(req, req["id"]))
        self.inbox.respond(req, "defer")
        self._finish(proc)

    def test_request_file_is_valid_json_after_rename(self):
        self._write_heartbeat()
        proc = self._start("PermissionRequest", self._perm_payload())
        req = self._wait_requests()[0]
        leftovers = [n for n in os.listdir(self.requests)
                     if n.startswith(".momoyu-")]
        self.assertEqual(leftovers, [])
        self.assertTrue(re.match(r"^r_[A-Za-z0-9_-]{8,80}$", req["id"]))
        self.inbox.respond(req, "defer")
        self._finish(proc)


if __name__ == "__main__":
    unittest.main()
