# -*- coding: utf-8 -*-
"""skin_switch 测试：后台加载 latest-wins、原地换皮、同步/异步切换会话（无 Tk）。"""

import os
import queue
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import pet.pet_skin as pet_skin
import pet.pet_zoom as pet_zoom
import pet.photo_cache as photo_cache
import pet.skin_switch as skin_switch
import test_atlas_pet as ta

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GIRL_DIR = os.path.join(REPO, "assets", "girl")


class _FakeCV:
    def __init__(self):
        self.images = []
        self.deleted = []
        self.coords_calls = 0

    def itemconfig(self, item, image=None):
        self.images.append(image)

    def delete(self, *tags):
        self.deleted.append(tags)

    def coords(self, *args):
        self.coords_calls += 1

    def configure(self, **kwargs):
        pass


class _FakeDialog:
    def __init__(self):
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


class _FakePet:
    """鸭子类型桌宠：绑定真实 BigFishPet 的换帧/换皮方法。"""

    def __init__(self, app, skin):
        from work_timer import BigFishPet
        self.app = app
        self._closed = False
        self.skin = skin
        self.W, self.H = skin.size
        self.zoom = float(getattr(skin, "zoom", 1.0) or 1.0)
        self._motion_cfg = skin.manifest.get("motion", {})
        self._idle_keys = tuple(getattr(skin, "idle_keys", ()) or ())
        self._idle_step = 260
        self._bob_y = 5
        self._jump_y = 3
        self._photos = {}
        self._photo_cache = photo_cache.PhotoCache()
        self._current_photo = None
        self._frame_key = None
        self._frame_base = None
        self._expression = "neutral"
        self._expression_token = 0
        self._anim = "action"
        self._anim_token = 0
        self._active_action = "waving"
        self._ai_gen_token = 0
        self._mind_gen_token = 0
        self._ai_generating = True
        self._heartbeat_pending = True
        self._pool_generating = True
        self._chat_dialog = _FakeDialog()
        self._zoom_token = 1
        self._zoom_busy = True
        self._zoom_dirty = True
        self._zoom_wheel_residual = 7
        self._zoom_pending = [1, 2]
        self._zoom_results = queue.Queue()
        self._zoom_results.put(("stale",))
        self._zoom_gesture = pet_zoom.WheelGesture()
        self._zoom_preview_after = 11
        self._zoom_final_after = 12
        self._zoom_poll_after = 13
        self._zoom_base_skin = skin
        self._zoom_pct = 100
        self._zoom_target_pct = 100
        self._zoom_final_pct = 100
        self._zoom_preview_pct = 100
        self._zoom_rect = None
        self._tick_count = 3
        self._img_item = 1
        self.cv = _FakeCV()
        self.geometry_calls = []
        self.cancelled = []
        self.mind_saved = []
        self.ai_init_calls = []
        self.mind_init_calls = 0
        self._apply_display_skin = (
            lambda skin, final=False: BigFishPet._apply_display_skin(
                self, skin, final=final))
        self._set_frame = lambda key: BigFishPet._set_frame(self, key)
        self._apply_pos = lambda: None
        self._update_zoom_rect = lambda x=None, y=None: setattr(
            self, "_zoom_rect", (x, y))
        self._clear_bubble = lambda: None
        self._photo = lambda key, protected=(): f"photo:{key}"
        self._save_mind_if_due = lambda now, force=False: \
            self.mind_saved.append(force)
        self.winfo_x = lambda: 100
        self.winfo_y = lambda: 100
        self.winfo_screenwidth = lambda: 1920
        self.winfo_screenheight = lambda: 1080
        self.geometry = lambda spec: self.geometry_calls.append(spec)
        self.after_cancel = lambda aid: self.cancelled.append(aid)

    def _init_ai_state(self):
        self.ai_init_calls.append(self.app.cfg.get("pet_skin"))

    def _init_mind_state(self):
        self.mind_init_calls += 1


class _FakeRoot:
    def __init__(self):
        self.afters = {}
        self._next = 0
        self.fail_after = False

    def after(self, ms, fn):
        if self.fail_after:
            raise RuntimeError("root destroyed")
        self._next += 1
        self.afters[self._next] = (ms, fn)
        return self._next

    def after_cancel(self, aid):
        self.afters.pop(aid, None)

    def run_pending(self):
        while self.afters:
            aid = min(self.afters)
            _ms, fn = self.afters.pop(aid)
            fn()


