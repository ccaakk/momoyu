# -*- coding: utf-8 -*-
"""试衣间皮肤预览图测试：previewUrl 解析与带令牌的 PNG 下载。

复用 test_fitting_room_client 的本机 HTTP 服务与皮肤夹具。
"""

import os
import unittest
from unittest import mock

import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_preview as frp
from test_fitting_room_client import SKIN_ID, SKIN_ITEM, _Server

PNG = b"\x89PNG\r\n\x1a\n" + b"rest-of-png"
PREVIEW_PATH = f"/api/pet/skins/{SKIN_ID}/preview"


class PreviewParseTests(unittest.TestCase):
    def test_valid_preview_url_is_kept(self):
        skin = frc._parse_skin(dict(SKIN_ITEM, previewUrl=PREVIEW_PATH))
        self.assertEqual(skin.preview_path, PREVIEW_PATH)

    def test_other_urls_are_ignored(self):
        for bad in (
            f"/api/pet/skins/{SKIN_ID}/bundle",
            "/api/pet/skins/other-id/preview",
            "https://evil.example/api/pet/skins/x/preview",
            f"{PREVIEW_PATH}?x=1",
            123, None, ["x"],
        ):
            skin = frc._parse_skin(dict(SKIN_ITEM, previewUrl=bad))
            self.assertEqual(skin.preview_path, "", repr(bad))
        self.assertEqual(frc._parse_skin(dict(SKIN_ITEM)).preview_path, "")


class PreviewDownloadTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {
            frc.ENV_BASE_URL: "",
            frc.ENV_TOKEN: "",
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def _skin(self):
        return frc._parse_skin(dict(SKIN_ITEM, previewUrl=PREVIEW_PATH))

    def test_download_preview_uses_bearer_and_png_accept(self):
        with _Server({PREVIEW_PATH:
                      lambda _h: (200, "image/png", PNG)}) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            got = frp.download_preview(cfg, self._skin())
            self.assertEqual(got, PNG)
            self.assertEqual(srv.seen[0][0], PREVIEW_PATH)
            headers = srv.seen[0][1]
            self.assertEqual(headers.get("Authorization"), "Bearer tok")
            self.assertEqual(headers.get("Accept"), "image/png")

    def test_non_png_body_is_rejected(self):
        with _Server({PREVIEW_PATH:
                      lambda _h: (200, "text/html", "<html>oops</html>")}) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            with self.assertRaises(frc.FittingRoomFormatError) as ctx:
                frp.download_preview(cfg, self._skin())
            self.assertIn("PNG", str(ctx.exception))

    def test_skin_without_preview_url_makes_no_request(self):
        with _Server({PREVIEW_PATH:
                      lambda _h: (200, "image/png", PNG)}) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            skin = frc._parse_skin(dict(SKIN_ITEM))
            with self.assertRaises(frc.FittingRoomFormatError):
                frp.download_preview(cfg, skin)
        self.assertEqual(srv.seen, [])

    def test_404_reports_http_error(self):
        with _Server({}) as srv:
            cfg = {"base_url": srv.base, "token": "tok"}
            with self.assertRaises(frc.FittingRoomError):
                frp.download_preview(cfg, self._skin())


if __name__ == "__main__":
    unittest.main()