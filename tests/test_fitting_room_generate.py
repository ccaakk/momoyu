# -*- coding: utf-8 -*-
"""fitting_room_generate 测试：追加动作的任务提交、轮询状态机、下载安装与异常路径。

不访问真实试衣间服务器：HTTP 用本机 127.0.0.1 临时服务，皮肤包用合成帧。
"""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from PIL import Image, ImageDraw

import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_generate as frg
import pet.pet_skin as pet_skin

SKIN_ID = "pet-abc-123456"
TOKEN = "frp_testtoken_secret"


def frame_png():
    img = Image.new("RGBA", (480, 640), (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle((140, 160, 340, 600), fill=(200, 120, 90, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def mini_png():
    buf = io.BytesIO()
    Image.new("RGBA", (80, 80), (200, 120, 90, 255)).save(buf, format="PNG")
    return buf.getvalue()


def make_manifest(new_actions=("dance", "eat"), skin_id=SKIN_ID):
    idle = ["idle_0", "idle_1", "idle_2", "idle_3"]
    waving = ["waving_0", "waving_1", "waving_2", "waving_3"]
    frames = {k: f"{k}.png" for k in idle + waving}
    actions = {"waving": list(waving)}
    steps = {"waving": 150}
    for name in new_actions:
        keys = [f"{name}_{i}" for i in range(4)]
        frames.update({k: f"{k}.png" for k in keys})
        actions[name] = keys
        steps[name] = 140
    return {
        "schema": 1,
        "id": skin_id,
        "display_name": "测试皮肤",
        "window": {"w": 240, "h": 320},
        "canvas": {"w": 480, "h": 640, "baseline_y": 600,
                   "center_x": 240, "align": "canvas"},
        "scale": 1.0,
        "anchor": {"bottom_y": 300},
        "head_box": [70, 60, 170, 160],
        "mouth_point": [120, 175],
        "bubble": {"top": 6, "pad": 14, "max_width": 196},
        "safe_margin": {"top": 28, "bottom": 4, "left": 8, "right": 8},
        "motion": {"breath_sy": 1.012, "bob_px": 2,
                   "idle_step_ms": 360, "action_step_ms": 140},
        "outline": {"color": "#0B1B2E", "threshold": 130, "grow": 0},
        "fx": {"kind": "hearts", "count": [2, 4], "colors": ["#FF9DB3"]},
        "frames": frames,
        "idle_cycle": idle,
        "actions": actions,
        "action_steps_ms": steps,
        "action_labels": {name: {"dance": "跳舞", "eat": "干饭",
                                "sleep": "打盹"}.get(name, name)
                          for name in new_actions},
        "mini": "mini.png",
        "source": {"provider": "fitting-room", "slug": skin_id,
                   "kind": "pet-atlas"},
    }


def make_bundle(new_actions=("dance", "eat"), skin_id=SKIN_ID):
    manifest = make_manifest(new_actions, skin_id)
    png = frame_png()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pet.json",
                    json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
        for fname in manifest["frames"].values():
            zf.writestr(fname, png)
        zf.writestr("mini.png", mini_png())
    return buf.getvalue()


class _Server:
    """本机 127.0.0.1 临时 HTTP 服务；routes: (method, path) -> 可调用或 (status, ctype, body)。"""

    def __init__(self, routes):
        self.routes = dict(routes)
        self.seen = []      # [(method, path, headers, body_bytes)]
        self.server = None

    def __enter__(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.seen.append((method, self.path, dict(self.headers), body))
                route = outer.routes.get((method, self.path))
                if callable(route):
                    route = route(method, self.path, dict(self.headers), body)
                if route is None:
                    status, ctype, payload = 404, "application/json", {
                        "error": "not found"}
                else:
                    status, ctype, payload = route[:3]
                if isinstance(payload, (dict, list)):
                    payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                elif isinstance(payload, str):
                    payload = payload.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):  # noqa: N802 - http.server 命名约定
                self._serve("GET")

            def do_POST(self):  # noqa: N802 - http.server 命名约定
                self._serve("POST")

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{port}"
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        return False


def _job_payload(job_id="pact-job1", skin_id=SKIN_ID, status="running",
                 done=0, total=2, actions=("dance", "eat")):
    return {
        "jobId": job_id,
        "skinId": skin_id,
        "actions": list(actions),
        "requestId": "rid",
        "status": status,
        "progress": {"done": done, "total": total},
        "message": "正在生成新动作…",
        "startedAt": "2026-12-29T01:00:00.000Z",
    }


class ValidateTests(unittest.TestCase):
    def test_validate_actions(self):
        self.assertEqual(frg.validate_actions(["dance", "eat", "sleep"]),
                         ["dance", "eat", "sleep"])
        self.assertEqual(frg.validate_actions(["dance", "dance"]), ["dance"])
        for bad in ([], None, "dance", ["moonwalk"], ["dance", 1],
                    ["dance"] * 5):
            if bad == ["dance"] * 5:
                self.assertEqual(len(frg.validate_actions(bad)), 1)
                continue
            with self.assertRaises(frc.FittingRoomError, msg=repr(bad)):
                frg.validate_actions(bad)

    def test_request_id_and_prompt(self):
        rid = frg.new_request_id()
        self.assertRegex(rid, r"^[0-9a-f]{32}$")
        self.assertNotEqual(rid, frg.new_request_id())
        self.assertEqual(frg.clean_prompt("  小幅度  "), "小幅度")
        self.assertEqual(frg.clean_prompt("a" * 600), "a" * 500)
        self.assertEqual(frg.clean_prompt(None), "")
        self.assertEqual(frg.clean_prompt(123), "")

    def test_next_poll_action_pure(self):
        done = frg.ActionJob(job_id="j", skin_id=SKIN_ID, status="succeeded",
                             actions=("dance",))
        failed = frg.ActionJob(job_id="j", skin_id=SKIN_ID, status="failed",
                               actions=("dance",), error="boom")
        running = frg.ActionJob(job_id="j", skin_id=SKIN_ID, status="running",
                                actions=("dance",))
        queued = frg.ActionJob(job_id="j", skin_id=SKIN_ID, status="queued",
                               actions=("dance",))
        self.assertEqual(frg.next_poll_action(done, 1.0, 10.0), "done")
        self.assertEqual(frg.next_poll_action(done, 99.0, 10.0), "done")
        self.assertEqual(frg.next_poll_action(failed, 1.0, 10.0), "failed")
        self.assertEqual(frg.next_poll_action(running, 1.0, 10.0), "wait")
        self.assertEqual(frg.next_poll_action(queued, 1.0, 10.0), "wait")
        self.assertEqual(frg.next_poll_action(running, 10.0, 10.0), "timeout")
        self.assertEqual(frg.next_poll_action({"status": "running"}, 1.0, 10.0),
                         "wait")


class GenerateTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {
            frc.ENV_BASE_URL: "",
            frc.ENV_TOKEN: "",
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def _cfg(self, base):
        return {"base_url": base, "token": TOKEN}

    def test_start_poll_generate_and_install_success(self):
        bundle = make_bundle(("dance", "eat"))
        sha = hashlib.sha256(bundle).hexdigest()
        polls = {"n": 0}
        seen_bodies = []
        act_path = f"/api/pet/skins/{SKIN_ID}/actions"
        job_path = f"/api/pet/skins/{SKIN_ID}/action-jobs/pact-job1"
        bundle_path = f"/api/pet/skins/{SKIN_ID}/bundle"

        def on_start(_m, _p, _h, body):
            seen_bodies.append(json.loads(body.decode("utf-8")))
            job = _job_payload()
            job["requestId"] = seen_bodies[-1]["requestId"]
            return 202, "application/json", job

        def on_poll(_m, _p, _h, _b):
            polls["n"] += 1
            if polls["n"] < 2:
                return 200, "application/json", _job_payload(done=1)
            job = _job_payload(status="succeeded", done=2)
            job.update({
                "bundleSha256": sha,
                "bundleBytes": len(bundle),
                "skin": {"updatedAt": "2026-12-29T01:05:00.000Z"},
            })
            return 200, "application/json", job

        routes = {
            ("POST", act_path): on_start,
            ("GET", job_path): on_poll,
            ("GET", bundle_path): (200, "application/zip", bundle),
        }
        with _Server(routes) as srv:
            progress = []
            name, display = frg.generate_and_install(
                self._cfg(srv.base), SKIN_ID, ["dance", "eat"],
                prompt="动作幅度小一点", progress=progress.append,
                poll_interval=0.01, deadline_s=5.0, root=self.root)
            seen = srv.seen
        self.assertEqual((name, display), (f"fitting-{SKIN_ID}", "测试皮肤"))
        # 请求头与请求体：Bearer 令牌、requestId/actions/prompt。
        post = next(s for s in seen if s[0] == "POST")
        self.assertEqual(post[2].get("Authorization"), f"Bearer {TOKEN}")
        self.assertTrue(seen_bodies[0]["requestId"])
        self.assertEqual(seen_bodies[0]["actions"], ["dance", "eat"])
        self.assertEqual(seen_bodies[0]["prompt"], "动作幅度小一点")
        # 轮询到 succeeded 后下载并安装；所有请求都带 Bearer。
        for _m, _p, headers, _b in seen:
            self.assertEqual(headers.get("Authorization"), f"Bearer {TOKEN}")
        self.assertEqual(polls["n"], 2)
        self.assertTrue(any("正在" in line or "下载" in line or "安装" in line
                            for line in progress))
        # 安装进临时 skins_root，pet_skin 能加载出 dance/eat 动作。
        skin = pet_skin.load_skin(os.path.join(self.root, name))
        self.assertIn("dance", skin.actions)
        self.assertIn("eat", skin.actions)
        self.assertIn("waving", skin.actions)
        with open(os.path.join(self.root, name, ".fitting-meta.json"),
                  encoding="utf-8") as f:
            meta = json.load(f)
        self.assertEqual(meta["bundle_sha256"], sha)

    def test_sha_mismatch_rejected_without_half_install(self):
        bundle = make_bundle(("dance",))
        act_path = f"/api/pet/skins/{SKIN_ID}/actions"
        job_path = f"/api/pet/skins/{SKIN_ID}/action-jobs/pact-job1"
        bundle_path = f"/api/pet/skins/{SKIN_ID}/bundle"

        def on_poll(_m, _p, _h, _b):
            job = _job_payload(status="succeeded", done=1, total=1,
                               actions=("dance",))
            job.update({"bundleSha256": "0" * 64, "bundleBytes": len(bundle)})
            return 200, "application/json", job

        routes = {
            ("POST", act_path): (202, "application/json", _job_payload(
                total=1, actions=("dance",))),
            ("GET", job_path): on_poll,
            ("GET", bundle_path): (200, "application/zip", bundle),
        }
        with _Server(routes) as srv:
            with self.assertRaises(frc.FittingRoomFormatError):
                frg.generate_and_install(
                    self._cfg(srv.base), SKIN_ID, ["dance"],
                    poll_interval=0.01, deadline_s=5.0, root=self.root)
        self.assertEqual(
            [n for n in os.listdir(self.root) if n.startswith("fitting-")], [])
        self.assertNotIn(TOKEN, str(sys.exc_info()))

    def test_job_failed_no_download(self):
        act_path = f"/api/pet/skins/{SKIN_ID}/actions"
        job_path = f"/api/pet/skins/{SKIN_ID}/action-jobs/pact-job1"
        bundle_path = f"/api/pet/skins/{SKIN_ID}/bundle"

        def on_poll(_m, _p, _h, _b):
            job = _job_payload(status="failed", done=0, total=1,
                               actions=("sleep",))
            job["error"] = "4K 不可用，已回退 480 母版"
            return 200, "application/json", job

        with _Server({
            ("POST", act_path): (202, "application/json", _job_payload(
                total=1, actions=("sleep",))),
            ("GET", job_path): on_poll,
            ("GET", bundle_path): (200, "application/zip", make_bundle(("sleep",))),
        }) as srv:
            with self.assertRaises(frc.FittingRoomError) as ctx:
                frg.generate_and_install(
                    self._cfg(srv.base), SKIN_ID, ["sleep"],
                    poll_interval=0.01, deadline_s=5.0, root=self.root)
            self.assertIn("4K 不可用", str(ctx.exception))
            self.assertFalse(any(m == "GET" and p == bundle_path
                                 for m, p, _h, _b in srv.seen))
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_timeout_and_cancel(self):
        act_path = f"/api/pet/skins/{SKIN_ID}/actions"
        job_path = f"/api/pet/skins/{SKIN_ID}/action-jobs/pact-job1"
        routes = {
            ("POST", act_path): (202, "application/json", _job_payload()),
            ("GET", job_path): (200, "application/json", _job_payload()),
        }
        with _Server(routes) as srv:
            with self.assertRaises(frc.FittingRoomNetworkError) as ctx:
                frg.generate_and_install(
                    self._cfg(srv.base), SKIN_ID, ["dance", "eat"],
                    poll_interval=0.01, deadline_s=0.05, root=self.root)
            self.assertIn("超时", str(ctx.exception))
        with _Server(routes) as srv:
            with self.assertRaises(frc.FittingRoomError) as ctx:
                frg.generate_and_install(
                    self._cfg(srv.base), SKIN_ID, ["dance", "eat"],
                    poll_interval=0.01, deadline_s=5.0, root=self.root,
                    cancel=lambda: True)
            self.assertIn("取消", str(ctx.exception))

    def test_start_conflict_and_token_not_leaked(self):
        bundle_path = f"/api/pet/skins/{SKIN_ID}/bundle"
        act_path = f"/api/pet/skins/{SKIN_ID}/actions"
        with _Server({
            ("POST", act_path): (409, "application/json",
                                 {"error": "这个桌宠皮肤正在生成动作"}),
        }) as srv:
            with self.assertRaises(frc.FittingRoomError) as ctx:
                frg.start_action_job(self._cfg(srv.base), SKIN_ID, ["dance"])
            self.assertIn("正在生成动作", str(ctx.exception))
            self.assertNotIn(TOKEN, str(ctx.exception))
            path, method = srv.seen[0][1], srv.seen[0][0]
            self.assertEqual((method, path), ("POST", act_path))
        with _Server({
            ("POST", act_path): (401, "application/json", {"error": "bad"}),
        }) as srv:
            with self.assertRaises(frc.FittingRoomError) as ctx:
                frg.start_action_job(self._cfg(srv.base), SKIN_ID, ["dance"])
            self.assertNotIn(TOKEN, str(ctx.exception))
            self.assertIn("令牌", str(ctx.exception))
        # 本地参数非法在发请求之前就拒绝。
        routes = {}
        with _Server(routes) as srv:
            with self.assertRaises(frc.FittingRoomError):
                frg.start_action_job(self._cfg(srv.base), SKIN_ID, [])
            with self.assertRaises(frc.FittingRoomError):
                frg.start_action_job(self._cfg(srv.base), SKIN_ID, ["moonwalk"])
            with self.assertRaises(frc.FittingRoomError):
                frg.start_action_job(self._cfg(srv.base), "bad id", ["dance"])
            self.assertEqual(srv.seen, [])
        # 429 退避后重试：第一次 429，第二次 202。
        attempts = {"n": 0}

        def on_start(*_args):
            attempts["n"] += 1
            if attempts["n"] == 1:
                return 429, "application/json", {"error": "too many"}
            return 202, "application/json", _job_payload(total=1, actions=("dance",))

        with mock.patch.object(frg.time, "sleep"):
            with _Server({("POST", act_path): on_start}) as srv:
                job = frg.start_action_job(self._cfg(srv.base), SKIN_ID, ["dance"])
        self.assertEqual(job.job_id, "pact-job1")
        self.assertEqual(attempts["n"], 2)
        self.assertNotIn(TOKEN, str(job.raw))

    def test_poll_mismatched_job_or_skin_rejected(self):
        job_path = f"/api/pet/skins/{SKIN_ID}/action-jobs/pact-job1"
        with _Server({
            ("GET", job_path): (200, "application/json",
                                _job_payload(skin_id="pet-other-1")),
        }) as srv:
            with self.assertRaises(frc.FittingRoomFormatError):
                frg.poll_action_job(self._cfg(srv.base), SKIN_ID, "pact-job1")
        with _Server({
            ("GET", job_path): (200, "application/json",
                                _job_payload(job_id="pact-other")),
        }) as srv:
            with self.assertRaises(frc.FittingRoomFormatError):
                frg.poll_action_job(self._cfg(srv.base), SKIN_ID, "pact-job1")
        with self.assertRaises(frc.FittingRoomError):
            frg.poll_action_job({"base_url": "https://x.test", "token": TOKEN},
                                SKIN_ID, "bad job id!")

    def test_import_has_no_network_side_effects(self):
        code = (
            "import urllib.request, socket\n"
            "def _boom(*a, **k): raise RuntimeError('network during import')\n"
            "urllib.request.urlopen = _boom\n"
            "urllib.request.OpenerDirector.open = _boom\n"
            "socket.create_connection = _boom\n"
            "import fitting_room.fitting_room_generate as m\n"
            "assert m.ALLOWED_ACTIONS == ('dance', 'eat', 'sleep')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()