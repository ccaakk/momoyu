# -*- coding: utf-8 -*-
"""agent_confirm_theme 测试：PowerShell 调色板与字体常量合法性（纯常量，无 Tk）。"""

from __future__ import annotations

import re
import unittest

import agent_confirm_theme as ps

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


if __name__ == "__main__":
    unittest.main()