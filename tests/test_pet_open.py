# -*- coding: utf-8 -*-
"""pet_open 离线测试：打开桌宠的同步 / 占位异步 / 失败回退路径（无 Tk）。"""

import sys
import tempfile
import threading
import unittest
from unittest import mock

import pet.pet_open as pet_open
import pet.pet_skin as pet_skin
import pet.rig_pet as rig_pet
import test_rig_pet as tr
import test_skin_switch as ts

GIRL_DIR = ts.GIRL_DIR


def _girl_skin(zoom=1.0):
    return pet_skin.load_skin(GIRL_DIR, zoom=zoom)


class _App(ts._FakeApp):
    """在 test_skin_switch._FakeApp 基础上补上 pet_open 用到的字段。"""

    def __init__(self, pet=None, cfg=None):
        super().__init__(pet=pet, cfg=cfg)
        self._skin_warned = False
        self.warns = []
        self.errors = []

    def make_pet(self, skin):
        return ts._FakePet(self, skin)


class PetOpenerTests(unittest.TestCase):
    def _opener(self, app, loader=None, make_pet=None):
        return pet_open.PetOpener(
            app, make_pet=make_pet or app.make_pet,
            warn=app.warns.append, error=app.errors.append, loader=loader)

    # ---- 同步路径 ----
    def test_sync_open_plain_skin(self):
        app = _App()
        skin = _girl_skin()
        opener = self._opener(app)
        with mock.patch.object(pet_skin, "load_or_fallback",
                               return_value=skin) as lof:
            ok = opener.open()
        self.assertTrue(ok)
        lof.assert_called_once_with(GIRL_DIR, zoom=1.0)
        self.assertIs(app.pet_skin, skin)
        self.assertIs(app.pet.skin, skin)
        self.assertIsNone(app._icon_kind)
        self.assertIsNone(app._icon_photo)
        self.assertEqual(app.btn_updated, 1)
        self.assertEqual(app.refreshed, 1)
        self.assertEqual(app.upgraded, [GIRL_DIR])
        self.assertEqual(app.warns, [])
        self.assertEqual(app.errors, [])

    def test_preloaded_matching_skin_reused_without_loading(self):
        app = _App()
        skin = _girl_skin()
        opener = self._opener(app)
        with mock.patch.object(pet_skin, "load_or_fallback",
                               side_effect=AssertionError("不应重复加载")):
            ok = opener.open(preloaded=skin)
        self.assertTrue(ok)
        self.assertIs(app.pet_skin, skin)
        self.assertIs(app.pet.skin, skin)
        self.assertEqual(app.upgraded, [])

    def test_preloaded_wrong_zoom_is_ignored(self):
        app = _App(cfg={"pet_skin": "", "pet_scale": 150})
        old = _girl_skin(1.0)
        fresh = _girl_skin(1.5)
        opener = self._opener(app)
        with mock.patch.object(pet_skin, "load_or_fallback",
                               return_value=fresh) as lof:
            ok = opener.open(preloaded=old)
        self.assertTrue(ok)
        lof.assert_called_once_with(GIRL_DIR, zoom=1.5)
        self.assertIs(app.pet_skin, fresh)

    def test_rig_with_cache_ready_loads_synchronously(self):
        with tempfile.TemporaryDirectory() as root:
            tr.write_rig_skin(root)
            girl = _girl_skin()
            app = _App()
            opener = self._opener(app)
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root), \
                    mock.patch.object(rig_pet, "cache_ready",
                                      return_value=True) as ready, \
                    mock.patch.object(pet_skin, "load_or_fallback",
                                      return_value=girl) as lof:
                ok = opener.open()
            self.assertTrue(ok)
            ready.assert_called_once()
            self.assertEqual(ready.call_args[0][0], root)
            self.assertEqual(ready.call_args[0][2], 1.0)
            lof.assert_called_once_with(root, zoom=1.0)
            self.assertIs(app.pet.skin, girl)
            self.assertEqual(app.upgraded, [root])
            self.assertEqual(app.warns, [])

    # ---- 异步路径（未缓存的 rig 皮肤） ----
    def test_rig_cache_miss_opens_placeholder_then_swaps(self):
        with tempfile.TemporaryDirectory() as root:
            tr.write_rig_skin(root)
            girl = _girl_skin()
            app = _App()
            opener = self._opener(app, loader=lambda path, zoom: girl)
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root), \
                    mock.patch.object(rig_pet, "cache_ready",
                                      return_value=False):
                ok = opener.open()
                self.assertTrue(ok)
                placeholder = app.pet
                self.assertEqual(placeholder.skin.cache_key[0], "fish")
                self.assertFalse(placeholder.skin.degraded)
                self.assertIs(app.pet_skin, placeholder.skin)
                self.assertEqual(app.btn_updated, 1)
                self.assertEqual(app.refreshed, 1)

                def swapped():
                    app.root.run_pending()
                    return placeholder.skin is girl

                self.assertTrue(ts._wait_until(swapped))
            self.assertIs(app.pet, placeholder)   # 原地换皮，不重建桌宠
            self.assertIs(app.pet_skin, girl)
            self.assertIsNone(app._icon_kind)
            self.assertIsNone(app._icon_photo)
            self.assertEqual(app.btn_updated, 2)
            self.assertEqual(app.refreshed, 2)
            self.assertEqual(len(placeholder.ai_init_calls), 1)
            self.assertEqual(placeholder.mind_init_calls, 1)
            self.assertEqual(app.warns, [])

    def test_rig_load_failure_swaps_to_degraded_fish_and_warns(self):
        with tempfile.TemporaryDirectory() as root:
            tr.write_rig_skin(root)

            def boom(path, zoom):
                raise pet_skin.SkinError("坏素材")

            app = _App()
            opener = self._opener(app, loader=boom)
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root), \
                    mock.patch.object(rig_pet, "cache_ready",
                                      return_value=False):
                ok = opener.open()
                self.assertTrue(ok)
                pet = app.pet

                def degraded():
                    app.root.run_pending()
                    return pet.skin.degraded

                self.assertTrue(ts._wait_until(degraded))
            self.assertEqual(pet.skin.cache_key[0], "fish")
            self.assertIn(root, pet.skin.warning)
            self.assertIn("坏素材", pet.skin.warning)
            self.assertIs(app.pet_skin, pet.skin)
            app.root.run_pending()
            self.assertEqual(len(app.warns), 1)
            self.assertIn("已临时使用大肥鱼", app.warns[0])
            self.assertIn("坏素材", app.warns[0])
            self.assertTrue(app._skin_warned)

    def test_pet_closed_mid_flight_cancels_swap(self):
        with tempfile.TemporaryDirectory() as root:
            tr.write_rig_skin(root)
            girl = _girl_skin()
            gate = threading.Event()

            def slow(path, zoom):
                gate.wait(2.0)
                return girl

            app = _App()
            opener = self._opener(app, loader=slow)
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root), \
                    mock.patch.object(rig_pet, "cache_ready",
                                      return_value=False):
                opener.open()
            pet = app.pet
            pet._closed = True
            app.pet = None          # 用户关闭桌宠
            gate.set()
            app.root.run_pending()
            self.assertIsNot(pet.skin, girl)
            self.assertIsNone(app.pet)
            self.assertEqual(app.btn_updated, 1)
            self.assertEqual(pet.ai_init_calls, [])

    def test_selection_changed_mid_flight_discards_result(self):
        with tempfile.TemporaryDirectory() as root:
            tr.write_rig_skin(root)
            girl = _girl_skin()
            app = _App()
            opener = self._opener(app, loader=lambda path, zoom: girl)
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root), \
                    mock.patch.object(rig_pet, "cache_ready",
                                      return_value=False):
                opener.open()
            pet = app.pet
            app.cfg["pet_skin"] = "other"
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=None), \
                    mock.patch.object(pet_skin, "find_skin_dir",
                                      return_value=GIRL_DIR):
                self.assertTrue(ts._wait_until(
                    lambda: (app.root.run_pending(),
                             opener._pending is None)[1]))
            self.assertIs(app.pet, pet)
            self.assertEqual(pet.skin.cache_key[0], "fish")
            self.assertEqual(pet.ai_init_calls, [])
            self.assertEqual(app.warns, [])

    def test_zoom_changed_mid_flight_discards_result(self):
        with tempfile.TemporaryDirectory() as root:
            tr.write_rig_skin(root)
            girl = _girl_skin()
            app = _App()
            opener = self._opener(app, loader=lambda path, zoom: girl)
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root), \
                    mock.patch.object(rig_pet, "cache_ready",
                                      return_value=False):
                opener.open()
            pet = app.pet
            app.cfg["pet_scale"] = 150
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root):
                self.assertTrue(ts._wait_until(
                    lambda: (app.root.run_pending(),
                             opener._pending is None)[1]))
            self.assertEqual(pet.skin.cache_key[0], "fish")
            self.assertEqual(pet.ai_init_calls, [])

    def test_root_after_failure_keeps_placeholder(self):
        with tempfile.TemporaryDirectory() as root:
            tr.write_rig_skin(root)
            app = _App()
            app.root.fail_after = True
            opener = self._opener(app, loader=lambda p, z: _girl_skin())
            with mock.patch.object(pet_skin, "resolve_skin_dir",
                                   return_value=root), \
                    mock.patch.object(rig_pet, "cache_ready",
                                      return_value=False):
                ok = opener.open()
            self.assertTrue(ok)
            self.assertIsNotNone(app.pet)
            self.assertEqual(app.pet.skin.cache_key[0], "fish")
            self.assertIsNone(opener._pending)

    # ---- 降级与失败 ----
    def test_missing_assets_dir_falls_back_to_degraded_fish(self):
        app = _App()
        opener = self._opener(app)
        with mock.patch.object(pet_skin, "resolve_skin_dir",
                               return_value=None), \
                mock.patch.object(pet_skin, "find_skin_dir",
                                  return_value=None):
            ok = opener.open()
        self.assertTrue(ok)
        self.assertTrue(app.pet.skin.degraded)
        self.assertEqual(app.pet.skin.cache_key[0], "fish")
        app.root.run_pending()
        self.assertEqual(len(app.warns), 1)
        self.assertIn("已临时使用大肥鱼", app.warns[0])
        self.assertTrue(app._skin_warned)
        # 再次打开不重复提示
        app.pet = None
        with mock.patch.object(pet_skin, "resolve_skin_dir",
                               return_value=None), \
                mock.patch.object(pet_skin, "find_skin_dir",
                                  return_value=None):
            opener.open()
        app.root.run_pending()
        self.assertEqual(len(app.warns), 1)

    def test_make_pet_failure_reports_error(self):
        app = _App()

        def bad_make(skin):
            raise RuntimeError("no display")

        opener = self._opener(app, make_pet=bad_make)
        ok = opener.open()
        self.assertFalse(ok)
        self.assertIsNone(app.pet)
        self.assertEqual(len(app.errors), 1)
        self.assertIn("Pillow", app.errors[0])
        self.assertIn("no display", app.errors[0])
        self.assertEqual(app.btn_updated, 1)

    def test_missing_pet_skin_module_reports_error(self):
        app = _App()
        opener = self._opener(app)
        with mock.patch.dict(sys.modules, {"pet.pet_skin": None}):
            ok = opener.open()
        self.assertFalse(ok)
        self.assertIsNone(app.pet)
        self.assertEqual(len(app.errors), 1)
        self.assertIn("Pillow", app.errors[0])


if __name__ == "__main__":
    unittest.main()
