# -*- coding: utf-8 -*-
"""检查更新纯逻辑单测：不碰 Tk、不联网（urlopen 用 mock 替换）。"""

import json
import os
import unittest
from unittest import mock

import core.app_update as app_update


class FakeResponse:
    """模拟 urllib.request.urlopen 返回的上下文管理器。"""

    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class IsNewerTests(unittest.TestCase):
    def test_basic_ordering(self):
        self.assertTrue(app_update.is_newer("0.1.1", "0.1.0"))
        self.assertTrue(app_update.is_newer("0.2.0", "0.1.9"))
        self.assertTrue(app_update.is_newer("1.0.0", "0.9.9"))

    def test_same_version_not_newer(self):
        self.assertFalse(app_update.is_newer("0.1.0", "0.1.0"))
        self.assertFalse(app_update.is_newer("v0.2.0", "0.2.0"))
        self.assertFalse(app_update.is_newer("1.0", "1.0.0"))

    def test_prerelease_and_build_metadata(self):
        self.assertFalse(app_update.is_newer("1.0.0-alpha", "1.0.0"))
        self.assertTrue(app_update.is_newer("1.0.0", "1.0.0-alpha"))
        self.assertTrue(app_update.is_newer("1.0.0-beta", "1.0.0-alpha"))
        self.assertTrue(app_update.is_newer("1.0.0-alpha.2", "1.0.0-alpha.1"))
        self.assertFalse(app_update.is_newer("1.0.0+build1", "1.0.0"))

    def test_invalid_version_raises(self):
        with self.assertRaises(ValueError):
            app_update.is_newer("not-a-version", "0.1.0")
        with self.assertRaises(ValueError):
            app_update.parse_version("")


class ParseLatestVersionTests(unittest.TestCase):
    def test_reads_version_field(self):
        body = json.dumps({"name": "momoyu", "version": "1.2.3"}).encode("utf-8")
        self.assertEqual(app_update.parse_latest_version(body), "1.2.3")

    def test_rejects_bad_payloads(self):
        for body in (b"not json", json.dumps({"name": "momoyu"}).encode(),
                     json.dumps({"version": "bad"}).encode(),
                     json.dumps(["1.0.0"]).encode()):
            with self.assertRaises(app_update.UpdateError):
                app_update.parse_latest_version(body)


class FetchLatestVersionTests(unittest.TestCase):
    def test_builds_default_url(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(app_update.ENV_REGISTRY, None)
            self.assertEqual(
                app_update.latest_version_url(),
                "https://registry.npmjs.org/momoyu/latest")

    def test_registry_override(self):
        with mock.patch.dict(
                os.environ, {app_update.ENV_REGISTRY: "https://registry.npmmirror.com/"}):
            self.assertEqual(
                app_update.latest_version_url(),
                "https://registry.npmmirror.com/momoyu/latest")

    def test_fetch_success(self):
        body = json.dumps({"version": "0.2.0"}).encode("utf-8")
        with mock.patch("core.app_update.urllib.request.urlopen",
                        return_value=FakeResponse(body)) as m:
            self.assertEqual(app_update.fetch_latest_version(timeout=1), "0.2.0")
        req = m.call_args[0][0]
        self.assertTrue(req.full_url.endswith("/momoyu/latest"))
        self.assertEqual(m.call_args[1]["timeout"], 1)

    def test_fetch_network_error_wrapped(self):
        with mock.patch("core.app_update.urllib.request.urlopen",
                        side_effect=OSError("network down")):
            with self.assertRaises(app_update.UpdateError):
                app_update.fetch_latest_version()

    def test_fetch_bad_body_wrapped(self):
        with mock.patch("core.app_update.urllib.request.urlopen",
                        return_value=FakeResponse(b"oops")):
            with self.assertRaises(app_update.UpdateError):
                app_update.fetch_latest_version()


if __name__ == "__main__":
    unittest.main()
