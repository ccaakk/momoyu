# -*- coding: utf-8 -*-
"""zoom_master 离线测试：原生档位计算 + 母版优先的预览来源控制器。"""

import threading
import time
import unittest
from unittest import mock

import pet.pet_skin as pet_skin
import pet.zoom_master as zoom_master

M480 = {"canvas": {"w": 480, "h": 640}, "window": {"w": 240, "h": 320},
        "scale": 1.0}
M960 = {"canvas": {"w": 960, "h": 1280}, "window": {"w": 240, "h": 320},
        "scale": 1.0}


class _Skin:
    def __init__(self, zoom=1.0, manifest=None, cache_key=("fp", 1)):
        self.zoom = zoom
        self.base_manifest = manifest or M480
        self.manifest = self.base_manifest
        self.cache_key = cache_key


class NativePercentTests(unittest.TestCase):
    def test_canvas_480_is_200(self):
        self.assertEqual(zoom_master.native_percent(M480), 200)

    def test_canvas_960_is_400(self):
        self.assertEqual(zoom_master.native_percent(M960), 400)

    def test_scale_field_shrinks_native(self):
        manifest = {"canvas": {"w": 480, "h": 640},
                    "window": {"w": 240, "h": 320}, "scale": 2.0}
        self.assertEqual(zoom_master.native_percent(manifest), 100)

    def test_non_proportional_uses_min_ratio(self):
        manifest = {"canvas": {"w": 960, "h": 640},
                    "window": {"w": 240, "h": 320}, "scale": 1.0}
        self.assertEqual(zoom_master.native_percent(manifest), 200)

    def test_invalid_manifest_falls_back_to_400(self):
        for bad in (None, {}, "x", {"canvas": {"w": 0, "h": 640},
                                    "window": {"w": 240, "h": 320}}):
            self.assertEqual(zoom_master.native_percent(bad), 400)

    def test_ratio_snaps_down_to_10_percent(self):
        manifest = {"canvas": {"w": 552, "h": 640},
                    "window": {"w": 240, "h": 320}, "scale": 1.0}
        self.assertEqual(zoom_master.native_percent(manifest), 200)


class MasterControllerTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        patcher = mock.patch.object(
            pet_skin, "scale_skin_for_preview",
            side_effect=self._fake_scale)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fake_scale(self, source, zoom):
        self.calls.append((source, zoom))
        return ("preview", source, zoom)

    def _wait_ready(self, ctl, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if ctl.poll():
                return True
            time.sleep(0.005)
        return False

    def test_shrink_uses_formal_skin_without_loading_master(self):
        formal = _Skin(zoom=1.0)
        loader_calls = []
        ctl = zoom_master.MasterController(
            loader=lambda p, z: loader_calls.append((p, z)),
            path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        preview = ctl.preview_for(50)
        self.assertEqual(self.calls, [(formal, 0.5)])
        self.assertEqual(preview, ("preview", formal, 0.5))
        self.assertEqual(loader_calls, [])
        self.assertFalse(ctl.poll())

    def test_zoom_in_uses_formal_until_master_ready_then_master(self):
        formal = _Skin(zoom=1.0)
        master = _Skin(zoom=2.0, cache_key=("fp", 1))
        gate = threading.Event()
        loader_calls = []

        def loader(path, zoom):
            loader_calls.append((path, zoom))
            gate.wait(2)
            return master

        ctl = zoom_master.MasterController(loader=loader,
                                           path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        first = ctl.preview_for(300)
        self.assertEqual(first, ("preview", formal, 3.0))
        self.assertEqual(loader_calls, [("skin_dir", 2.0)])
        gate.set()
        self.assertTrue(self._wait_ready(ctl))
        again = ctl.preview_for(300)
        self.assertEqual(again, ("preview", master, 3.0))

    def test_reset_discards_in_flight_master_and_clears_cache(self):
        formal = _Skin(zoom=1.0)
        old_master = _Skin(zoom=2.0)
        gate = threading.Event()

        def loader(path, zoom):
            gate.wait(2)
            return old_master

        ctl = zoom_master.MasterController(loader=loader,
                                           path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        ctl.preview_for(300)
        new_formal = _Skin(zoom=1.0, cache_key=("fp", 2))
        ctl.reset(new_formal)
        self.assertEqual(len(ctl.cache), 0)
        gate.set()
        time.sleep(0.05)
        self.assertFalse(ctl.poll())
        preview = ctl.preview_for(300)
        self.assertEqual(preview[1], new_formal)

    def test_failed_master_load_falls_back_and_does_not_retry(self):
        formal = _Skin(zoom=1.0)
        loader_calls = []

        def loader(path, zoom):
            loader_calls.append((path, zoom))
            raise RuntimeError("boom")

        ctl = zoom_master.MasterController(loader=loader,
                                           path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        self.assertEqual(ctl.preview_for(300)[1], formal)
        self.assertFalse(self._wait_ready(ctl))
        self.assertEqual(ctl.preview_for(300)[1], formal)
        self.assertEqual(len(loader_calls), 1)

    def test_degraded_master_is_treated_as_failure(self):
        formal = _Skin(zoom=1.0)
        fish = _Skin(zoom=2.0)
        fish.degraded = True

        ctl = zoom_master.MasterController(loader=lambda p, z: fish,
                                           path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        ctl.preview_for(300)
        self.assertFalse(self._wait_ready(ctl))
        self.assertEqual(ctl.preview_for(300)[1], formal)

    def test_formal_at_native_reuses_itself_as_master(self):
        formal = _Skin(zoom=2.0)
        loader_calls = []
        ctl = zoom_master.MasterController(
            loader=lambda p, z: loader_calls.append((p, z)),
            path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        ctl.on_formal(formal)
        preview = ctl.preview_for(400)
        self.assertEqual(preview[1], formal)
        self.assertEqual(loader_calls, [])

    def test_no_path_skips_master_load(self):
        formal = _Skin(zoom=1.0)
        loader_calls = []
        ctl = zoom_master.MasterController(
            loader=lambda p, z: loader_calls.append((p, z)),
            path_getter=lambda: None)
        ctl.reset(formal)
        self.assertEqual(ctl.preview_for(300)[1], formal)
        self.assertEqual(loader_calls, [])

    def test_on_formal_zoom_down_releases_master_and_clears_preview_cache(self):
        formal = _Skin(zoom=1.0, cache_key=("fp", 1))
        master = _Skin(zoom=2.0, cache_key=("fp", 1))
        ctl = zoom_master.MasterController(
            loader=lambda p, z: master, path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        ctl.preview_for(300)
        self.assertTrue(self._wait_ready_after_load(ctl))
        self.assertEqual(ctl.preview_for(300)[1], master)
        self.assertGreater(len(ctl.cache), 0)
        low = _Skin(zoom=0.5, cache_key=("fp", 1))
        ctl.on_formal(low)
        self.assertEqual(len(ctl.cache), 0)
        # 旧母版（2.0）已丢弃：放大时先退回新正式皮而不是旧母版
        self.assertIs(ctl.preview_for(300)[1], low)

    def test_on_formal_below_native_drops_existing_master(self):
        formal = _Skin(zoom=1.0, cache_key=("fp", 1))
        master = _Skin(zoom=2.0, cache_key=("fp", 1))
        ctl = zoom_master.MasterController(
            loader=lambda p, z: master, path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        ctl.preview_for(300)
        self.assertTrue(self._wait_ready(ctl))
        self.assertIs(ctl.preview_for(300)[1], master)
        ctl.on_formal(formal)
        self.assertIs(ctl.preview_for(300)[1], formal)

    def test_reset_none_releases_everything(self):
        formal = _Skin(zoom=1.0, cache_key=("fp", 1))
        master = _Skin(zoom=2.0, cache_key=("fp", 1))
        ctl = zoom_master.MasterController(
            loader=lambda p, z: master, path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        ctl.preview_for(300)
        self.assertTrue(self._wait_ready(ctl))
        self.assertIs(ctl.preview_for(300)[1], master)
        ctl.reset(None)
        self.assertIsNone(ctl.preview_for(300))
        self.assertEqual(len(ctl.cache), 0)

    def test_stale_worker_dropped_then_single_flight_retry(self):
        formal = _Skin(zoom=1.0, cache_key=("fp", 1))
        stale = _Skin(zoom=2.0, cache_key=("fp", 1))
        fresh = _Skin(zoom=2.0, cache_key=("fp", 2))
        started = threading.Event()
        release = threading.Event()
        calls = []

        def loader(path, zoom):
            calls.append((path, zoom))
            if len(calls) == 1:
                started.set()
                release.wait(2)
                return stale
            return fresh

        ctl = zoom_master.MasterController(
            loader=loader, path_getter=lambda: "skin_dir")
        ctl.reset(formal)
        ctl.preview_for(300)
        self.assertTrue(started.wait(1))
        new_formal = _Skin(zoom=1.0, cache_key=("fp", 2))
        ctl.on_formal(new_formal)
        ctl.preview_for(300)
        self.assertEqual(len(calls), 1)        # 旧任务未结束时不再并发加载
        release.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if ctl.poll():
                break
            time.sleep(0.005)
        self.assertEqual(len(calls), 2)        # 过期结果丢弃后按需重试
        self.assertIs(ctl.preview_for(300)[1], fresh)

    def _wait_ready_after_load(self, ctl, timeout=2.0):
        """首次 preview_for 已触发加载，等待其结果就绪。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if ctl.poll():
                return True
            time.sleep(0.005)
        return False


if __name__ == "__main__":
    unittest.main()