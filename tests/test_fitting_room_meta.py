# -*- coding: utf-8 -*-
"""fitting_room_meta 测试：安装元数据读写与更新判定（纯标准库，离线）。"""

import json
import os
import tempfile
import unittest

import fitting_room.fitting_room_meta as frm

SHA_A = "a" * 64
SHA_B = "b" * 64


class CleanMetaTests(unittest.TestCase):
    def test_non_dict_returns_empty_fields(self):
        for raw in (None, "x", 123, [1, 2]):
            meta = frm.clean_meta(raw)
            self.assertEqual(set(meta), set(frm.META_FIELDS))
            self.assertTrue(all(v == "" for v in meta.values()))

    def test_trims_truncates_and_drops_unknown(self):
        meta = frm.clean_meta({
            "slug": "  pet-abc  ",
            "bundle_sha256": "A" * 300,
            "source_updated_at": 123,
            "installed_at": "2026-12-28T00:00:00Z",
            "extra": "ignored",
        })
        self.assertEqual(meta["slug"], "pet-abc")
        self.assertEqual(len(meta["bundle_sha256"]), 200)
        self.assertEqual(meta["source_updated_at"], "")
        self.assertEqual(meta["installed_at"], "2026-12-28T00:00:00Z")
        self.assertNotIn("extra", meta)


class ReadWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name

    def test_roundtrip_and_no_tmp_left(self):
        meta = {"slug": "pet-abc", "bundle_sha256": SHA_A,
                "source_updated_at": "2026-12-28T01:02:00.000Z",
                "installed_at": "2026-12-28T02:00:00Z"}
        self.assertTrue(frm.write_meta(self.root, meta))
        self.assertEqual(frm.read_meta(self.root), meta)
        self.assertEqual(os.listdir(self.root), [frm.META_NAME])

    def test_missing_file_returns_empty_fields(self):
        meta = frm.read_meta(self.root)
        self.assertEqual(set(meta), set(frm.META_FIELDS))
        self.assertTrue(all(v == "" for v in meta.values()))

    def test_corrupt_file_returns_empty_fields(self):
        with open(frm.meta_path(self.root), "w", encoding="utf-8") as f:
            f.write("{broken")
        meta = frm.read_meta(self.root)
        self.assertTrue(all(v == "" for v in meta.values()))

    def test_oversize_file_returns_empty_fields(self):
        with open(frm.meta_path(self.root), "w", encoding="utf-8") as f:
            f.write(json.dumps({"slug": "x" * (frm.MAX_META_BYTES + 10)}))
        meta = frm.read_meta(self.root)
        self.assertTrue(all(v == "" for v in meta.values()))

    def test_write_to_missing_dir_fails_cleanly(self):
        target = os.path.join(self.root, "nope")
        self.assertFalse(frm.write_meta(target, {"slug": "x"}))


class UpdateAvailableTests(unittest.TestCase):
    def _local(self, sha="", updated=""):
        return {"slug": "pet-abc", "bundle_sha256": sha,
                "source_updated_at": updated}

    def test_no_local_meta_is_never_update(self):
        self.assertFalse(frm.update_available({}, "2026-12-28T01:00:00Z",
                                              SHA_A))
        self.assertFalse(frm.update_available(None, "x", "y"))

    def test_sha_compared_when_both_present(self):
        local = self._local(sha=SHA_A, updated="t1")
        self.assertTrue(frm.update_available(local, "t1", SHA_B))
        self.assertFalse(frm.update_available(local, "t2", SHA_A))

    def test_updated_at_compared_without_sha(self):
        local = self._local(updated="t1")
        self.assertTrue(frm.update_available(local, "t2"))
        self.assertFalse(frm.update_available(local, "t1"))
        # 仅一侧有 sha 且服务端缺 updated_at：无法比较，不提示更新
        self.assertFalse(frm.update_available(local, "", SHA_A))
        self.assertFalse(frm.update_available(local, "", ""))

    def test_one_sided_sha_falls_back_to_updated_at(self):
        local = self._local(sha=SHA_A, updated="t1")
        self.assertTrue(frm.update_available(local, "t2", ""))
        self.assertFalse(frm.update_available(local, "t1", ""))
        local = self._local(updated="t1")
        self.assertFalse(frm.update_available(local, "", SHA_A))

    def test_sha_case_insensitive(self):
        local = self._local(sha=SHA_A.upper())
        self.assertFalse(frm.update_available(local, "", SHA_A))
        self.assertTrue(frm.update_available(local, "", SHA_B))


class SkinIsAtlasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name

    def _write(self, name, data):
        d = os.path.join(self.root, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "pet.json"), "w", encoding="utf-8") as f:
            if isinstance(data, str):
                f.write(data)
            else:
                json.dump(data, f)

    def test_atlas_true_rig_and_missing_false(self):
        self._write("fitting-atlas", {"render": {"kind": "atlas"}})
        self._write("fitting-rig", {"render": {"kind": "rig"}})
        self._write("fitting-plain", {"frames": {"idle_0": "idle_0.png"}})
        self._write("fitting-bad", "{broken")
        self.assertTrue(frm.skin_is_atlas("fitting-atlas", self.root))
        self.assertFalse(frm.skin_is_atlas("fitting-rig", self.root))
        self.assertFalse(frm.skin_is_atlas("fitting-plain", self.root))
        self.assertFalse(frm.skin_is_atlas("fitting-bad", self.root))
        self.assertFalse(frm.skin_is_atlas("fitting-missing", self.root))
        self.assertFalse(frm.skin_is_atlas("", self.root))


if __name__ == "__main__":
    unittest.main()
