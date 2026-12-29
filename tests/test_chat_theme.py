# -*- coding: utf-8 -*-
"""chat_theme 的离线单测：双主题调色板的完整性与规范化。"""

import re
import unittest

import chat.chat_theme as chat_theme
from chat.chat_theme import (
    ChatTheme,
    get_palette,
    load_theme_name,
    normalize_theme_name,
)

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# 颜色字段（非字体/样式字段）在两套主题里都必须是合法 #rrggbb
COLOR_FIELDS = (
    "bg", "card", "border", "fg", "accent", "gray", "error",
    "user_bg", "user_fg", "code_bg", "code_fg", "input_bg",
    "h1_fg", "h2_fg", "marker_fg", "link_fg",
    "inline_code_bg", "inline_code_fg", "quote_bar", "quote_bg",
    "codebar_bg", "table_head_fg", "table_rule_fg", "name_fg",
    "accent_fg", "btn_bg",
)


class TestNormalizeThemeName(unittest.TestCase):
    def test_light_round_trips(self):
        self.assertEqual(normalize_theme_name("light"), "light")

    def test_case_insensitive(self):
        self.assertEqual(normalize_theme_name("LIGHT"), "light")
        self.assertEqual(normalize_theme_name("Light"), "light")

    def test_invalid_falls_back_to_dark(self):
        for value in (None, "", "dark", "DARK", "blue", 123, ["light"]):
            with self.subTest(value=value):
                self.assertEqual(normalize_theme_name(value), "dark")


class TestPalettes(unittest.TestCase):
    def test_get_palette_returns_both_themes(self):
        self.assertEqual(get_palette("dark"), chat_theme.DARK_THEME)
        self.assertEqual(get_palette("light"), chat_theme.LIGHT_THEME)

    def test_get_palette_invalid_name_falls_back_to_dark(self):
        self.assertEqual(get_palette("nope"), chat_theme.DARK_THEME)
        self.assertEqual(get_palette(None), chat_theme.DARK_THEME)

    def test_color_fields_valid_in_both_themes(self):
        for theme in (chat_theme.DARK_THEME, chat_theme.LIGHT_THEME):
            for field in COLOR_FIELDS:
                value = getattr(theme, field)
                self.assertTrue(
                    HEX_RE.match(value),
                    f"{field}={value!r} 不是合法 #rrggbb")

    def test_palettes_share_same_fields(self):
        self.assertEqual(
            set(chat_theme.DARK_THEME.__dataclass_fields__),
            set(chat_theme.LIGHT_THEME.__dataclass_fields__))

    def test_style_name_matches_theme(self):
        self.assertEqual(chat_theme.DARK_THEME.code_style, "monokai")
        self.assertEqual(chat_theme.LIGHT_THEME.code_style, "friendly")

    def test_table_font_is_tuple(self):
        for theme in (chat_theme.DARK_THEME, chat_theme.LIGHT_THEME):
            self.assertEqual(len(theme.table_font), 2)
            self.assertIsInstance(theme.table_font[1], int)

    def test_light_theme_differs_from_dark(self):
        self.assertNotEqual(
            chat_theme.DARK_THEME.bg, chat_theme.LIGHT_THEME.bg)


class TestLoadThemeName(unittest.TestCase):
    def test_reads_chat_theme_key(self):
        self.assertEqual(load_theme_name({"chat_theme": "light"}), "light")
        self.assertEqual(load_theme_name({"chat_theme": "dark"}), "dark")

    def test_missing_or_invalid_key_defaults_to_dark(self):
        self.assertEqual(load_theme_name({}), "dark")
        self.assertEqual(load_theme_name(None), "dark")
        self.assertEqual(load_theme_name({"chat_theme": "junk"}), "dark")


class TestBackwardCompat(unittest.TestCase):
    """旧构造法（只传原 8 个颜色字段）必须仍然可用。"""

    def test_partial_construction_uses_dark_defaults(self):
        theme = ChatTheme(bg="#111111", card="#222222", border="#333333",
                          fg="#444444", accent="#555555", gray="#666666",
                          error="#777777")
        self.assertEqual(theme.bg, "#111111")
        # 新字段给默认值，不抛 TypeError
        self.assertTrue(HEX_RE.match(theme.inline_code_bg))
        self.assertEqual(theme.code_style, "monokai")


if __name__ == "__main__":
    unittest.main()