class _FakeApp:
    def __init__(self, pet=None, cfg=None):
        self.root = _FakeRoot()
        self.cfg = dict(cfg if cfg is not None
                        else {"pet_skin": "", "pet_scale": 100})
        self.pet = pet
        self.pet_skin = None
        self._icon_kind = "girl"
        self._icon_photo = object()
        self.refreshed = 0
        self.btn_updated = 0
        self.upgraded = []
        self.toggled = 0
        self.preloaded = None

    def _upgrade_skin_if_needed(self, path):
        self.upgraded.append(path)

    def toggle_pet(self, preloaded=None):
        self.toggled += 1
        self.preloaded = preloaded

    def _update_pet_btn(self):
        self.btn_updated += 1

    def _refresh(self):
        self.refreshed += 1


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class SkinSwitcherTests(unittest.TestCase):
    def test_request_and_poll_returns_result(self):
        sw = skin_switch.SkinSwitcher(loader=lambda path, zoom: (path, zoom))
        token = sw.request("p", 1.5)
        got = None

        def ready():
            nonlocal got
            got = sw.poll()
            return got is not None

        self.assertTrue(_wait_until(ready))
        self.assertEqual(got, (token, "p", ("p", 1.5), None))

    def test_latest_wins_discards_stale_result(self):
        gate = threading.Event()
        started = []

        def loader(path, zoom):
            started.append(path)
            gate.wait(2.0)
            return path

        sw = skin_switch.SkinSwitcher(loader=loader)
        t1 = sw.request("old", 1.0)
        self.assertTrue(_wait_until(lambda: "old" in started))
        t2 = sw.request("new", 1.0)
        self.assertTrue(_wait_until(lambda: "new" in started))
        gate.set()
        got = None

        def ready():
            nonlocal got
            got = sw.poll()
            return got is not None

        self.assertTrue(_wait_until(ready))
        self.assertNotEqual(t1, t2)
        self.assertEqual(got[0], t2)
        self.assertEqual(got[2], "new")
        self.assertIsNone(sw.poll())   # 过期结果已被丢弃

    def test_stale_request_skips_loading(self):
        calls = []
        sw = skin_switch.SkinSwitcher(
            loader=lambda path, zoom: calls.append(path) or path)
        t1 = sw.request("first", 1.0)
        self.assertTrue(_wait_until(lambda: sw.poll() is not None))
        sw._work(t1 - 1, "stale", 1.0)   # 模拟启动前已过期的请求
        self.assertEqual(calls, ["first"])

    def test_loader_exception_is_returned(self):
        def loader(path, zoom):
            raise ValueError("坏素材")

        sw = skin_switch.SkinSwitcher(loader=loader)
        token = sw.request("p", 1.0)
        got = None

        def ready():
            nonlocal got
            got = sw.poll()
            return got is not None

        self.assertTrue(_wait_until(ready))
        self.assertEqual(got[0], token)
        self.assertIsNone(got[2])
        self.assertIsInstance(got[3], ValueError)

    def test_cancel_is_idempotent_and_discards(self):
        sw = skin_switch.SkinSwitcher(loader=lambda path, zoom: "skin")
        sw.request("p", 1.0)
        sw.cancel()
        sw.cancel()
        time.sleep(0.05)
        self.assertIsNone(sw.poll())


class HelperFunctionTests(unittest.TestCase):
    def test_classify_switch_result(self):
        good = types.SimpleNamespace(degraded=False)
        bad = types.SimpleNamespace(degraded=True)
        self.assertEqual(
            skin_switch.classify_switch_result(None, ValueError("x")),
            "failed")
        self.assertEqual(
            skin_switch.classify_switch_result(None, None), "failed")
        self.assertEqual(
            skin_switch.classify_switch_result(good, None), "ok")
        self.assertEqual(
            skin_switch.classify_switch_result(bad, None), "failed")
        self.assertEqual(
            skin_switch.classify_switch_result(bad, None, old_degraded=True),
            "ok")

    def test_initial_frame_key_fallbacks(self):
        skin = types.SimpleNamespace(
            idle_keys=("idle_0", "idle_1"),
            frames={"idle_0": 1, "idle_1": 2})
        self.assertEqual(skin_switch.initial_frame_key(skin), "idle_0")
        skin = types.SimpleNamespace(
            idle_keys=("missing",), frames={"idle_t1_b0": 1})
        self.assertEqual(skin_switch.initial_frame_key(skin), "idle_t1_b0")
        skin = types.SimpleNamespace(idle_keys=(), frames={"idle_t0_b0": 1})
        self.assertEqual(skin_switch.initial_frame_key(skin), "idle_t0_b0")
        skin = types.SimpleNamespace(idle_keys=(), frames={})
        self.assertEqual(skin_switch.initial_frame_key(skin), "idle_t0_b0")


class SwapPetSkinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.old_skin = pet_skin.load_skin(GIRL_DIR)
        ta.write_atlas_skin(cls._tmp.name)
        cls.new_skin = pet_skin.load_skin(cls._tmp.name, zoom=2.0)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        patcher = mock.patch.object(pet_zoom, "monitor_workarea",
                                    return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_swap_resets_runtime_state_and_applies_skin(self):
        app = _FakeApp()
        pet = _FakePet(app, self.old_skin)
        old_base = pet._zoom_base_skin
        self.assertTrue(skin_switch.swap_pet_skin(pet, self.new_skin))
        # 皮肤 / 几何 / 首帧
        self.assertIs(pet.skin, self.new_skin)
        self.assertEqual(pet.zoom, 2.0)
        self.assertEqual((pet.W, pet.H), self.new_skin.size)
        first = skin_switch.initial_frame_key(self.new_skin)
        self.assertEqual(pet._frame_base, first)
        self.assertEqual(pet._frame_key, first)
        self.assertEqual(pet._tick_count, 0)
        self.assertEqual(pet.geometry_calls[-1][:8], "480x640+")
        # 动画 / 表情 / 气泡位移
        self.assertEqual(pet._anim, "idle")
        self.assertIsNone(pet._active_action)
        self.assertEqual(pet._expression, "neutral")
        self.assertEqual((pet._bob_y, pet._jump_y), (0, 0))
        self.assertEqual(pet._anim_token, 1)
        self.assertEqual(pet._expression_token, 1)
        # AI / 心智生成作废 + 聊天窗关闭
        self.assertEqual(pet._ai_gen_token, 1)
        self.assertEqual(pet._mind_gen_token, 1)
        self.assertFalse(pet._ai_generating)
        self.assertFalse(pet._heartbeat_pending)
        self.assertFalse(pet._pool_generating)
        self.assertIsNone(pet._chat_dialog)
        # 缩放状态复位
        self.assertEqual(pet._zoom_token, 2)
        self.assertFalse(pet._zoom_busy)
        self.assertFalse(pet._zoom_dirty)
        self.assertEqual(pet._zoom_wheel_residual, 0)
        self.assertEqual(pet._zoom_pending, [])
        self.assertEqual(pet.cancelled, [11, 12, 13])
        self.assertIs(pet._zoom_base_skin, self.new_skin)
        self.assertIsNot(pet._zoom_base_skin, old_base)
        self.assertEqual((pet._zoom_pct, pet._zoom_target_pct,
                          pet._zoom_final_pct, pet._zoom_preview_pct),
                         (200, 200, 200, 200))
        with self.assertRaises(queue.Empty):
            pet._zoom_results.get_nowait()
        self.assertEqual(pet.mind_saved, [True])

    def test_swap_closed_pet_returns_false_without_changes(self):
        app = _FakeApp()
        pet = _FakePet(app, self.old_skin)
        pet._closed = True
        self.assertFalse(skin_switch.swap_pet_skin(pet, self.new_skin))
        self.assertIs(pet.skin, self.old_skin)
        self.assertEqual(pet.mind_saved, [])
        self.assertEqual(pet._bob_y, 5)

    def test_swap_trims_global_skin_cache_to_new_skin(self):
        app = _FakeApp()
        pet = _FakePet(app, self.old_skin)
        with mock.patch.object(pet_skin, "trim_skin_cache") as trim:
            self.assertTrue(skin_switch.swap_pet_skin(pet, self.new_skin))
        trim.assert_called_once_with(self.new_skin.cache_key, max_percent=200)

    def test_swap_returns_false_when_display_skin_not_applied(self):
        app = _FakeApp()
        pet = _FakePet(app, self.old_skin)
        pet._apply_display_skin = lambda skin, final=False: None
        self.assertFalse(skin_switch.swap_pet_skin(pet, self.new_skin))


class SkinSwitchSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._skins_tmp = tempfile.TemporaryDirectory()
        cls._skin_dir = ta.write_atlas_skin(
            os.path.join(cls._skins_tmp.name, "petdex-good"))
        cls.old_skin = pet_skin.load_skin(GIRL_DIR)
        cls.new_skin = pet_skin.load_skin(cls._skin_dir)

    @classmethod
    def tearDownClass(cls):
        cls._skins_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.skin_dir = self._skin_dir
        patcher = mock.patch.dict(os.environ, {
            "WORKTIMER_SKINS_DIR": self._skins_tmp.name,
            "WORKTIMER_SKIN_DIR": "",
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(pet_zoom, "monitor_workarea",
                                    return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _session(self, app, *, saved=True, loader=None, warn=None):
        self.saves = []
        self.warns = []

        def save(cfg):
            self.saves.append(dict(cfg))
            return saved

        session = skin_switch.SkinSwitchSession(
            app, save_config=save, warn=warn or self.warns.append,
            loader=loader)
        return session

    # ---- 同步路径（桌宠未打开） ----
    def test_sync_path_when_pet_closed(self):
        app = _FakeApp(pet=None)
        done = []
        session = self._session(app)
        ok = session.apply("", on_done=lambda ok, err: done.append((ok, err)))
        self.assertTrue(ok)
        self.assertEqual(done, [(True, "")])
        self.assertEqual(app.toggled, 1)
        self.assertIsNotNone(app.pet_skin)
        self.assertIs(app.preloaded, app.pet_skin)  # 同步路径复用刚加载的皮肤
        self.assertEqual(app.cfg["pet_skin"], "")
        self.assertEqual(len(self.saves), 1)
        self.assertEqual(self.warns, [])
        self.assertEqual(app.upgraded, [GIRL_DIR])

    def test_missing_skin_warns_and_reports_failure(self):
        app = _FakeApp(pet=None)
        done = []
        session = self._session(app)
        ok = session.apply("missing-skin",
                           on_done=lambda ok, err: done.append((ok, err)))
        self.assertFalse(ok)
        self.assertIn("未找到桌宠素材", self.warns[0])
        self.assertEqual(done[0][0], False)
        self.assertEqual(done[0][1], self.warns[0])
        self.assertEqual(app.toggled, 0)
        self.assertEqual(self.saves, [])

    def test_sync_load_failure_keeps_config(self):
        bad_dir = os.path.join(self.root, "petdex-bad")
        os.makedirs(bad_dir)
        with open(os.path.join(bad_dir, "pet.json"), "w",
                  encoding="utf-8") as f:
            f.write("{broken")
        app = _FakeApp(pet=None)
        done = []
        session = self._session(app)
        with mock.patch.dict(os.environ,
                             {"WORKTIMER_SKINS_DIR": self.root}):
            ok = session.apply("petdex-bad",
                               on_done=lambda ok, err: done.append((ok, err)))
        self.assertFalse(ok)
        self.assertIn("桌宠素材无法使用", self.warns[0])
        self.assertEqual(done[0][0], False)
        self.assertEqual(app.cfg["pet_skin"], "")
        self.assertEqual(self.saves, [])
        self.assertEqual(app.toggled, 0)

    # ---- 异步路径（桌宠已打开） ----
    def test_async_swap_writes_config_and_refreshes(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet
        done = []
        session = self._session(
            app, loader=lambda path, zoom: self.new_skin)
        ok = session.apply(
            "petdex-good", on_done=lambda ok, err: done.append((ok, err)))
        self.assertTrue(ok)
        self.assertEqual(app.cfg["pet_skin"], "")   # 完成前不改配置
        self.assertEqual(done, [])

        def ready():
            app.root.run_pending()
            return bool(done)

        self.assertTrue(_wait_until(ready))
        self.assertEqual(done, [(True, "")])
        self.assertIs(pet.skin, self.new_skin)
        self.assertEqual(app.cfg["pet_skin"], "petdex-good")
        self.assertEqual(len(self.saves), 1)
        self.assertIs(app.pet_skin, self.new_skin)
        self.assertIsNone(app._icon_kind)
        self.assertIsNone(app._icon_photo)
        # _init_ai_state 在 cfg 写入之后调用
        self.assertEqual(pet.ai_init_calls, ["petdex-good"])
        self.assertEqual(pet.mind_init_calls, 1)
        self.assertEqual(app.btn_updated, 1)
        self.assertEqual(app.refreshed, 1)
        self.assertEqual(self.warns, [])
        self.assertEqual(app.toggled, 0)

    def test_async_failure_keeps_old_skin_and_config(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet

        def loader(path, zoom):
            raise RuntimeError("坏素材")

        done = []
        session = self._session(app, loader=loader)
        session.apply("petdex-good",
                      on_done=lambda ok, err: done.append((ok, err)))

        def ready():
            app.root.run_pending()
            return bool(done)

        self.assertTrue(_wait_until(ready))
        self.assertEqual(done, [(False, "坏素材")])
        self.assertIn("桌宠素材无法使用", self.warns[0])
        self.assertIs(pet.skin, self.old_skin)
        self.assertEqual(app.cfg["pet_skin"], "")
        self.assertEqual(self.saves, [])
        self.assertEqual(app.refreshed, 0)

    def test_async_degraded_skin_rejected(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet
        degraded = types.SimpleNamespace(degraded=True)
        done = []
        session = self._session(app, loader=lambda path, zoom: degraded)
        session.apply("petdex-good",
                      on_done=lambda ok, err: done.append((ok, err)))

        def ready():
            app.root.run_pending()
            return bool(done)

        self.assertTrue(_wait_until(ready))
        self.assertEqual(done[0][0], False)
        self.assertIs(pet.skin, self.old_skin)

    def test_async_degraded_allowed_when_old_was_degraded(self):
        fish = pet_skin.load_or_fallback(
            os.path.join(self.root, "no-such-skin"))
        self.assertTrue(fish.degraded)
        app = _FakeApp(pet=None)
        pet = _FakePet(app, fish)
        app.pet = pet
        done = []
        session = self._session(app, loader=lambda path, zoom: fish)
        session.apply("petdex-good",
                      on_done=lambda ok, err: done.append((ok, err)))

        def ready():
            app.root.run_pending()
            return bool(done)

        self.assertTrue(_wait_until(ready))
        self.assertEqual(done, [(True, "")])

    def test_pet_closed_mid_flight_only_writes_config(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet
        gate = threading.Event()

        def loader(path, zoom):
            gate.wait(2.0)
            return self.new_skin

        done = []
        session = self._session(app, loader=loader)
        session.apply("petdex-good",
                      on_done=lambda ok, err: done.append((ok, err)))
        pet._closed = True
        app.pet = None
        gate.set()

        def ready():
            app.root.run_pending()
            return bool(done)

        self.assertTrue(_wait_until(ready))
        self.assertEqual(done, [(True, "")])
        self.assertIs(pet.skin, self.old_skin)   # 不换皮
        self.assertEqual(app.cfg["pet_skin"], "petdex-good")
        self.assertIs(app.pet_skin, self.new_skin)
        self.assertEqual(pet.ai_init_calls, [])
        self.assertEqual(app.refreshed, 1)

    def test_save_config_failure_still_counts_as_success(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet
        done = []
        session = self._session(app, saved=False,
                                loader=lambda path, zoom: self.new_skin)
        session.apply("petdex-good",
                      on_done=lambda ok, err: done.append((ok, err)))

        def ready():
            app.root.run_pending()
            return bool(done)

        self.assertTrue(_wait_until(ready))
        self.assertEqual(done, [(True, "")])
        self.assertTrue(any("配置写入失败" in w for w in self.warns))

    def test_new_request_cancels_previous(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet
        gate = threading.Event()
        calls = []

        def loader(path, zoom):
            calls.append(path)
            if len(calls) == 1:
                gate.wait(2.0)
            return self.new_skin

        first, second = [], []
        session = self._session(app, loader=loader)
        session.apply("petdex-good",
                      on_done=lambda ok, err: first.append((ok, err)))
        session.apply("petdex-good",
                      on_done=lambda ok, err: second.append((ok, err)))
        self.assertEqual(first, [(False, skin_switch.CANCEL_TEXT)])
        gate.set()

        def ready():
            app.root.run_pending()
            return bool(second)

        self.assertTrue(_wait_until(ready))
        self.assertEqual(second, [(True, "")])
        self.assertIs(pet.skin, self.new_skin)

    def test_cancel_calls_pending_callback(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet
        gate = threading.Event()
        done = []
        session = self._session(
            app, loader=lambda path, zoom: gate.wait(2.0) or self.new_skin)
        session.apply("petdex-good",
                      on_done=lambda ok, err: done.append((ok, err)))
        session.cancel()
        session.cancel()
        gate.set()
        self.assertEqual(done, [(False, skin_switch.CANCEL_TEXT)])
        self.assertIs(pet.skin, self.old_skin)

    def test_root_after_failure_reports_error(self):
        app = _FakeApp(pet=None)
        pet = _FakePet(app, self.old_skin)
        app.pet = pet
        app.root.fail_after = True
        done = []
        session = self._session(
            app, loader=lambda path, zoom: self.new_skin)
        ok = session.apply(
            "petdex-good", on_done=lambda ok, err: done.append((ok, err)))
        self.assertFalse(ok)
        self.assertEqual(done, [(False, "界面已关闭")])
        self.assertIs(pet.skin, self.old_skin)


if __name__ == "__main__":
    unittest.main()
