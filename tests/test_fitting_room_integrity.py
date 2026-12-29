# -*- coding: utf-8 -*-
"""试衣间皮肤包完整性测试：大小 / sha256 校验、解压上限、安装元数据与列表合并。

复用 test_fitting_room_client 的合成皮肤包与临时皮肤目录。
"""

import hashlib
import os
import unittest
from unittest import mock

import fitting_room.fitting_room_client as frc
import fitting_room.fitting_room_meta as fitting_room_meta
from test_fitting_room_client import (
    SKIN_ID, SKIN_ITEM, _SkinDirCase, make_bundle)


class InstallIntegrityTests(_SkinDirCase):
    def test_expected_sha256_and_bytes_pass_and_write_meta(self):
        bundle = make_bundle()
        sha = hashlib.sha256(bundle).hexdigest()
        name, _ = frc.install_skin(
            bundle, root=self.root, expected_sha256=sha.upper(),
            expected_bytes=len(bundle),
            source_updated_at="2026-12-28T01:02:00.000Z")
        meta = fitting_room_meta.read_meta(os.path.join(self.root, name))
        self.assertEqual(meta["slug"], SKIN_ID)
        self.assertEqual(meta["bundle_sha256"], sha)
        self.assertEqual(meta["source_updated_at"],
                         "2026-12-28T01:02:00.000Z")
        self.assertTrue(meta["installed_at"])
        listed = frc.list_installed()
        self.assertEqual(listed[0]["bundle_sha256"], sha)
        self.assertEqual(listed[0]["source_updated_at"],
                         "2026-12-28T01:02:00.000Z")

    def test_wrong_sha256_rejected_without_touching_disk(self):
        bundle = make_bundle()
        with self.assertRaises(frc.FittingRoomFormatError) as ctx:
            frc.install_skin(bundle, root=self.root,
                             expected_sha256="0" * 64)
        self.assertIn("校验和不匹配", str(ctx.exception))
        self.assertEqual(os.listdir(self.root), [])

    def test_malformed_sha256_rejected(self):
        bundle = make_bundle()
        for bad in ("xyz", "0" * 63, "g" * 64, 123):
            with self.assertRaises(frc.FittingRoomFormatError) as ctx:
                frc.install_skin(bundle, root=self.root,
                                 expected_sha256=bad)
            self.assertIn("校验和格式非法", str(ctx.exception))
        self.assertEqual(os.listdir(self.root), [])

    def test_expected_bytes_mismatch_rejected(self):
        bundle = make_bundle()
        with self.assertRaises(frc.FittingRoomFormatError) as ctx:
            frc.install_skin(bundle, root=self.root,
                             expected_bytes=len(bundle) + 1)
        self.assertIn("大小与服务器记录不一致", str(ctx.exception))
        self.assertEqual(os.listdir(self.root), [])
        # 0 / None 视为未知，不校验
        frc.install_skin(bundle, root=self.root, expected_bytes=0)
        self.assertEqual(len(frc.list_installed()), 1)

    def test_total_uncompressed_limit_precheck(self):
        with mock.patch.object(frc, "MAX_TOTAL_UNCOMPRESSED_BYTES", 100):
            with self.assertRaises(frc.FittingRoomFormatError) as ctx:
                frc.install_skin(make_bundle(), root=self.root)
        self.assertIn("超过上限", str(ctx.exception))
        self.assertEqual(os.listdir(self.root), [])

    def test_total_uncompressed_limit_actual_bytes(self):
        # 跳过 zip 头预检，验证写盘时按实际字节再检一次
        with mock.patch.object(frc, "_check_limits", lambda *a, **k: None), \
                mock.patch.object(frc, "MAX_TOTAL_UNCOMPRESSED_BYTES", 100):
            with self.assertRaises(frc.FittingRoomFormatError) as ctx:
                frc.install_skin(make_bundle(), root=self.root)
        self.assertIn("超过上限", str(ctx.exception))
        self.assertEqual(os.listdir(self.root), [])

    def test_old_install_without_meta_lists_empty_fields(self):
        name, _ = frc.install_skin(make_bundle(), root=self.root)
        os.remove(os.path.join(self.root, name, ".fitting-meta.json"))
        listed = frc.list_installed()
        self.assertEqual(listed[0]["installed_at"], "")
        self.assertEqual(listed[0]["bundle_sha256"], "")
        self.assertEqual(listed[0]["source_updated_at"], "")


class SkinSummaryShaTests(unittest.TestCase):
    def test_parse_bundle_sha256(self):
        item = dict(SKIN_ITEM, bundleSha256="A" * 64)
        self.assertEqual(frc._parse_skin(item).bundle_sha256, "a" * 64)
        for bad in ("xyz", "a" * 63, 123, None, ["a"]):
            item = dict(SKIN_ITEM, bundleSha256=bad)
            self.assertEqual(frc._parse_skin(item).bundle_sha256, "")
        self.assertEqual(frc._parse_skin(dict(SKIN_ITEM)).bundle_sha256, "")


if __name__ == "__main__":
    unittest.main()
