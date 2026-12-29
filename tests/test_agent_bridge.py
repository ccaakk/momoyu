# -*- coding: utf-8 -*-
"""agent_bridge 单元测试：确认面板附着 / 挂起、心跳联动与 SessionEnd 补 defer（无真实 Tk）。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import agent_bridge
import agent_watch

NOW = 1_800_000_000.0


class FakeRoot:
    """占位 root：bridge 纯逻辑测试不需要真实 Tk。"""


class FakePet:
    def __init__(self, exists: bool = True, viewable: bool = True,
                 closed: bool = False):
        self._closed = closed
        self._exists = exists
        self._viewable = viewable

    def winfo_exists(self) -> bool:
        return self._exists

    def winfo_viewable(self) -> bool:
        return self._viewable


class FakeApp:
    def __init__(self, pet=None):
        self.root = FakeRoot()
        self.pet = pet


class FakeController:
    def __init__(self):
        self.resumes = 0
        self.suspends: list[str] = []
        self.refreshes: list[list] = []
        self.active = False
        self.fail_refresh = False

    def resume(self) -> None:
        self.resumes += 1
        self.active = True

    def suspend(self, reason: str = "") -> None:
        self.suspends.append(reason)
        self.active = False

    def refresh(self, pending=None) -> None:
        if self.fail_refresh:
            raise RuntimeError("refresh broke")
        self.refreshes.append(list(pending or []))


class _BridgeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="momoyu-ab-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.data = os.path.join(self.tmp, "data")
        self.proj = os.path.join(self.home, ".claude", "projects", "proj-a")
        os.makedirs(self.data)
        os.makedirs(self.proj)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""})
        env.start()
        self.addCleanup(env.stop)
        self.now = NOW
        self.pet = FakePet()
        self.app = FakeApp(self.pet)
        self.cfg = {"enabled": True, "confirm": True}
        self.controllers: list[FakeController] = []
        self.factory_kwargs = None
        self.factory_error = None

    def _bridge(self):
        def factory(**kwargs):
            self.factory_kwargs = kwargs
            if self.factory_error is not None:
                raise self.factory_error
            ctrl = FakeController()
            self.controllers.append(ctrl)
            return ctrl

        return agent_bridge.AgentBridge(
            self.app, self.data, cfg=lambda: self.cfg, ui_factory=factory,
            home=self.home, clock=lambda: self.now)

    def _events(self, lines: list[dict]) -> None:
        path = os.path.join(self.data, agent_watch.EVENTS_FILE_NAME)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(line) + "\n" for line in lines))

    def _write_transcript(self, name: str, offset: float) -> str:
        dt = datetime.fromtimestamp(NOW + offset, tz=timezone.utc)
        stamp = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        line = json.dumps({
            "type": "assistant", "timestamp": stamp,
            "message": {"role": "assistant", "stop_reason": "tool_use",
                        "content": [{"type": "tool_use", "name": "Bash"}]}})
        path = os.path.join(self.proj, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(line + "\n")
        os.utime(path, (self.now, self.now))
        return path

    def _put_request(self, req_id: str = "r_12345678-abcd-ef01",
                     session: str = "s1", **overrides) -> dict:
        req = {
            "v": 1, "id": req_id,
            "nonce": "0123456789abcdef0123456789abcdef",
            "created_ts": self.now - 2.0, "expires_ts": self.now + 300.0,
            "session": session, "project": "proj-a", "tool_name": "Bash",
            "tool_use_id": "t1", "summary": "Bash · ls", "detail": "ls",
        }
        req.update(overrides)
        directory = os.path.join(self.data, "agent_confirm", "requests")
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, req_id + ".json"), "w",
                  encoding="utf-8") as fh:
            json.dump(req, fh)
        return req

    def _response(self, req_id: str) -> dict | None:
        path = os.path.join(self.data, "agent_confirm", "responses",
                            req_id + ".json")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)


class BridgeAttachTests(_BridgeBase):
    def test_disabled_does_not_attach(self):
        self.cfg = {"enabled": False, "confirm": True}
        b = self._bridge()
        self.assertEqual(b.poll(), "")
        self.assertEqual(self.controllers, [])
        self.assertFalse(os.path.exists(b.inbox().heartbeat_path()))
        self.assertFalse(b.status()["ui_attached"])

    def test_confirm_off_does_not_attach(self):
        self.cfg = {"enabled": True, "confirm": False}
        b = self._bridge()
        b.poll()
        self.assertEqual(self.controllers, [])
        self.assertFalse(os.path.exists(b.inbox().heartbeat_path()))

    def test_no_pet_or_unusable_pet_does_not_attach(self):
        for pet in (None, FakePet(closed=True), FakePet(exists=False),
                    FakePet(viewable=False)):
            self.app.pet = pet
            b = self._bridge()
            b.poll()
            self.assertEqual(self.controllers, [], pet)
            self.assertFalse(os.path.exists(b.inbox().heartbeat_path()))

    def test_active_lazily_creates_controller_and_heartbeat(self):
        b = self._bridge()
        b.poll()
        self.assertEqual(len(self.controllers), 1)
        ctrl = self.controllers[0]
        self.assertEqual(ctrl.resumes, 1)
        self.assertEqual(ctrl.refreshes, [[]])
        self.assertTrue(b.inbox().heartbeat_fresh())
        st = b.status()
        self.assertTrue(st["ui_attached"])
        self.assertTrue(st["panel_active"])
        b.poll()
        self.assertEqual(len(self.controllers), 1)
        self.assertEqual(ctrl.resumes, 2)
        self.assertEqual(set(self.factory_kwargs),
                         {"root", "pet_getter", "pending_getter", "respond"})
        self.assertIs(self.factory_kwargs["pet_getter"](), self.pet)

    def test_pet_closed_suspends_and_removes_heartbeat(self):
        b = self._bridge()
        b.poll()
        ctrl = self.controllers[0]
        self.pet._closed = True
        b.poll()
        self.assertEqual(ctrl.suspends, ["inactive"])
        self.assertFalse(ctrl.active)
        self.assertFalse(os.path.exists(b.inbox().heartbeat_path()))
        self.assertFalse(b.status()["ui_attached"])
        self.assertFalse(b.status()["panel_active"])

    def test_toggle_confirm_off_suspends(self):
        b = self._bridge()
        b.poll()
        ctrl = self.controllers[0]
        self.cfg["confirm"] = False
        b.poll()
        self.assertEqual(ctrl.suspends, ["inactive"])
        self.assertFalse(os.path.exists(b.inbox().heartbeat_path()))

    def test_pending_requests_passed_to_controller(self):
        b = self._bridge()
        req = self._put_request()
        b.poll()
        ctrl = self.controllers[0]
        self.assertEqual([r["id"] for r in ctrl.refreshes[-1]], [req["id"]])
        self.assertEqual(b.status()["pending"], 1)


class BridgeDeferTests(_BridgeBase):
    def test_session_end_defers_pending_request(self):
        b = self._bridge()
        req = self._put_request(session="s1")
        self._events([{"v": 1, "ts": self.now - 1, "event": "SessionEnd",
                       "session": "s1"}])
        b.poll()
        ctrl = self.controllers[0]
        self.assertEqual(ctrl.refreshes[-1], [])
        resp = self._response(req["id"])
        self.assertIsNotNone(resp)
        self.assertEqual(resp["decision"], "defer")
        self.assertEqual(resp["nonce"], req["nonce"])

    def test_session_end_only_defers_matching_session(self):
        b = self._bridge()
        req1 = self._put_request("r_aaaa0000-1", session="s1")
        req2 = self._put_request("r_bbbb0000-2", session="s2")
        self._events([{"v": 1, "ts": self.now - 1, "event": "SessionEnd",
                       "session": "s1"}])
        b.poll()
        ctrl = self.controllers[0]
        self.assertEqual([r["id"] for r in ctrl.refreshes[-1]], [req2["id"]])
        self.assertEqual(self._response(req1["id"])["decision"], "defer")
        self.assertIsNone(self._response(req2["id"]))

    def test_respond_request_requires_enabled_and_confirm(self):
        b = self._bridge()
        req = self._put_request()
        self.assertTrue(b.respond_request(req, "allow"))
        self.assertEqual(self._response(req["id"])["decision"], "allow")
        req2 = self._put_request("r_cccc0000-3", session="s3")
        self.cfg["confirm"] = False
        self.assertFalse(b.respond_request(req2, "allow"))
        self.assertIsNone(self._response(req2["id"]))


class BridgeErrorTests(_BridgeBase):
    def test_factory_exception_recorded_state_preserved(self):
        self._write_transcript("s1.jsonl", 0)
        self.factory_error = RuntimeError("no panel")
        b = self._bridge()
        self.assertEqual(b.poll(), "working")
        self.assertEqual(b.state, "working")
        st = b.status()
        self.assertIn("RuntimeError", st["ui_error"])
        self.assertTrue(b.inbox().heartbeat_fresh())
        self.factory_error = None
        self.assertEqual(b.poll(), "working")
        self.assertEqual(len(self.controllers), 1)
        self.assertEqual(b.status()["ui_error"], "")

    def test_controller_refresh_exception_recorded(self):
        self._write_transcript("s1.jsonl", 0)
        b = self._bridge()
        b.poll()
        ctrl = self.controllers[0]
        ctrl.fail_refresh = True
        self.assertEqual(b.poll(), "working")
        self.assertIn("refresh broke", b.status()["ui_error"])
        ctrl.fail_refresh = False
        self.assertEqual(b.poll(), "working")
        self.assertEqual(b.status()["ui_error"], "")

    def test_reexports(self):
        self.assertEqual(agent_bridge.DEFAULT_CONFIG,
                         agent_watch.DEFAULT_CONFIG)
        self.assertEqual(agent_bridge.clean_config({"enabled": True}),
                         {"enabled": True, "confirm": False})


if __name__ == "__main__":
    unittest.main()
