# -*- coding: utf-8 -*-
"""fitting_room_stream 测试：皮肤包流式下载的进度回调、取消、大小上限与响应头解析。

不访问真实试衣间服务器：HTTP 用本机 127.0.0.1 临时服务（复用 client 测试的 _Server），
皮肤包用合成帧；_read_stream / _content_length 用假响应对象直接测。
"""

import os
import unittest
from unittest import mock

import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_stream as frs
import test_fitting_room_client as trc

SKIN_ID = trc.SKIN_ID


class StreamApiTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {frc.ENV_BASE_URL: "",
                                               frc.ENV_TOKEN: ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _route(self, bundle):
        return {f"/api/pet/skins/{SKIN_ID}/bundle":
                lambda _h: (200, "application/zip", bundle)}

    def test_download_reports_progress_and_returns_bundle(self):
        bundle = trc.make_bundle()
        with trc._Server(self._route(bundle)) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            seen = []
            got = frc.download_bundle(
                cfg, SKIN_ID, progress=lambda r, t: seen.append((r, t)))
            self.assertEqual(got, bundle)
        self.assertTrue(seen)
        self.assertEqual(seen[-1], (len(bundle), len(bundle)))
        reads = [item[0] for item in seen]
        self.assertEqual(reads, sorted(reads))            # 只增不减
        self.assertTrue(all(total == len(bundle) for _, total in seen))
        self.assertEqual(srv.seen[0][1].get("Authorization"), "Bearer tok")

    def test_download_cancel_raises_chinese_error(self):
        bundle = trc.make_bundle()
        with trc._Server(self._route(bundle)) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            with self.assertRaisesRegex(frc.FittingRoomError, "已取消下载"):
                frc.download_bundle(cfg, SKIN_ID, cancel=lambda: True)

    def test_download_size_limit(self):
        bundle = trc.make_bundle()
        with trc._Server(self._route(bundle)) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            with mock.patch.object(frc, "MAX_BUNDLE_BYTES", 10):
                with self.assertRaisesRegex(frc.FittingRoomFormatError,
                                            "大小上限"):
                    frc.download_bundle(cfg, SKIN_ID)

    def test_progress_callback_error_is_ignored(self):
        bundle = trc.make_bundle()
        calls = []

        def boom(_read, _total):
            calls.append(1)
            raise RuntimeError("callback broken")

        with trc._Server(self._route(bundle)) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            got = frc.download_bundle(cfg, SKIN_ID, progress=boom)
        self.assertEqual(got, bundle)
        self.assertEqual(len(calls), 1)

    def test_download_still_validates_token_and_id(self):
        with trc._Server({}) as srv:
            with self.assertRaisesRegex(frc.FittingRoomError, "个人令牌"):
                frc.download_bundle({"base_url": srv.base, "token": ""},
                                    SKIN_ID)
            self.assertEqual(srv.seen, [])
            with self.assertRaises(frc.FittingRoomFormatError):
                frc.download_bundle({"base_url": srv.base, "token": "tok"},
                                    "../etc")


class StreamHelperTests(unittest.TestCase):
    def test_content_length(self):
        class FakeHeaders:
            def __init__(self, value):
                self.value = value

            def get(self, _name):
                return self.value

        self.assertEqual(frs._content_length(FakeHeaders("100"), 100), 100)
        self.assertEqual(frs._content_length(FakeHeaders("101"), 100), 0)
        self.assertEqual(frs._content_length(FakeHeaders("abc"), 100), 0)
        self.assertEqual(frs._content_length(FakeHeaders(None), 100), 0)
        self.assertEqual(frs._content_length(FakeHeaders("-5"), 100), 0)
        self.assertEqual(frs._content_length(None, 100), 0)

    def test_read_stream_progress_limit_and_cancel(self):
        class FakeResp:
            def __init__(self, chunks):
                self.chunks = list(chunks)

            def read(self, _size):
                return self.chunks.pop(0) if self.chunks else b""

        seen = []
        got = frs._read_stream(FakeResp([b"ab", b"cd", b""]), 10,
                               lambda r, t: seen.append((r, t)), None, 4)
        self.assertEqual(got, b"abcd")
        self.assertEqual(seen, [(2, 4), (4, 4)])
        with self.assertRaisesRegex(frc.FittingRoomFormatError, "大小上限"):
            frs._read_stream(FakeResp([b"abcde"]), 4, None, None, 4)
        state = {"cancel": False}

        def flip():
            state["cancel"] = True
            return True

        with self.assertRaisesRegex(frc.FittingRoomError, "已取消下载"):
            frs._read_stream(FakeResp([b"ab", b"cd"]), 10, None, flip, 4)


if __name__ == "__main__":
    unittest.main()