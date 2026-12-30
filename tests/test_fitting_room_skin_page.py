# -*- coding: utf-8 -*-
"""fitting_room_skin_page 测试：分页响应解析、参数钳制、请求路径与累积状态。"""

from __future__ import annotations

import unittest
from unittest import mock

import fitting_room.fitting_room_client as frc
from fitting_room.fitting_room_skin_page import (
    SKIN_MAX_LIMIT, SKIN_PAGE_SIZE, SkinListState, SkinPage,
    list_skins_page, normalize_query, parse_skin_page)


def _item(skin_id, status="succeeded"):
    return {"id": skin_id, "displayName": skin_id, "status": status}


class ParseTests(unittest.TestCase):
    def test_normal_page_keeps_total_has_more_offset(self):
        data = {"skins": [_item("pet-a"), _item("pet-b")], "total": 25,
                "hasMore": True, "offset": 10}
        page = parse_skin_page(data)
        self.assertEqual([s.id for s in page.skins], ["pet-a", "pet-b"])
        self.assertEqual(page.total, 25)
        self.assertTrue(page.has_more)
        self.assertEqual(page.offset, 10)

    def test_old_server_without_total_falls_back_to_page_size(self):
        page = parse_skin_page({"skins": [_item("pet-a")]}, offset=0)
        self.assertEqual(page.total, 1)
        self.assertFalse(page.has_more)
        self.assertEqual(page.offset, 0)

    def test_invalid_fields_fall_back_without_crashing(self):
        page = parse_skin_page({"skins": [_item("pet-a")], "total": "x",
                                "hasMore": "yes", "offset": -3}, offset=5)
        self.assertEqual(page.total, 1)
        self.assertFalse(page.has_more)
        self.assertEqual(page.offset, 5)

    def test_non_list_skins_raise_format_error(self):
        with self.assertRaises(frc.FittingRoomFormatError):
            parse_skin_page({"skins": "oops"})
        with self.assertRaises(frc.FittingRoomFormatError):
            parse_skin_page([])

    def test_bad_skin_items_are_skipped(self):
        page = parse_skin_page({"skins": ["bad", {"id": ""}, _item("pet-a")]})
        self.assertEqual([s.id for s in page.skins], ["pet-a"])


class QueryTests(unittest.TestCase):
    def test_normalize_clamps(self):
        self.assertEqual(normalize_query(0, -5), (1, 0))
        self.assertEqual(normalize_query(999, "3"), (SKIN_MAX_LIMIT, 3))
        self.assertEqual(normalize_query("bad", 2), (SKIN_PAGE_SIZE, 2))

    def test_list_skins_page_requests_limit_and_offset(self):
        captured = {}

        def fake_get_json(cfg, path):
            captured["cfg"] = cfg
            captured["path"] = path
            return {"skins": [_item("pet-a")], "total": 11, "hasMore": True,
                    "offset": 10}

        with mock.patch.object(frc, "_get_json", fake_get_json), \
                mock.patch.object(frc, "effective_config",
                                  lambda cfg: dict(cfg or {})):
            page = list_skins_page(
                {"base_url": "https://x.test", "token": "t"},
                limit=999, offset=10)
        self.assertEqual(captured["path"],
                         "/api/pet/skins?limit=100&offset=10")
        self.assertEqual(page.total, 11)
        self.assertTrue(page.has_more)


class StateTests(unittest.TestCase):
    @staticmethod
    def _page(ids, total, has_more, offset=0, status="succeeded"):
        skins = [mock.Mock(id=skin_id, status=status) for skin_id in ids]
        return SkinPage(skins=skins, total=total, has_more=has_more,
                        offset=offset)

    def test_refresh_replaces_and_append_dedupes(self):
        st = SkinListState()
        fresh = st.apply(self._page(["a", "b"], 4, True))
        self.assertEqual([s.id for s in fresh], ["a", "b"])
        more = st.apply(self._page(["b", "c"], 4, True, offset=2),
                        append=True)
        self.assertEqual([s.id for s in more], ["c"])
        self.assertEqual([s.id for s in st.skins], ["a", "b", "c"])
        self.assertEqual(st.remaining, 1)
        self.assertEqual(st.total, 4)
        self.assertTrue(st.has_more)

    def test_refresh_limit_keeps_expanded_pages_but_caps(self):
        st = SkinListState()
        self.assertEqual(st.refresh_limit(), SKIN_PAGE_SIZE)
        st.skins = [mock.Mock(id=f"p{i}") for i in range(25)]
        self.assertEqual(st.refresh_limit(), 25)
        st.skins = [mock.Mock(id=f"p{i}") for i in range(150)]
        self.assertEqual(st.refresh_limit(), SKIN_MAX_LIMIT)

    def test_needs_poll_only_when_running_skin(self):
        st = SkinListState()
        st.apply(self._page(["a"], 1, False))
        self.assertFalse(st.needs_poll())
        st.apply(self._page(["a"], 1, False, status="running"))
        self.assertTrue(st.needs_poll())


if __name__ == "__main__":
    unittest.main()