# -*- coding: utf-8 -*-
"""pet_bubble 测试：配色回退与气泡分层绘制（纯 FakeCanvas，无显示环境可跑）。"""

from __future__ import annotations

import tkinter as tk
import unittest

import pet.pet_bubble as pet_bubble


class _FakeCanvas:
    """记录 Canvas 绘制调用并返回可控 bbox 的替身。"""

    def __init__(self, bbox=(60, 20, 180, 50), fail_on=None):
        self.bbox_result = bbox
        self.fail_on = fail_on
        self.items: list[dict] = []
        self.deleted: list = []
        self.raised: list = []
        self._next_id = 1

    def _record(self, kind, kwargs):
        if self.fail_on == kind:
            raise tk.TclError(f"fail on {kind}")
        item = {"id": self._next_id, "type": kind, "kwargs": kwargs}
        self.items.append(item)
        self._next_id += 1
        return item["id"]

    def create_text(self, x, y, **kwargs):
        kwargs.update(x=x, y=y)
        return self._record("text", kwargs)

    def create_polygon(self, *coords, **kwargs):
        kwargs["coords"] = coords
        return self._record("polygon", kwargs)

    def create_line(self, *coords, **kwargs):
        kwargs["coords"] = coords
        return self._record("line", kwargs)

    def bbox(self, _item):
        if self.fail_on == "bbox":
            raise tk.TclError("fail on bbox")
        return self.bbox_result

    def tag_raise(self, item):
        self.raised.append(item)

    def delete(self, tag):
        self.deleted.append(tag)


def _draw(cv, **overrides):
    kwargs = dict(anchor_x=120, top=6, pad=14, max_w=196, width=240,
                  side=8, zoom=1.0, head_top=80, text="思考中…",
                  kind="normal")
    kwargs.update(overrides)
    return pet_bubble.draw_bubble(cv, **kwargs)


class StyleTests(unittest.TestCase):
    def test_known_kinds_return_expected_palette(self):
        for key in ("normal", "thinking", "thought", "agent"):
            self.assertEqual(pet_bubble.style_for(key),
                             pet_bubble.KIND_STYLES[key])

    def test_kind_is_normalized(self):
        self.assertEqual(pet_bubble.style_for("  Agent "),
                         pet_bubble.KIND_STYLES["agent"])
        self.assertEqual(pet_bubble.style_for("NORMAL"),
                         pet_bubble.KIND_STYLES["normal"])

    def test_unknown_or_invalid_kind_falls_back_to_normal(self):
        for bad in ("", "   ", "unknown", None, 42, ["normal"]):
            self.assertEqual(pet_bubble.style_for(bad),
                             pet_bubble.KIND_STYLES["normal"], bad)


