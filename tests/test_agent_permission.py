# -*- coding: utf-8 -*-
"""agent_permission 纯逻辑单元测试（无 Tk / 无网络，只用临时目录）。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

import agent_permission as ap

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
