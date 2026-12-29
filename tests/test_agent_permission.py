# -*- coding: utf-8 -*-
"""agent_permission 纯逻辑单元测试（无 Tk / 无网络，只用临时目录）。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import agent.agent_permission as ap

NOW = 1_800_000_000.0
REQ_ID = "r_12345678-abcd-ef01"
NONCE = "0123456789abcdef0123456789abcdef"


def _request(req_id: str = REQ_ID, **overrides) -> dict:
    data = {
        "v": 1,
        "id": req_id,
        "nonce": NONCE,
        "created_ts": NOW - 5.0,
        "expires_ts": NOW + 300.0,
        "session": "sess-1",
        "project": "momoyu",
        "tool_name": "Bash",
        "tool_use_id": "toolu_1",
        "summary": "Bash · npm test",
        "detail": "npm test",
    }
    data.update(overrides)
    return data


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-ap-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inbox = ap.AgentInbox(self.tmp, clock=lambda: NOW)

    def _put_request(self, req: dict, name: str | None = None) -> str:
        directory = self.inbox.requests_dir()
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, (name or req["id"]) + ".json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(req, fh)
        return path

    def _read(self, path: str) -> dict:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)


class WriteAtomicTests(_Base):
    def test_writes_and_creates_dirs(self):
        path = os.path.join(self.tmp, "deep", "dir", "a.json")
        ap.write_json_atomic(path, {"a": 1, "中文": "值"})
        self.assertEqual(self._read(path), {"a": 1, "中文": "值"})
        self.assertEqual(os.listdir(os.path.dirname(path)), ["a.json"])

    def test_failure_leaves_no_temp_file(self):
        path = os.path.join(self.tmp, "b.json")
        with self.assertRaises(TypeError):
            ap.write_json_atomic(path, {"bad": object()})
        self.assertEqual(os.listdir(self.tmp), [])


class HeartbeatOkTests(_Base):
    def _write_hb(self, obj) -> str:
        path = os.path.join(self.tmp, "heartbeat.json")
        with open(path, "w", encoding="utf-8") as fh:
            if isinstance(obj, str):
                fh.write(obj)
            else:
                json.dump(obj, fh)
        return path

    def test_valid_heartbeat(self):
        path = self._write_hb({"v": 1, "ts": NOW - 1.0, "pid": 1, "confirm": True})
        self.assertTrue(ap.heartbeat_ok(path, NOW))
        self.assertTrue(ap.heartbeat_ok(path, NOW + 7.0))

    def test_stale_or_future_heartbeat(self):
        path = self._write_hb({"v": 1, "ts": NOW - 9.0, "confirm": True})
        self.assertFalse(ap.heartbeat_ok(path, NOW))
        path = self._write_hb({"v": 1, "ts": NOW + 1.0, "confirm": True})
        self.assertFalse(ap.heartbeat_ok(path, NOW))

    def test_bad_fields(self):
        for bad in ({"v": 2, "ts": NOW, "confirm": True},
                    {"v": True, "ts": NOW, "confirm": True},
                    {"v": 1, "ts": NOW, "confirm": False},
                    {"v": 1, "ts": NOW, "confirm": "true"},
                    {"v": 1, "ts": "x", "confirm": True},
                    {"v": 1, "ts": NOW, "confirm": True, "pid": 1} | {"v": 1, "ts": float("nan")},
                    [1, 2], "not json"):
            path = self._write_hb(bad)
            self.assertFalse(ap.heartbeat_ok(path, NOW), bad)
        self.assertFalse(ap.heartbeat_ok(os.path.join(self.tmp, "missing.json"), NOW))


class HeartbeatInboxTests(_Base):
    def test_heartbeat_write_and_fresh(self):
        self.assertFalse(self.inbox.heartbeat_fresh())
        self.assertTrue(self.inbox.heartbeat())
        self.assertTrue(self.inbox.heartbeat_fresh())
        data = self._read(self.inbox.heartbeat_path())
        self.assertEqual(data["v"], 1)
        self.assertEqual(data["confirm"], True)
        self.assertEqual(data["pid"], os.getpid())
        self.assertAlmostEqual(data["ts"], NOW)

    def test_offline_removes_heartbeat(self):
        self.inbox.heartbeat()
        self.inbox.offline()
        self.assertFalse(os.path.exists(self.inbox.heartbeat_path()))
        self.inbox.offline()

    def test_heartbeat_stale_with_clock(self):
        self.inbox.heartbeat()
        self.assertFalse(self.inbox.heartbeat_fresh(NOW + 9.0))


class EnsureDirsCacheTests(_Base):
    def test_ensure_dirs_cached_after_first_success(self):
        with mock.patch.object(ap.os, "makedirs",
                               wraps=ap.os.makedirs) as makedirs:
            self.assertTrue(self.inbox.heartbeat())
            first = makedirs.call_count
            self.assertGreaterEqual(first, 1)
            self.assertTrue(self.inbox.heartbeat())
            # 第二次只保留 write_json_atomic 自身对目标目录的一次 makedirs
            self.assertEqual(makedirs.call_count - first, 1)

    def test_write_failure_resets_dir_cache(self):
        self.assertTrue(self.inbox.heartbeat())
        self.assertTrue(self.inbox._dirs_ready)
        with mock.patch.object(ap, "write_json_atomic",
                               side_effect=OSError("boom")):
            self.assertFalse(self.inbox.heartbeat())
        self.assertFalse(self.inbox._dirs_ready)
        self.assertTrue(self.inbox.heartbeat())


class ValidateRequestTests(_Base):
    def test_valid_request(self):
        req = ap.validate_request(_request(), REQ_ID, NOW)
        self.assertEqual(req["id"], REQ_ID)
        self.assertEqual(req["summary"], "Bash · npm test")

    def test_optional_fields_may_be_empty(self):
        req = ap.validate_request(_request(session="", project=""), REQ_ID, NOW)
        self.assertEqual(req["session"], "")
        self.assertEqual(req["project"], "")

    def test_rejects_wrong_id_or_bad_shape(self):
        for raw in (None, [], "x", {}, _request(v=2), _request(v=True),
                    _request(id="r_other12345"), _request(nonce="xyz"),
                    _request(nonce="0" * 8), _request(created_ts="a"),
                    _request(created_ts=NOW + 10, expires_ts=NOW + 5),
                    _request(created_ts=NOW, expires_ts=NOW + 999),
                    _request(tool_name=""), _request(summary=""),
                    _request(detail=""), _request(summary="x" * 241),
                    _request(detail="x" * 1201), _request(tool_name=123)):
            self.assertIsNone(ap.validate_request(raw, REQ_ID, NOW), raw)

    def test_expired_request_rejected_when_now_given(self):
        raw = _request(expires_ts=NOW - 1.0)
        self.assertIsNone(ap.validate_request(raw, REQ_ID, NOW))
        self.assertIsNotNone(ap.validate_request(raw, REQ_ID))


class PendingTests(_Base):
    def test_sorted_by_created_ts(self):
        self._put_request(_request("r_bbbbbbbb-1", created_ts=NOW - 1))
        self._put_request(_request("r_aaaaaaaa-1", created_ts=NOW - 9))
        self._put_request(_request("r_cccccccc-1", created_ts=NOW - 5))
        ids = [r["id"] for r in self.inbox.pending()]
        self.assertEqual(ids, ["r_aaaaaaaa-1", "r_cccccccc-1", "r_bbbbbbbb-1"])

    def test_skips_expired_invalid_and_mismatched(self):
        self._put_request(_request("r_goodgood-1"))
        self._put_request(_request("r_expired0-1", expires_ts=NOW - 1))
        self._put_request(_request("r_okokokok-1"), name="r_okokokok-1")  # id 匹配
        self._put_request(_request("r_mismatch-1"), name="r_otherone-1")
        self._put_request(_request("../evil"), name="..evil")
        self._put_request(_request("r_huge0000-1", summary="x" * 500))
        bad = os.path.join(self.inbox.requests_dir(), "r_broken00-1.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{bad json")
        self._put_request(_request("r_bigbigbig-1"))
        big = self.inbox.request_path("r_bigbigbig-1")
        with open(big, "w", encoding="utf-8") as fh:
            fh.write("x" * (ap.REQUEST_MAX_BYTES + 10))
        ids = [r["id"] for r in self.inbox.pending()]
        self.assertEqual(ids, ["r_goodgood-1", "r_okokokok-1"])

    def test_missing_dir_is_empty(self):
        self.assertEqual(self.inbox.pending(), [])


class RespondTests(_Base):
    def test_respond_writes_matching_response(self):
        req = _request()
        self.assertTrue(self.inbox.respond(req, "allow"))
        data = self._read(self.inbox.response_path(REQ_ID))
        self.assertEqual(data["v"], 1)
        self.assertEqual(data["id"], REQ_ID)
        self.assertEqual(data["nonce"], NONCE)
        self.assertEqual(data["decision"], "allow")
        self.assertEqual(data["reason"], "user")
        self.assertAlmostEqual(data["ts"], NOW)
        leftovers = [n for n in os.listdir(self.inbox.responses_dir())
                     if n.startswith(".")]
        self.assertEqual(leftovers, [])

    def test_rejects_bad_decision_or_id(self):
        req = _request()
        for decision in ("", "yes", "ALLOW", None, 1):
            self.assertFalse(self.inbox.respond(req, decision))
        self.assertFalse(os.path.exists(self.inbox.response_path(REQ_ID)))
        for bad in (None, [], {"id": "../x", "nonce": NONCE},
                    {"id": REQ_ID, "nonce": "bad"},
                    {"id": 123, "nonce": NONCE}):
            self.assertFalse(self.inbox.respond(bad, "allow"))

    def test_respond_idempotent_same_nonce(self):
        req = _request()
        self.inbox.respond(req, "allow")
        self.assertTrue(self.inbox.respond(req, "deny"))
        data = self._read(self.inbox.response_path(REQ_ID))
        self.assertEqual(data["decision"], "allow")

    def test_respond_defer_and_deny(self):
        for idx, decision in enumerate(("deny", "defer")):
            req_id = f"r_decision-{idx}"
            req = _request(req_id)
            self.assertTrue(self.inbox.respond(req, decision))
            self.assertEqual(
                self._read(self.inbox.response_path(req_id))["decision"],
                decision)


def _questions() -> list[dict]:
    return [
        {"question": "选哪个方案？", "header": "方案", "multi_select": False,
         "options": [
             {"label": "方案 A", "description": "先改 A"},
             {"label": "方案 B", "description": ""},
         ]},
        {"question": "要哪些功能？", "header": "功能", "multi_select": True,
         "options": [
             {"label": "甲", "description": ""},
             {"label": "乙", "description": ""},
             {"label": "丙", "description": ""},
         ]},
    ]


class KindTests(_Base):
    def test_missing_kind_defaults_to_permission(self):
        req = ap.validate_request(_request(), REQ_ID, NOW)
        self.assertEqual(req["kind"], "permission")
        self.assertNotIn("plan", req)
        self.assertNotIn("questions", req)

    def test_unknown_kind_rejected(self):
        for bad in ("", "approval", 1, True, None):
            self.assertIsNone(ap.validate_request(
                _request(kind=bad), REQ_ID, NOW), bad)

    def test_plan_request_validated(self):
        raw = _request(kind="plan", tool_name="ExitPlanMode",
                       plan="# 计划\n1. 改 A")
        req = ap.validate_request(raw, REQ_ID, NOW)
        self.assertEqual(req["kind"], "plan")
        self.assertEqual(req["plan"], "# 计划\n1. 改 A")
        for bad in (None, "", "   ", 123, "x" * 13000, "a\x00b"):
            self.assertIsNone(ap.validate_request(
                _request(kind="plan", plan=bad), REQ_ID, NOW), repr(bad))

    def test_question_request_validated(self):
        raw = _request(kind="question", tool_name="AskUserQuestion",
                       questions=_questions())
        req = ap.validate_request(raw, REQ_ID, NOW)
        self.assertEqual(req["kind"], "question")
        self.assertEqual(len(req["questions"]), 2)
        self.assertEqual(req["questions"][0]["options"][0],
                         {"label": "方案 A", "description": "先改 A"})
        self.assertFalse(req["questions"][0]["multi_select"])
        self.assertTrue(req["questions"][1]["multi_select"])

    def test_question_validation_rejects_bad_shapes(self):
        base = _questions()
        bad_lists = (
            None, [], "x", [{} for _ in range(5)],
            [dict(base[0], question="   ")],
            [dict(base[0], question=123)],
            [dict(base[0], question="x" * 501)],
            [dict(base[0], question="a\x00b")],
            [base[0], dict(base[1], question=base[0]["question"])],
            [dict(base[0], multi_select="true")],
            [dict(base[0], multi_select=1)],
            [dict(base[0], options=[])],
            [dict(base[0], options=[{"label": "L"}] * 7)],
            [dict(base[0], options=[{"label": "A"}, {"label": "A"}])],
            [dict(base[0], options=[{"label": ""}])],
            [dict(base[0], options=[{"label": "A", "description": "x" * 301}])],
            [dict(base[0], options=["A"])],
            [dict(base[0], header="x" * 41)],
            [dict(base[0], header=1)],
        )
        for bad in bad_lists:
            self.assertIsNone(ap.validate_questions(bad), repr(bad)[:120])
            self.assertIsNone(ap.validate_request(
                _request(kind="question", questions=bad), REQ_ID, NOW))

    def test_validate_questions_allows_empty_header_and_desc(self):
        raw = [{"question": "Q", "multi_select": False,
                "options": [{"label": "A"}]}]
        out = ap.validate_questions(raw)
        self.assertEqual(out[0]["header"], "")
        self.assertEqual(out[0]["options"][0]["description"], "")

    def test_validate_answers_single_and_multi(self):
        req = ap.validate_request(
            _request(kind="question", questions=_questions()), REQ_ID, NOW)
        ok = ap.validate_answers(
            req, {"选哪个方案？": "方案 B", "要哪些功能？": "甲, 丙"})
        self.assertEqual(ok, {"选哪个方案？": "方案 B", "要哪些功能？": "甲, 丙"})
        self.assertEqual(ap.validate_answers(
            req, {"选哪个方案？": "方案 A", "要哪些功能？": "乙"})["要哪些功能？"], "乙")

    def test_validate_answers_rejects_incomplete_or_invalid(self):
        req = ap.validate_request(
            _request(kind="question", questions=_questions()), REQ_ID, NOW)
        bads = (
            None, [], "x",
            {"选哪个方案？": "方案 A"},
            {"选哪个方案？": "方案 A", "要哪些功能？": "甲", "多余": "x"},
            {"选哪个方案？": "", "要哪些功能？": "甲"},
            {"选哪个方案？": "   ", "要哪些功能？": "甲"},
            {"选哪个方案？": "自\n定义", "要哪些功能？": "甲"},
            {"选哪个方案？": "方案 A", "要哪些功能？": ""},
            {"选哪个方案？": "方案 A", "要哪些功能？": "丙, 甲"},
            {"选哪个方案？": "方案 A", "要哪些功能？": "甲, 甲"},
            {"选哪个方案？": " 方案 A", "要哪些功能？": "甲"},
            {"选哪个方案？": "方案 A ", "要哪些功能？": "甲"},
            {"选哪个方案？": 1, "要哪些功能？": "甲"},
            {"选哪个方案？": "方案 A", "要哪些功能？": "x" * 1001},
            {"选哪个方案？": "x" * 1001, "要哪些功能？": "甲"},
            {1: "方案 A", "要哪些功能？": "甲"},
        )
        for bad in bads:
            self.assertIsNone(ap.validate_answers(req, bad), repr(bad)[:120])
        self.assertIsNone(ap.validate_answers(
            ap.validate_request(_request(), REQ_ID, NOW), {"a": "b"}))
        self.assertIsNone(ap.validate_answers("x", {"a": "b"}))

    def test_validate_answers_accepts_custom_typed_text(self):
        req = ap.validate_request(
            _request(kind="question", questions=_questions()), REQ_ID, NOW)
        custom = {"选哪个方案？": "方案 C", "要哪些功能？": "甲, 我自己写"}
        self.assertEqual(ap.validate_answers(req, custom), custom)
        self.assertEqual(ap.validate_answers(
            req, {"选哪个方案？": "都不要", "要哪些功能？": "乙自定 义"})[
                "要哪些功能？"], "乙自定 义")
        self.assertEqual(ap.validate_answers(
            req, {"选哪个方案？": "都不要", "要哪些功能？": "只要丙"})[
                "要哪些功能？"], "只要丙")
        self.assertEqual(ap.validate_answers(
            req, {"选哪个方案？": "都不要", "要哪些功能？": "甲, 乙, 自定义"})[
                "要哪些功能？"], "甲, 乙, 自定义")

    def test_respond_question_requires_valid_answers(self):
        raw = _request("r_question-1", kind="question", questions=_questions())
        req = ap.validate_request(raw, raw["id"], NOW)
        self.assertFalse(self.inbox.respond(req, "allow"))
        self.assertFalse(self.inbox.respond(req, "allow", {"选哪个方案？": "方案 A"}))
        self.assertFalse(os.path.exists(self.inbox.response_path(req["id"])))
        answers = {"选哪个方案？": "方案 A", "要哪些功能？": "甲, 乙"}
        self.assertTrue(self.inbox.respond(req, "allow", answers))
        data = self._read(self.inbox.response_path(req["id"]))
        self.assertEqual(data["decision"], "allow")
        self.assertEqual(data["answers"], answers)

    def test_respond_question_defer_needs_no_answers(self):
        raw = _request("r_question-2", kind="question", questions=_questions())
        req = ap.validate_request(raw, raw["id"], NOW)
        self.assertTrue(self.inbox.respond(req, "defer"))
        data = self._read(self.inbox.response_path(req["id"]))
        self.assertEqual(data["decision"], "defer")
        self.assertNotIn("answers", data)

    def test_respond_plan_and_permission_do_not_write_answers(self):
        raw = _request("r_plan0000-1", kind="plan", plan="# 计划")
        req = ap.validate_request(raw, raw["id"], NOW)
        self.assertTrue(self.inbox.respond(req, "allow", {"x": "y"}))
        data = self._read(self.inbox.response_path(req["id"]))
        self.assertEqual(data["decision"], "allow")
        self.assertNotIn("answers", data)

    def test_pending_returns_kind_fields(self):
        self._put_request(_request("r_plan0000-1", kind="plan", plan="# 计划"))
        self._put_request(_request("r_question-1", kind="question",
                                   questions=_questions()))
        self._put_request(_request("r_perm0000-1"))
        found = {r["id"]: r for r in self.inbox.pending()}
        self.assertEqual(set(found), {"r_plan0000-1", "r_question-1",
                                      "r_perm0000-1"})
        self.assertEqual(found["r_plan0000-1"]["kind"], "plan")
        self.assertEqual(found["r_perm0000-1"]["kind"], "permission")
        self.assertEqual(len(found["r_question-1"]["questions"]), 2)


def _suggestions() -> list[dict]:
    return [{
        "type": "addRules",
        "rules": [{"toolName": "Bash", "ruleContent": "npm test"}],
        "behavior": "allow",
        "destination": "localSettings",
    }]


class SuggestionTests(_Base):
    def test_validate_suggestions_valid_and_normalized(self):
        raw = [{
            "type": "addRules",
            "rules": [
                {"toolName": " Bash ", "ruleContent": "npm test", "extra": 1},
                {"toolName": "Read", "ruleContent": "   "},
            ],
            "behavior": "allow",
            "destination": "session",
            "mode": "bypassPermissions",
        }]
        out = ap.validate_suggestions(raw)
        self.assertEqual(out, [{
            "type": "addRules",
            "rules": [{"toolName": "Bash", "ruleContent": "npm test"},
                      {"toolName": "Read"}],
            "behavior": "allow",
            "destination": "session",
        }])

    def test_validate_suggestions_drops_invalid_items_and_rules(self):
        raw = [
            "x", None,
            {"type": "setMode", "mode": "acceptEdits", "destination": "session"},
            {"type": "addRules", "rules": [{"toolName": "Bash"}],
             "behavior": "deny", "destination": "session"},
            {"type": "addRules", "rules": [{"toolName": "Bash"}],
             "behavior": "allow", "destination": "cloudSettings"},
            {"type": "addRules", "rules": [], "behavior": "allow",
             "destination": "session"},
            {"type": "addRules", "rules": [], "behavior": "allow",
             "destination": "session"},
        ]
        self.assertIsNone(ap.validate_suggestions(raw))
        raw.append({
            "type": "addRules",
            "rules": [
                {"toolName": ""},
                {"toolName": "Bash\nrm"},
                {"toolName": "Bash", "ruleContent": 5},
                {"toolName": "Bash", "ruleContent": "x" * 501},
                {"toolName": "Bash", "ruleContent": "ok"},
            ],
            "behavior": "allow",
            "destination": "projectSettings",
        })
        out = ap.validate_suggestions(raw)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["rules"], [{"toolName": "Bash", "ruleContent": "ok"}])

    def test_validate_suggestions_caps_entries_and_rules(self):
        many_rules = {"type": "addRules",
                      "rules": [{"toolName": f"T{i}"} for i in range(12)],
                      "behavior": "allow", "destination": "session"}
        out = ap.validate_suggestions([many_rules] * 9)
        self.assertEqual(len(out), ap.SUGGESTION_MAX_ENTRIES)
        self.assertEqual(len(out[0]["rules"]), ap.SUGGESTION_RULES_MAX)
        for bad in (None, {}, "x", 1):
            self.assertIsNone(ap.validate_suggestions(bad), bad)

    def test_validate_request_keeps_suggestions_only_for_permission(self):
        req = ap.validate_request(_request(suggestions=_suggestions()), REQ_ID, NOW)
        self.assertEqual(req["suggestions"], _suggestions())
        self.assertNotIn("suggestions",
                         ap.validate_request(_request(), REQ_ID, NOW))
        plan = ap.validate_request(
            _request(kind="plan", plan="# 计划", suggestions=_suggestions()),
            REQ_ID, NOW)
        self.assertNotIn("suggestions", plan)
        question = ap.validate_request(
            _request(kind="question", questions=_questions(),
                     suggestions=_suggestions()), REQ_ID, NOW)
        self.assertNotIn("suggestions", question)
        bad = ap.validate_request(_request(suggestions="x"), REQ_ID, NOW)
        self.assertNotIn("suggestions", bad)

    def test_respond_always_writes_flag_only_for_permission_allow(self):
        raw = _request("r_always00-1", suggestions=_suggestions())
        req = ap.validate_request(raw, raw["id"], NOW)
        self.assertTrue(self.inbox.respond(req, "allow", always=True))
        data = self._read(self.inbox.response_path(req["id"]))
        self.assertEqual(data["decision"], "allow")
        self.assertTrue(data["always"])
        self.assertNotIn("answers", data)

    def test_respond_always_rejected_without_suggestions_or_wrong_kind(self):
        raw = _request("r_always01-1")
        req = ap.validate_request(raw, raw["id"], NOW)
        self.assertFalse(self.inbox.respond(req, "allow", always=True))
        self.assertFalse(os.path.exists(self.inbox.response_path(req["id"])))
        raw_plan = _request("r_always02-1", kind="plan", plan="# 计划",
                            suggestions=_suggestions())
        plan = ap.validate_request(raw_plan, raw_plan["id"], NOW)
        self.assertFalse(self.inbox.respond(plan, "allow", always=True))
        raw_q = _request("r_always03-1", kind="question",
                         questions=_questions(), suggestions=_suggestions())
        q = ap.validate_request(raw_q, raw_q["id"], NOW)
        answers = {"选哪个方案？": "方案 A", "要哪些功能？": "甲"}
        self.assertFalse(self.inbox.respond(q, "allow", answers,
                                            always=True))

    def test_respond_always_rejects_non_bool_or_non_allow(self):
        raw = _request("r_always04-1", suggestions=_suggestions())
        req = ap.validate_request(raw, raw["id"], NOW)
        for bad in ("yes", 1, None, []):
            self.assertFalse(self.inbox.respond(req, "allow", always=bad))
        for decision in ("deny", "defer"):
            self.assertFalse(self.inbox.respond(req, decision, always=True))
        self.assertFalse(os.path.exists(self.inbox.response_path(req["id"])))
        self.assertTrue(self.inbox.respond(req, "allow"))
        data = self._read(self.inbox.response_path(req["id"]))
        self.assertNotIn("always", data)


class CleanupTests(_Base):
    def test_removes_expired_request_keeps_fresh(self):
        expired = self._put_request(_request("r_expired0-1",
                                             expires_ts=NOW - 61.0))
        fresh = self._put_request(_request("r_fresh000-1"))
        removed = self.inbox.cleanup()
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(expired))
        self.assertTrue(os.path.exists(fresh))

    def test_expired_but_within_grace_kept(self):
        path = self._put_request(_request("r_grace000-1", expires_ts=NOW - 30.0))
        self.assertEqual(self.inbox.cleanup(), 0)
        self.assertTrue(os.path.exists(path))

    def test_orphan_responses(self):
        os.makedirs(self.inbox.responses_dir(), exist_ok=True)
        orphan = self.inbox.response_path("r_orphan00-1")
        alive = self.inbox.response_path(REQ_ID)
        self._put_request(_request())
        for path in (orphan, alive):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{}")
        os.utime(orphan, (NOW - 120, NOW - 120))
        os.utime(alive, (NOW - 120, NOW - 120))
        removed = self.inbox.cleanup()
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(orphan))
        self.assertTrue(os.path.exists(alive))

    def test_recent_orphan_response_kept(self):
        os.makedirs(self.inbox.responses_dir(), exist_ok=True)
        orphan = self.inbox.response_path("r_orphan00-1")
        with open(orphan, "w", encoding="utf-8") as fh:
            fh.write("{}")
        os.utime(orphan, (NOW - 10, NOW - 10))
        self.assertEqual(self.inbox.cleanup(), 0)
        self.assertTrue(os.path.exists(orphan))

    def test_old_temp_files_removed(self):
        os.makedirs(self.inbox.requests_dir(), exist_ok=True)
        old_tmp = os.path.join(self.inbox.requests_dir(), ".momoyu-old")
        new_tmp = os.path.join(self.inbox.requests_dir(), ".momoyu-new")
        for path in (old_tmp, new_tmp):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x")
        os.utime(old_tmp, (NOW - 700, NOW - 700))
        os.utime(new_tmp, (NOW - 10, NOW - 10))
        self.assertEqual(self.inbox.cleanup(), 1)
        self.assertFalse(os.path.exists(old_tmp))
        self.assertTrue(os.path.exists(new_tmp))

    def test_invalid_json_request_old_removed(self):
        os.makedirs(self.inbox.requests_dir(), exist_ok=True)
        bad = os.path.join(self.inbox.requests_dir(), "r_badjson0-1.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("oops")
        os.utime(bad, (NOW - 700, NOW - 700))
        self.assertEqual(self.inbox.cleanup(), 1)
        self.assertFalse(os.path.exists(bad))

    def test_stale_heartbeat_removed_fresh_kept(self):
        self.inbox.heartbeat()
        path = self.inbox.heartbeat_path()
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"v": 1, "ts": NOW - 100.0, "confirm": True}, fh)
        os.utime(path, (NOW - 100, NOW - 100))
        self.assertEqual(self.inbox.cleanup(), 1)
        self.assertFalse(os.path.exists(path))
        self.inbox.heartbeat()
        self.assertEqual(self.inbox.cleanup(), 0)
        self.assertTrue(os.path.exists(self.inbox.heartbeat_path()))

    def test_cleanup_idempotent_and_never_raises(self):
        self.assertEqual(self.inbox.cleanup(), 0)
        self.assertEqual(self.inbox.cleanup(), 0)
        broken = ap.AgentInbox(self.tmp, clock=lambda: (_ for _ in ()).throw(RuntimeError()))
        self.assertEqual(broken.cleanup(), 0)
        self.assertFalse(broken.heartbeat())
        self.assertFalse(broken.respond(_request(), "allow"))
        self.assertFalse(broken.heartbeat_fresh())


if __name__ == "__main__":
    unittest.main()
