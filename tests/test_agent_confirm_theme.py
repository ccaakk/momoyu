# -*- coding: utf-8 -*-
"""agent_confirm_theme 测试：三套调色板、样式名规范化与旧常量兼容（纯数据，无 Tk）。"""

from __future__ import annotations

import re
import unittest

import agent.agent_confirm_theme as ps

HEX_RE = re.compile(r"^#[0-9a-f]{6}$")
COLOR_NAMES = (
    "BG", "TITLE_BG", "TITLE_FG", "TITLE_HOVER", "TITLE_CLOSE_HOVER",
    "FG", "MUTED", "BORDER", "INPUT_BG",
    "ACCENT", "HOVER", "SELECT_BG", "BTN_BG", "PRIMARY_BG", "PRIMARY_FG",
    "PRIMARY_HOVER", "DANGER", "DANGER_BORDER", "ERROR", "DISABLED",
    "SCROLL_BG", "SCROLL_TROUGH", "SCROLL_ACTIVE",
)
FONT_NAMES = (
    "FONT_TITLE", "FONT_PROMPT", "FONT_HEADER", "FONT_BODY", "FONT_SMALL",
    "FONT_BTN", "FONT_BTN_BOLD",
)
PALETTE_COLOR_FIELDS = tuple(name.lower() for name in COLOR_NAMES)
PALETTE_FONT_FIELDS = tuple(name.lower() for name in FONT_NAMES)
PALETTES = (ps.POWERSHELL_THEME, ps.DARK_THEME, ps.LIGHT_THEME)


class ThemeConstantTests(unittest.TestCase):
    def test_all_colors_are_lowercase_hex(self):
        for name in COLOR_NAMES:
            self.assertRegex(getattr(ps, name), HEX_RE, name)
        self.assertEqual(ps.BG, "#012456")  # 经典 PowerShell 蓝

    def test_fonts_use_monospace_consolas(self):
        self.assertEqual(ps.FONT_FAMILY, "Consolas")
        for name in FONT_NAMES:
            font = getattr(ps, name)
            self.assertIsInstance(font, tuple, name)
            self.assertEqual(font[0], "Consolas", name)
            self.assertIsInstance(font[1], int, name)

    def test_theme_module_exports_all_palette_names(self):
        for name in COLOR_NAMES + FONT_NAMES + ("FONT_FAMILY",):
            self.assertIn(name, ps.__all__, name)
        self.assertNotIn("tkinter", ps.__dict__)
        for name in ("ConfirmPalette", "POWERSHELL_THEME", "DARK_THEME",
                     "LIGHT_THEME", "DEFAULT_STYLE", "STYLE_NAMES",
                     "STYLE_LABELS", "normalize_style_name", "get_palette"):
            self.assertIn(name, ps.__all__, name)

    def test_legacy_constants_alias_powershell_palette(self):
        pal = ps.POWERSHELL_THEME
        for name, field in zip(COLOR_NAMES, PALETTE_COLOR_FIELDS):
            self.assertEqual(getattr(ps, name), getattr(pal, field), name)
        for name, field in zip(FONT_NAMES, PALETTE_FONT_FIELDS):
            self.assertEqual(getattr(ps, name), getattr(pal, field), name)
        self.assertEqual(pal.title_text, "Windows PowerShell")
        self.assertEqual(pal.prompt_text, "PS>")


class PaletteTests(unittest.TestCase):
    def test_palettes_have_all_fields_and_valid_values(self):
        for pal in PALETTES:
            for field in PALETTE_COLOR_FIELDS:
                self.assertRegex(getattr(pal, field), HEX_RE, field)
            for field in PALETTE_FONT_FIELDS:
                font = getattr(pal, field)
                self.assertIsInstance(font, tuple, field)
                self.assertGreaterEqual(len(font), 2, field)
                self.assertIsInstance(font[0], str, field)
                self.assertIsInstance(font[1], int, field)
            self.assertTrue(pal.title_text)
            self.assertTrue(pal.prompt_text)
            self.assertIn(pal.code_style, ("monokai", "friendly"))

    def test_code_style_matches_theme(self):
        self.assertEqual(ps.POWERSHELL_THEME.code_style, "monokai")
        self.assertEqual(ps.DARK_THEME.code_style, "monokai")
        self.assertEqual(ps.LIGHT_THEME.code_style, "friendly")

    def test_styles_are_visually_distinct(self):
        self.assertNotEqual(ps.DARK_THEME.bg, ps.LIGHT_THEME.bg)
        self.assertNotEqual(ps.DARK_THEME.bg, ps.POWERSHELL_THEME.bg)
        self.assertEqual(ps.DARK_THEME.bg, "#20242c")
        self.assertEqual(ps.LIGHT_THEME.bg, "#f5f6f8")

    def test_normalize_and_get_palette(self):
        self.assertEqual(ps.DEFAULT_STYLE, "powershell")
        self.assertEqual(ps.STYLE_NAMES, ("powershell", "dark", "light"))
        self.assertEqual(ps.normalize_style_name(" Dark "), "dark")
        self.assertEqual(ps.normalize_style_name("LIGHT"), "light")
        for bad in (None, "", "nope", 1, [], {}):
            self.assertEqual(ps.normalize_style_name(bad), "powershell", bad)
        self.assertIs(ps.get_palette("dark"), ps.DARK_THEME)
        self.assertIs(ps.get_palette("light"), ps.LIGHT_THEME)
        self.assertIs(ps.get_palette(None), ps.POWERSHELL_THEME)
        self.assertIs(ps.get_palette("junk"), ps.POWERSHELL_THEME)


if __name__ == "__main__":
    unittest.main()