class DrawBubbleTests(unittest.TestCase):
    def test_draw_normal_bubble_layers_and_tags(self):
        cv = _FakeCanvas()
        self.assertTrue(_draw(cv))
        texts = [i for i in cv.items if i["type"] == "text"]
        polys = [i for i in cv.items if i["type"] == "polygon"]
        lines = [i for i in cv.items if i["type"] == "line"]
        self.assertEqual(len(texts), 1)
        self.assertEqual(len(polys), 5)   # 投影×2 + 尾巴外轮廓 + 卡片 + 尾巴内填充
        self.assertEqual(len(lines), 2)   # 高光 + 微阴影
        for item in cv.items:
            self.assertIn("bubble", item["kwargs"]["tags"])
            self.assertIn("normal", item["kwargs"]["tags"])
        # 投影先画、卡片后画
        shadow_idx = [n for n, i in enumerate(cv.items)
                      if i["type"] == "polygon"
                      and i["kwargs"].get("stipple") == pet_bubble.SHADOW_STIPPLE]
        card_idx = [n for n, i in enumerate(cv.items)
                    if i["type"] == "polygon"
                    and i["kwargs"].get("fill") == "#eaf6ff"
                    and i["kwargs"].get("outline") == "#7cc7ee"]
        self.assertEqual(len(shadow_idx), 2)
        self.assertEqual(len(card_idx), 1)
        self.assertTrue(all(s < card_idx[0] for s in shadow_idx))
        # 尾巴内填充与卡片同底色、无描边（接缝无缝）
        tail_fills = [i for i in cv.items if i["type"] == "polygon"
                      and i["kwargs"].get("fill") == "#eaf6ff"
                      and i["kwargs"].get("outline") == ""]
        self.assertEqual(len(tail_fills), 1)
        # 文字被提到最上层
        self.assertEqual(cv.raised, [texts[0]["id"]])
        # 高光线（白色）与微阴影线
        fills = [i["kwargs"].get("fill") for i in lines]
        self.assertIn(pet_bubble.HIGHLIGHT_COLOR, fills)
        self.assertIn("#d3e6f7", fills)

    def test_agent_kind_uses_accent_outline_and_tags(self):
        cv = _FakeCanvas()
        self.assertTrue(_draw(cv, kind="agent", text="思考中…"))
        cards = [i for i in cv.items if i["type"] == "polygon"
                 and i["kwargs"].get("outline") == "#4fc3f7"
                 and i["kwargs"].get("smooth") is True]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["kwargs"]["fill"],
                         pet_bubble.KIND_STYLES["agent"]["fill"])
        for item in cv.items:
            self.assertIn("agent", item["kwargs"]["tags"])

    def test_unknown_kind_draws_as_normal(self):
        cv = _FakeCanvas()
        self.assertTrue(_draw(cv, kind=123))
        for item in cv.items:
            self.assertEqual(item["kwargs"]["tags"], ("bubble", "normal"))
        cards = [i for i in cv.items if i["type"] == "polygon"
                 and i["kwargs"].get("outline") == "#7cc7ee"
                 and i["kwargs"].get("smooth") is True]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["kwargs"]["fill"], "#eaf6ff")

    def test_card_stays_within_horizontal_margins(self):
        cv = _FakeCanvas(bbox=(60, 20, 180, 50))
        self.assertTrue(_draw(cv))
        card = [i for i in cv.items if i["type"] == "polygon"
                and i["kwargs"].get("outline") == "#7cc7ee"
                and i["kwargs"].get("smooth") is True][0]
        pts = card["kwargs"]["coords"][0]
        xs = pts[0::2]
        ys = pts[1::2]
        self.assertEqual((min(xs), max(xs)), (46, 194))
        self.assertEqual((min(ys), max(ys)), (11, 59))
        self.assertGreaterEqual(min(xs), 8)
        self.assertLessEqual(max(xs), 240 - 8)
        self.assertGreaterEqual(min(ys), 6)

    def test_narrow_bubble_skips_inner_lines(self):
        cv = _FakeCanvas(bbox=(18, 20, 21, 30))
        self.assertTrue(_draw(cv, width=40, pad=1, side=8))
        self.assertEqual([i for i in cv.items if i["type"] == "line"], [])

    def test_empty_text_returns_false_without_drawing(self):
        for empty in ("", None):
            cv = _FakeCanvas()
            self.assertFalse(_draw(cv, text=empty))
            self.assertEqual(cv.items, [])

    def test_missing_bbox_returns_false(self):
        cv = _FakeCanvas(bbox=None)
        self.assertFalse(_draw(cv))
        self.assertEqual([i for i in cv.items if i["type"] != "text"], [])

    def test_tcl_error_returns_false_and_cleans_up(self):
        cv = _FakeCanvas(fail_on="polygon")
        self.assertFalse(_draw(cv))
        self.assertIn("bubble", cv.deleted)
        cv = _FakeCanvas(fail_on="text")
        self.assertFalse(_draw(cv))
        cv = _FakeCanvas(fail_on="bbox")
        self.assertFalse(_draw(cv))

    def test_zoom_scales_layout(self):
        cv = _FakeCanvas(bbox=(120, 40, 360, 100))
        self.assertTrue(_draw(cv, anchor_x=240, top=12, pad=28, max_w=392,
                             width=480, side=16, zoom=2.0, head_top=160))
        text = [i for i in cv.items if i["type"] == "text"][0]
        self.assertEqual(text["kwargs"]["font"], ("Microsoft YaHei UI", 18))


if __name__ == "__main__":
    unittest.main()