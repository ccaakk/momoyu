# -*- coding: utf-8 -*-
"""试衣间桌宠客户端测试：配置/地址校验、HTTP 鉴权与重定向、皮肤包安装与卸载。

不访问真实试衣间服务器：HTTP 用本机 127.0.0.1 临时服务，皮肤包用合成帧。
"""

import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from PIL import Image, ImageDraw

import fitting_room.fitting_room_client as frc
import pet.pet_skin as pet_skin

FRAME_KEYS = (
    "idle_0", "idle_1", "idle_2", "idle_3",
    "waving_0", "waving_1", "waving_2", "waving_3",
    "jumping_0", "jumping_1", "jumping_2", "jumping_3",
    "waiting_0", "waiting_1", "waiting_2", "waiting_3",
)
SKIN_ID = "pet-abc-123456"


def frame_png(opaque=False):
    """480x640 透明背景 + 中间一个不透明矩形；opaque=True 时整张不透明。"""
    if opaque:
        img = Image.new("RGBA", (480, 640), (200, 120, 90, 255))
    else:
        img = Image.new("RGBA", (480, 640), (0, 0, 0, 0))
        ImageDraw.Draw(img).rectangle((140, 160, 340, 600),
                                       fill=(200, 120, 90, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def mini_png():
    buf = io.BytesIO()
    Image.new("RGBA", (80, 80), (200, 120, 90, 255)).save(buf, format="PNG")
    return buf.getvalue()


def make_manifest(skin_id=SKIN_ID, display="测试皮肤", provider="fitting-room"):
    return {
        "schema": 1,
        "id": skin_id,
        "display_name": display,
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
        "frames": {k: f"{k}.png" for k in FRAME_KEYS},
        "idle_cycle": list(FRAME_KEYS[:4]),
        "actions": {
            "waving": list(FRAME_KEYS[4:8]),
            "jumping": list(FRAME_KEYS[8:12]),
            "waiting": list(FRAME_KEYS[12:16]),
        },
        "action_steps_ms": {"waving": 150, "jumping": 110, "waiting": 180},
        "mini": "mini.png",
        "source": {"provider": provider, "slug": skin_id,
                   "kind": "pet-action-sheet"},
    }


def make_zip(entries):
    """entries: 文件名 -> bytes/str；保持插入顺序。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            if isinstance(data, str):
                data = data.encode("utf-8")
            elif isinstance(data, (dict, list)):
                data = json.dumps(data, ensure_ascii=False).encode("utf-8")
            zf.writestr(name, data)
    return buf.getvalue()


def make_bundle(manifest=None, *, drop=(), extra=None, opaque=False,
                frame_override=None):
    manifest = manifest if manifest is not None else make_manifest()
    entries = {}
    if "pet.json" not in drop:
        entries["pet.json"] = manifest
    frame_bytes = frame_override if frame_override is not None \
        else frame_png(opaque=opaque)
    for fname in manifest["frames"].values():
        if fname in drop:
            continue
        entries[fname] = frame_bytes
    mini = manifest.get("mini")
    if mini and mini not in drop:
        entries[mini] = mini_png()
    for name, data in (extra or {}).items():
        entries[name] = data
    return make_zip(entries)


class _Server:
    """本机 127.0.0.1 临时 HTTP 服务；routes: path -> (status, ctype, body) 或 callable。"""

    def __init__(self, routes):
        self.routes = dict(routes)
        self.seen = []      # [(path, headers)]
        self.server = None

    def __enter__(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - http.server 命名约定
                outer.seen.append((self.path, dict(self.headers)))
                route = outer.routes.get(self.path)
                if callable(route):
                    route = route(self)
                if route is None:
                    status, ctype, body = 404, "application/json", {
                        "error": "not found"}
                    extra_headers = {}
                else:
                    if len(route) == 4:
                        status, ctype, body, extra_headers = route
                    else:
                        status, ctype, body = route
                        extra_headers = {}
                if isinstance(body, dict):
                    body = json.dumps(body, ensure_ascii=False).encode("utf-8")
                elif isinstance(body, str):
                    body = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for key, value in extra_headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        return False


SKIN_ITEM = {
    "id": SKIN_ID,
    "displayName": "测试皮肤",
    "status": "succeeded",
    "createdAt": "2026-12-28T01:00:00.000Z",
    "updatedAt": "2026-12-28T01:02:00.000Z",
    "slotLabel": "正面全身",
    "idleCycle": list(FRAME_KEYS[:4]),
    "actions": {"waving": list(FRAME_KEYS[4:8]),
                "jumping": list(FRAME_KEYS[8:12]),
                "run_left": list(FRAME_KEYS[4:8]),
                "run_right": list(FRAME_KEYS[4:8]),
                "running": list(FRAME_KEYS[4:8]),
                "review": list(FRAME_KEYS[12:16]),
                "failed": list(FRAME_KEYS[12:16])},
    "actionStepsMs": {"waving": 150, "jumping": 110,
                      "run_left": 90, "run_right": 90, "running": 90,
                      "review": 180, "failed": 160},
    "bundleBytes": 300000,
    "bundleUrl": f"/api/pet/skins/{SKIN_ID}/bundle",
}


class ConfigTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {
            frc.ENV_BASE_URL: "",
            frc.ENV_TOKEN: "",
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_clean_defaults_and_fields(self):
        default = {"base_url": frc.DEFAULT_BASE_URL, "token": "",
                   "auto_update_check": False, "auto_update_check_hours": 6}
        self.assertEqual(frc.clean_fitting_config(None), default)
        self.assertEqual(frc.clean_fitting_config("bad"), default)
        got = frc.clean_fitting_config(
            {"base_url": " https://x.test/ ", "token": "  tok  ",
             "auto_update_check": "on", "auto_update_check_hours": 12})
        self.assertEqual(got, {"base_url": "https://x.test", "token": "tok",
                               "auto_update_check": True,
                               "auto_update_check_hours": 12})
        got = frc.clean_fitting_config({"base_url": "", "token": ""})
        self.assertEqual(got, {"base_url": "", "token": "",
                               "auto_update_check": False,
                               "auto_update_check_hours": 6})

    def test_clean_auto_update_fields_clamp(self):
        for raw, want in ((0, 1), (-5, 1), (999, 168), ("x", 6),
                          (True, 6), (float("nan"), 6),
                          (float("inf"), 6), (None, 6)):
            got = frc.clean_fitting_config({"auto_update_check_hours": raw})
            self.assertEqual(got["auto_update_check_hours"], want,
                             msg=repr(raw))
        for raw, want in (("yes", True), ("off", False), (1, True),
                          (0, False), ("bad", False), (None, False)):
            got = frc.clean_fitting_config({"auto_update_check": raw})
            self.assertEqual(got["auto_update_check"], want, msg=repr(raw))

    def test_env_override(self):
        with mock.patch.dict(os.environ, {
                frc.ENV_BASE_URL: " https://env.test/ ",
                frc.ENV_TOKEN: "envtok"}):
            got = frc.effective_config(
                {"base_url": "https://cfg.test", "token": "cfgtok"})
        self.assertEqual(got, {"base_url": "https://env.test",
                               "token": "envtok",
                               "auto_update_check": False,
                               "auto_update_check_hours": 6})
        # 空环境变量不覆盖
        with mock.patch.dict(os.environ, {frc.ENV_TOKEN: "  "}):
            got = frc.effective_config({"base_url": "https://cfg.test",
                                        "token": "cfgtok"})
        self.assertEqual(got["token"], "cfgtok")

    def test_validate_base_url(self):
        self.assertEqual(frc.validate_base_url("https://fit.example.com/"),
                         "https://fit.example.com")
        self.assertEqual(frc.validate_base_url("http://127.0.0.1:8080/"),
                         "http://127.0.0.1:8080")
        self.assertEqual(frc.validate_base_url("http://localhost:1234"),
                         "http://localhost:1234")
        bad = ("", "http://example.com", "ftp://x", "file:///x",
               "https://user:pass@example.com", "https://example.com/?a=1",
               "https://example.com/#x", "https://")
        for url in bad:
            with self.assertRaises(frc.FittingRoomError, msg=url):
                frc.validate_base_url(url)

    def test_pet_page_url(self):
        self.assertEqual(frc.pet_page_url({"base_url": "https://x.test/"}),
                         "https://x.test/#/pet")
        with self.assertRaises(frc.FittingRoomError):
            frc.pet_page_url({"base_url": "http://example.com"})


class RedirectTests(unittest.TestCase):
    def test_redirect_same_origin_only(self):
        handler = frc._SameOriginRedirect()
        req = frc.urllib.request.Request(
            "https://a.example.com/api/pet/skins")
        self.assertIsNotNone(handler.redirect_request(
            req, None, 302, "Found", {},
            "https://a.example.com/api/pet/skins"))
        with self.assertRaises(frc.FittingRoomError):
            handler.redirect_request(
                req, None, 302, "Found", {},
                "https://b.example.com/api/pet/skins")

    def test_cross_origin_redirect_is_refused_over_http(self):
        with _Server({}) as srv:
            # 同端口但 host 为 localhost，与 127.0.0.1 不同源
            srv.routes["/api/pet/skins"] = lambda _h: (
                302, "text/plain", "",
                {"Location": f"http://localhost:{srv.port}/api/pet/skins"})
            cfg = {"base_url": srv.base, "token": "tok"}
            with self.assertRaises(frc.FittingRoomError) as ctx:
                frc.list_skins(cfg)
            self.assertIn("跨源", str(ctx.exception))
            self.assertEqual(len(srv.seen), 1)   # 没有跟随跳转


class HttpTests(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {
            frc.ENV_BASE_URL: "",
            frc.ENV_TOKEN: "",
        })
        self._env.start()
        self.addCleanup(self._env.stop)

    def _auth_route(self, handler):
        auth = handler.headers.get("Authorization") or ""
        if auth != "Bearer tok":
            return 401, "application/json", {"error": "未登录"}
        return 200, "application/json", {"skins": [SKIN_ITEM]}

    def test_list_skins_and_bearer_header(self):
        routes = {
            "/api/pet/skins": self._auth_route,
            "/api/pet/skins?limit=1&offset=0": self._auth_route,
        }
        with _Server(routes) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            skins = frc.list_skins(cfg)
            self.assertEqual(len(skins), 1)
            skin = skins[0]
            self.assertEqual(skin.id, SKIN_ID)
            self.assertEqual(skin.display_name, "测试皮肤")
            self.assertEqual(skin.status, "succeeded")
            self.assertEqual(skin.slot_label, "正面全身")
            self.assertEqual(len(skin.idle_cycle), 4)
            self.assertIn("待机 4 帧", skin.action_summary())
            self.assertIn("挥手 4 帧", skin.action_summary())
            self.assertIn("向左跑 4 帧", skin.action_summary())
            self.assertIn("向右跑 4 帧", skin.action_summary())
            self.assertIn("忙碌 4 帧", skin.action_summary())
            self.assertIn("张望 4 帧", skin.action_summary())
            self.assertIn("沮丧 4 帧", skin.action_summary())
            self.assertEqual(skin.bundle_bytes, 300000)
            self.assertEqual(srv.seen[0][0], "/api/pet/skins")
            self.assertEqual(srv.seen[0][1].get("Authorization"),
                             "Bearer tok")
            self.assertEqual(frc.test_connection(cfg), 1)

    def test_401_reports_token_message(self):
        with _Server({"/api/pet/skins": self._auth_route}) as srv:
            cfg = {"base_url": srv.base, "token": "wrong"}
            with self.assertRaises(frc.FittingRoomError) as ctx:
                frc.list_skins(cfg)
            self.assertIn("个人令牌无效或已撤销", str(ctx.exception))

    def test_missing_token_is_rejected_locally(self):
        with _Server({"/api/pet/skins": self._auth_route}) as srv:
            cfg = {"base_url": srv.base, "token": ""}
            with self.assertRaises(frc.FittingRoomError):
                frc.list_skins(cfg)
        self.assertEqual(srv.seen, [])   # 没填令牌不应发请求

    def test_request_refuses_non_pet_paths(self):
        with _Server({}) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            with self.assertRaises(frc.FittingRoomError):
                frc._request(cfg, "/api/looksets")
        self.assertEqual(srv.seen, [])

    def test_download_bundle(self):
        bundle = make_bundle()
        with _Server({f"/api/pet/skins/{SKIN_ID}/bundle":
                      lambda _h: (200, "application/zip", bundle)}) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            got = frc.download_bundle(cfg, SKIN_ID)
            self.assertEqual(got, bundle)
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.download_bundle({"base_url": srv.base, "token": "tok"},
                                "../etc")
        with _Server({f"/api/pet/skins/{SKIN_ID}/bundle":
                      lambda _h: (200, "text/plain", "not a zip")}) as srv:
            with self.assertRaises(frc.FittingRoomFormatError):
                frc.download_bundle({"base_url": srv.base, "token": "tok"},
                                    SKIN_ID)

    def test_network_error(self):
        with mock.patch.object(frc, "time", mock.Mock()):
            cfg = {"base_url": "http://127.0.0.1:1", "token": "tok"}
            with self.assertRaises(frc.FittingRoomNetworkError):
                frc.list_skins(cfg)


class _SkinDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        patcher = mock.patch.dict(os.environ, {
            "WORKTIMER_SKINS_DIR": self.root,
        })
        patcher.start()
        self.addCleanup(patcher.stop)


class InstallTests(_SkinDirCase):
    def test_install_list_and_uninstall(self):
        progress = []
        bundle = make_bundle()
        name, display = frc.install_skin(bundle, progress=progress.append)
        self.assertEqual(name, f"fitting-{SKIN_ID}")
        self.assertEqual(display, "测试皮肤")
        path = os.path.join(self.root, name)
        self.assertEqual(
            sorted(os.listdir(path)),
            sorted(["pet.json", "mini.png", ".fitting-meta.json"]
                   + [f"{k}.png" for k in FRAME_KEYS]))
        self.assertEqual(progress, ["解包皮肤…", "校验皮肤…"])
        self.assertEqual(
            [n for n in os.listdir(self.root) if n.startswith(".")], [])
        skin = pet_skin.load_skin(path)
        self.assertEqual(len(skin.idle_keys), 4)
        self.assertEqual(set(skin.actions),
                         {"waving", "jumping", "waiting"})
        listed = frc.list_installed()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], name)
        self.assertEqual(listed[0]["slug"], SKIN_ID)
        self.assertEqual(listed[0]["display_name"], "测试皮肤")
        self.assertTrue(listed[0]["installed_at"])
        self.assertEqual(listed[0]["source_updated_at"], "")
        self.assertEqual(listed[0]["bundle_sha256"],
                         hashlib.sha256(bundle).hexdigest())

        frc.uninstall(name)
        self.assertFalse(os.path.isdir(path))
        self.assertEqual(frc.list_installed(), [])
        # 不存在时静默成功
        frc.uninstall(name)

    def test_reinstall_replaces_existing(self):
        name, _ = frc.install_skin(make_bundle(
            make_manifest(display="旧名字")))
        with open(os.path.join(self.root, name, "pet.json"),
                  encoding="utf-8") as f:
            self.assertEqual(json.load(f)["display_name"], "旧名字")
        name2, display2 = frc.install_skin(make_bundle(
            make_manifest(display="新名字")))
        self.assertEqual(name2, name)
        self.assertEqual(display2, "新名字")
        with open(os.path.join(self.root, name, "pet.json"),
                  encoding="utf-8") as f:
            self.assertEqual(json.load(f)["display_name"], "新名字")
        self.assertFalse([n for n in os.listdir(self.root)
                          if n.startswith(".")])

    def _reject(self, bundle, needle=None):
        with self.assertRaises(frc.FittingRoomFormatError) as ctx:
            frc.install_skin(bundle)
        if needle:
            self.assertIn(needle, str(ctx.exception))
        self.assertEqual(os.listdir(self.root), [])
        return str(ctx.exception)

    def test_rejects_zip_slip_and_bad_paths(self):
        base_entries = {"pet.json": make_manifest(),
                        **{f"{k}.png": frame_png() for k in FRAME_KEYS},
                        "mini.png": mini_png()}
        for bad in ("../evil.png", "/abs.png", "sub/nested.png",
                    "a\\b.png", "C:/drive.png", "frames/"):
            entries = dict(base_entries)
            entries[bad] = b"x"
            self._reject(make_zip(entries), "非法路径")
        # 重复文件
        entries = dict(base_entries)
        entries["./pet.json"] = base_entries["pet.json"]
        # "./pet.json" 归一化后为 "pet.json"（parts 过滤空段），目录越界检查
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(make_zip(entries))

    def test_rejects_unexpected_and_missing_files(self):
        self._reject(make_bundle(extra={"evil.txt": b"x"}),
                     "未预期的文件")
        self._reject(make_bundle(drop=("waving_0.png",)),
                     "缺少文件")
        self._reject(make_bundle(drop=("pet.json",)), "缺少 pet.json")
        self._reject(make_bundle(drop=("mini.png",)), "缺少文件")

    def test_rejects_wrong_provider_and_bad_id(self):
        self._reject(make_bundle(make_manifest(provider="petdex")),
                     "不是试衣间")
        self._reject(make_bundle(make_manifest(skin_id="evil-1")),
                     "id 非法")
        self._reject(make_bundle(make_manifest(skin_id="../x")),
                     "id 非法")

    def test_rejects_broken_manifest_and_non_zip(self):
        entries = {"pet.json": "not json", "mini.png": mini_png()}
        self._reject(make_zip(entries), "pet.json 无法解析")
        self._reject(make_zip({"pet.json": ["list"]}), "格式异常")
        self._reject(b"not a zip at all", "不是有效的 zip")
        self._reject(b"PK\x03\x04broken", "不是有效的 zip")

    def test_rejects_frame_failing_pet_skin_validation(self):
        # 整张不透明（没有透明背景）-> pet_skin 忽略帧 -> 缺 idle_0 -> 校验失败
        self._reject(make_bundle(opaque=True), "皮肤未通过校验")
        # 帧不是图片
        self._reject(make_bundle(frame_override=b"not png"),
                     "皮肤未通过校验")

    def test_does_not_touch_existing_skin_on_failure(self):
        name, _ = frc.install_skin(make_bundle(make_manifest(display="原版")))
        before = sorted(os.listdir(os.path.join(self.root, name)))
        with self.assertRaises(frc.FittingRoomError):
            frc.install_skin(make_bundle(extra={"evil.txt": b"x"}))
        self.assertEqual(
            sorted(os.listdir(os.path.join(self.root, name))), before)
        with open(os.path.join(self.root, name, "pet.json"),
                  encoding="utf-8") as f:
            self.assertEqual(json.load(f)["display_name"], "原版")


class UninstallTests(_SkinDirCase):
    def test_refuses_non_fitting_room_skins(self):
        petdex_dir = os.path.join(self.root, "petdex-foo")
        os.makedirs(petdex_dir)
        with open(os.path.join(petdex_dir, "pet.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"schema": 1, "source": {"provider": "petdex"}}, f)
        with self.assertRaises(frc.FittingRoomError):
            frc.uninstall("petdex-foo")
        self.assertTrue(os.path.isdir(petdex_dir))
        self.assertEqual(frc.list_installed(), [])
        # 没有 pet.json 的目录也拒绝
        os.makedirs(os.path.join(self.root, "fitting-broken"))
        with self.assertRaises(frc.FittingRoomError):
            frc.uninstall("fitting-broken")
        for bad in ("../x", "a/b", "..", "", "CON"):
            with self.assertRaises(frc.FittingRoomError, msg=bad):
                frc.uninstall(bad)


class NameTests(_SkinDirCase):
    def test_skin_dir_name(self):
        self.assertEqual(frc.skin_dir_name(SKIN_ID),
                         f"fitting-{SKIN_ID}")
        self.assertIsNone(frc.skin_dir_name("pet-ABC"))
        self.assertIsNone(frc.skin_dir_name("../x"))
        self.assertIsNone(frc.skin_dir_name("other"))

    def test_collision_gets_hash_suffix(self):
        base = f"fitting-{SKIN_ID}"
        target = os.path.join(self.root, base)
        os.makedirs(target)
        with open(os.path.join(target, "pet.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"schema": 1, "source": {"provider": "local"}}, f)
        hashed = frc.skin_dir_name(SKIN_ID)
        self.assertNotEqual(hashed, base)
        self.assertTrue(hashed.startswith(base + "-"))
        self.assertEqual(len(hashed), len(base) + 5)
        # 同名同源则沿用原目录
        with open(os.path.join(target, "pet.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"schema": 1, "source": {
                "provider": "fitting-room", "slug": SKIN_ID}}, f)
        self.assertEqual(frc.skin_dir_name(SKIN_ID), base)


class RigSkinInstallTests(_SkinDirCase):
    def _entries(self):
        import test_rig_pet as tr
        return tr.rig_entries()

    def _bundle(self, entries=None):
        return make_zip(entries if entries is not None else self._entries())

    def test_install_rig_bundle_flat_and_loads(self):
        name, display = frc.install_skin(self._bundle(), root=self.root)
        self.assertEqual(display, "2.5D 测试皮肤")
        target = os.path.join(self.root, name)
        skin = pet_skin.load_skin(target)
        self.assertEqual(skin.expressions, ("smile",))
        self.assertIn("waving", skin.actions)
        self.assertTrue(skin.idle_keys[0].startswith("rig_idle_"))
        base = skin.idle_keys[0]
        self.assertIn(f"e_smile_{base}",
                      skin.expression_resolver(base, "smile"))
        self.assertNotIn("rig.json.txt", os.listdir(target))
        self.assertIn("template.json", os.listdir(target))

    def test_install_rig_rejects_missing_declared_part(self):
        entries = self._entries()
        del entries["body.png"]
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(self._bundle(entries), root=self.root)

    def test_install_rig_rejects_undeclared_extra_file(self):
        entries = self._entries()
        entries["evil.txt"] = b"x"
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(self._bundle(entries), root=self.root)

    def test_install_rig_rejects_render_ref_outside_files(self):
        entries = self._entries()
        entries["pet.json"]["render"]["files"] = [
            f for f in entries["pet.json"]["render"]["files"]
            if f != "template.json"]
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(self._bundle(entries), root=self.root)

    def test_install_rig_rejects_traversal_render_file(self):
        entries = self._entries()
        entries["pet.json"]["render"]["files"].append("../escape.png")
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(self._bundle(entries), root=self.root)

    def test_install_rig_rejects_broken_rig_json(self):
        entries = self._entries()
        entries["rig.json"] = {"textures": {}, "pivots": {}}
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(self._bundle(entries), root=self.root)

    def test_parse_skin_rig_summary(self):
        skin = frc._parse_skin({
            "id": SKIN_ID,
            "displayName": "2.5D 桌宠",
            "status": "succeeded",
            "render": {
                "kind": "rig",
                "actions": ["idle", "waving", "click", "run_left"],
                "expressions": ["smile", "surprised"],
            },
        })
        self.assertEqual(skin.render_kind, "rig")
        summary = skin.action_summary()
        self.assertIn("2.5D 骨骼", summary)
        self.assertIn("动作 挥手/点击/向左跑", summary)
        self.assertIn("表情 微笑/惊讶", summary)
        # 旧动作表皮肤摘要保持原样
        old = frc._parse_skin({
            "id": SKIN_ID, "displayName": "旧皮肤", "status": "succeeded",
            "idleCycle": ["idle_0"], "actions": {"waving": ["w1", "w2"]},
        })
        self.assertEqual(old.render_kind, "")
        self.assertEqual(old.action_summary(), "待机 1 帧 · 挥手 2 帧")


class AtlasSkinInstallTests(_SkinDirCase):
    def _manifest(self):
        manifest = make_manifest(display="图集测试皮肤")
        manifest["render"] = {
            "kind": "atlas",
            "version": 1,
            "manifest": "atlas.json",
            "atlas": "spritesheet.webp",
            "files": ["atlas.json", "spritesheet.webp"],
            "actions": ["idle", "waving", "running-right", "running-left"],
            "tracks": {},
        }
        return manifest

    def _atlas_extra(self):
        import test_atlas_pet as ta
        atlas = ta.atlas_json(id=SKIN_ID, displayName="图集测试皮肤")
        return {"atlas.json": atlas, "spritesheet.webp": ta.atlas_bytes()}

    def _bundle(self, manifest=None, *, drop=(), extra_override=None):
        manifest = manifest if manifest is not None else self._manifest()
        entries = {"pet.json": manifest}
        frame = frame_png()
        for fname in manifest["frames"].values():
            entries[fname] = frame
        if manifest.get("mini"):
            entries[manifest["mini"]] = mini_png()
        extra = extra_override if extra_override is not None \
            else self._atlas_extra()
        for name, data in extra.items():
            if name not in drop:
                entries[name] = data
        return make_zip(entries)

    def test_install_atlas_bundle_flat_and_loads_frames(self):
        name, display = frc.install_skin(self._bundle(), root=self.root)
        self.assertEqual(display, "图集测试皮肤")
        target = os.path.join(self.root, name)
        skin = pet_skin.load_skin(target)
        self.assertIn("idle_0", skin.frames)
        self.assertIn("atlas.json", os.listdir(target))
        self.assertIn("spritesheet.webp", os.listdir(target))
        self.assertEqual(skin.warning, "")

    def test_install_atlas_only_without_frames(self):
        import test_atlas_pet as ta
        manifest = ta.atlas_pet_json(
            id=SKIN_ID, display_name="图集测试皮肤",
            source={"provider": "fitting-room", "slug": SKIN_ID,
                    "kind": "pet-action-sheet"})
        bundle = make_zip({
            "pet.json": manifest,
            "atlas.json": ta.atlas_json(id=SKIN_ID),
            "spritesheet.webp": ta.atlas_bytes(),
            "mini.png": mini_png(),
        })
        name, display = frc.install_skin(bundle, root=self.root)
        self.assertEqual(display, "图集测试皮肤")
        skin = pet_skin.load_skin(os.path.join(self.root, name))
        self.assertEqual(skin.idle_keys,
                         tuple(f"idle_{i}" for i in range(8)))
        self.assertIn("waving", skin.actions)

    def test_install_atlas_rejects_corrupt_sheet(self):
        extra = self._atlas_extra()
        extra["spritesheet.webp"] = b"not a webp"
        with self.assertRaises(frc.FittingRoomFormatError) as ctx:
            frc.install_skin(self._bundle(extra_override=extra),
                             root=self.root)
        self.assertIn("皮肤未通过校验", str(ctx.exception))
        self.assertEqual(os.listdir(self.root), [])

    def test_install_atlas_rejects_missing_atlas_file(self):
        with self.assertRaises(frc.FittingRoomFormatError) as ctx:
            frc.install_skin(self._bundle(drop=("atlas.json",)),
                             root=self.root)
        self.assertIn("缺少文件", str(ctx.exception))

    def test_install_atlas_rejects_render_ref_outside_files(self):
        manifest = self._manifest()
        manifest["render"]["files"] = ["spritesheet.webp"]
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(self._bundle(manifest), root=self.root)

    def test_install_atlas_rejects_traversal_render_file(self):
        manifest = self._manifest()
        manifest["render"]["files"].append("../escape.png")
        with self.assertRaises(frc.FittingRoomFormatError):
            frc.install_skin(self._bundle(manifest), root=self.root)

    def test_parse_skin_atlas_summary(self):
        skin = frc._parse_skin({
            "id": SKIN_ID,
            "displayName": "图集桌宠",
            "status": "succeeded",
            "idleCycle": ["idle_0"],
            "actions": {"waving": ["w0"]},
            "render": {
                "kind": "atlas",
                "actions": ["idle", "waving", "running-right"],
            },
        })
        self.assertEqual(skin.render_kind, "atlas")
        summary = skin.action_summary()
        self.assertIn("动作图集（8×9）", summary)
        self.assertIn("动作 挥手", summary)


class WorkTimerConfigTests(unittest.TestCase):
    def test_load_config_cleans_fitting_room(self):
        import work_timer
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "worktimer_config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"fitting_room": {
                    "base_url": " https://x.test/ ", "token": 123}}, f)
            with mock.patch.object(work_timer, "CONFIG_PATH", path):
                cfg = work_timer.load_config()
            self.assertEqual(cfg["fitting_room"],
                             {"base_url": "https://x.test", "token": "",
                              "auto_update_check": False,
                              "auto_update_check_hours": 6})
            self.assertIsNot(cfg["fitting_room"],
                             work_timer.DEFAULT_CONFIG["fitting_room"])

    def test_default_config_has_fitting_room(self):
        import work_timer
        self.assertEqual(
            work_timer.DEFAULT_CONFIG["fitting_room"],
            frc.clean_fitting_config(None))


if __name__ == "__main__":
    unittest.main()