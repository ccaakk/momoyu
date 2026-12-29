# -*- coding: utf-8 -*-
"""确认面板的三套配色方案：PowerShell 蓝（默认）/ 深色 / 浅色（纯数据，不 import tkinter）。

设计目标：
- 独立于 settings_theme（设置窗口的深灰配色），只服务桌宠旁确认面板与其内容体；
- 纯数据模块，不依赖 tkinter / Pillow / work_timer，可在无 GUI 环境离线导入；
- 颜色统一为 #rrggbb 小写十六进制；PowerShell 蓝用 Consolas 等宽字，深色 / 浅色用
  Microsoft YaHei UI 与设置窗 / 聊天窗保持一致；
- 模块级旧常量（BG / TITLE_BG / FONT_TITLE …）保留为 PowerShell 调色板的别名，兼容旧调用方。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConfirmPalette:
    """确认面板一套样式：颜色 + 字体 + 标题 / 提示符文案。"""

    # ---- 配色 ----
    bg: str                  # 控制台主体背景
    title_bg: str            # 顶部标题条背景
    title_fg: str            # 标题条文字 / 窗口控制按钮
    title_hover: str         # 最小化 / 最大化按钮悬停
    title_close_hover: str   # 关闭按钮悬停（红底白字）
    fg: str                  # 控制台正文文字
    muted: str               # 次要信息（队列 / 项目 / 页脚）
    border: str              # 窗口描边、输入区边框
    input_bg: str            # 详情 / 计划正文背景
    accent: str              # 强调色（工具名 / 问题 header / 提示符）
    hover: str               # 按钮 / 选项悬停背景
    select_bg: str           # 文本选区 / 单复选框选中底色
    btn_bg: str              # 次级按钮背景
    primary_bg: str          # 主按钮背景（反选）
    primary_fg: str          # 主按钮文字
    primary_hover: str       # 主按钮悬停
    danger: str              # 危险按钮文字（拒绝）
    danger_border: str       # 危险按钮描边
    error: str               # 错误提示文字
    disabled: str            # 禁用按钮 / 控件文字
    scroll_bg: str           # 滚动条滑块
    scroll_trough: str       # 滚动条槽
    scroll_active: str       # 滚动条悬停
    # ---- 字体 ----
    font_title: tuple
    font_prompt: tuple
    font_header: tuple
    font_body: tuple
    font_small: tuple
    font_btn: tuple
    font_btn_bold: tuple
    # ---- 文案 ----
    title_text: str          # 标题条文字
    prompt_text: str         # 正文左上角提示符
    code_style: str          # 代码块高亮配色名（Pygments 风格，如 monokai / friendly）


# ---- 配色（Windows PowerShell 经典蓝底控制台）----
POWERSHELL_THEME = ConfirmPalette(
    bg="#012456",
    title_bg="#ffffff",
    title_fg="#1a1a1a",
    title_hover="#e5e5e5",
    title_close_hover="#e81123",
    fg="#f2f2f2",
    muted="#9db5cc",
    border="#3c6e9f",
    input_bg="#001b3f",
    accent="#7fd6ff",
    hover="#0b3a78",
    select_bg="#0b3a78",
    btn_bg="#012456",
    primary_bg="#f2f2f2",
    primary_fg="#012456",
    primary_hover="#d7e3f2",
    danger="#ff9e9e",
    danger_border="#b05a66",
    error="#ff8a80",
    disabled="#6c86a3",
    scroll_bg="#0b3a78",
    scroll_trough="#012456",
    scroll_active="#7fd6ff",
    font_title=("Consolas", 10, "bold"),
    font_prompt=("Consolas", 10, "bold"),
    font_header=("Consolas", 9, "bold"),
    font_body=("Consolas", 10),
    font_small=("Consolas", 9),
    font_btn=("Consolas", 9),
    font_btn_bold=("Consolas", 9, "bold"),
    title_text="Windows PowerShell",
    prompt_text="PS>",
    code_style="monokai",
)

# ---- 深色：与设置窗 / 聊天窗暗色一致 ----
_DARK_FONT = "Microsoft YaHei UI"
DARK_THEME = ConfirmPalette(
    bg="#20242c",
    title_bg="#191e26",
    title_fg="#e8eaed",
    title_hover="#2b323d",
    title_close_hover="#e81123",
    fg="#e8eaed",
    muted="#8b93a1",
    border="#3a4048",
    input_bg="#191e26",
    accent="#4fc3f7",
    hover="#2b323d",
    select_bg="#2d4a5b",
    btn_bg="#20242c",
    primary_bg="#4fc3f7",
    primary_fg="#0d1b24",
    primary_hover="#6fd0fb",
    danger="#ff8a80",
    danger_border="#b05a66",
    error="#ff8a80",
    disabled="#6b7280",
    scroll_bg="#3a4048",
    scroll_trough="#20242c",
    scroll_active="#4fc3f7",
    font_title=(_DARK_FONT, 10, "bold"),
    font_prompt=(_DARK_FONT, 10, "bold"),
    font_header=(_DARK_FONT, 9, "bold"),
    font_body=(_DARK_FONT, 10),
    font_small=(_DARK_FONT, 9),
    font_btn=(_DARK_FONT, 9),
    font_btn_bold=(_DARK_FONT, 9, "bold"),
    title_text="Claude Code",
    prompt_text=">",
    code_style="monokai",
)

# ---- 浅色：与聊天窗亮色一致 ----
LIGHT_THEME = ConfirmPalette(
    bg="#f5f6f8",
    title_bg="#e4e7ec",
    title_fg="#1f2329",
    title_hover="#d5d9e0",
    title_close_hover="#e81123",
    fg="#1f2329",
    muted="#6b7280",
    border="#d5d9e0",
    input_bg="#ffffff",
    accent="#2f6ffb",
    hover="#e8edf5",
    select_bg="#dbeafe",
    btn_bg="#f5f6f8",
    primary_bg="#2f6ffb",
    primary_fg="#ffffff",
    primary_hover="#1f5bd6",
    danger="#d93025",
    danger_border="#e08a84",
    error="#d93025",
    disabled="#9aa3b2",
    scroll_bg="#c9ced8",
    scroll_trough="#f5f6f8",
    scroll_active="#2f6ffb",
    font_title=(_DARK_FONT, 10, "bold"),
    font_prompt=(_DARK_FONT, 10, "bold"),
    font_header=(_DARK_FONT, 9, "bold"),
    font_body=(_DARK_FONT, 10),
    font_small=(_DARK_FONT, 9),
    font_btn=(_DARK_FONT, 9),
    font_btn_bold=(_DARK_FONT, 9, "bold"),
    title_text="Claude Code",
    prompt_text=">",
    code_style="friendly",
)

# 样式名（配置 agent_watch.style 的合法取值）与设置页展示文案（保持顺序）
DEFAULT_STYLE = "powershell"
STYLE_NAMES = ("powershell", "dark", "light")
STYLE_LABELS = {"powershell": "PowerShell 蓝", "dark": "深色", "light": "浅色"}
_THEMES = {
    "powershell": POWERSHELL_THEME,
    "dark": DARK_THEME,
    "light": LIGHT_THEME,
}


def normalize_style_name(value: object) -> str:
    """把任意配置值规范成合法样式名；非法 / 缺省 / 非字符串一律回退 PowerShell 蓝。"""
    if isinstance(value, str):
        name = value.strip().lower()
        if name in _THEMES:
            return name
    return DEFAULT_STYLE


def get_palette(name: object) -> ConfirmPalette:
    """按样式名返回调色板；非法名字回退 PowerShell 蓝。"""
    return _THEMES[normalize_style_name(name)]


# ---- 旧模块级常量（PowerShell 调色板别名，兼容旧调用方与测试）----
BG = POWERSHELL_THEME.bg
TITLE_BG = POWERSHELL_THEME.title_bg
TITLE_FG = POWERSHELL_THEME.title_fg
TITLE_HOVER = POWERSHELL_THEME.title_hover
TITLE_CLOSE_HOVER = POWERSHELL_THEME.title_close_hover
FG = POWERSHELL_THEME.fg
MUTED = POWERSHELL_THEME.muted
BORDER = POWERSHELL_THEME.border
INPUT_BG = POWERSHELL_THEME.input_bg
ACCENT = POWERSHELL_THEME.accent
HOVER = POWERSHELL_THEME.hover
SELECT_BG = POWERSHELL_THEME.select_bg
BTN_BG = POWERSHELL_THEME.btn_bg
PRIMARY_BG = POWERSHELL_THEME.primary_bg
PRIMARY_FG = POWERSHELL_THEME.primary_fg
PRIMARY_HOVER = POWERSHELL_THEME.primary_hover
DANGER = POWERSHELL_THEME.danger
DANGER_BORDER = POWERSHELL_THEME.danger_border
ERROR = POWERSHELL_THEME.error
DISABLED = POWERSHELL_THEME.disabled
SCROLL_BG = POWERSHELL_THEME.scroll_bg
SCROLL_TROUGH = POWERSHELL_THEME.scroll_trough
SCROLL_ACTIVE = POWERSHELL_THEME.scroll_active

FONT_FAMILY = "Consolas"
FONT_TITLE = POWERSHELL_THEME.font_title
FONT_PROMPT = POWERSHELL_THEME.font_prompt
FONT_HEADER = POWERSHELL_THEME.font_header
FONT_BODY = POWERSHELL_THEME.font_body
FONT_SMALL = POWERSHELL_THEME.font_small
FONT_BTN = POWERSHELL_THEME.font_btn
FONT_BTN_BOLD = POWERSHELL_THEME.font_btn_bold

__all__ = [
    "ConfirmPalette",
    "POWERSHELL_THEME",
    "DARK_THEME",
    "LIGHT_THEME",
    "DEFAULT_STYLE",
    "STYLE_NAMES",
    "STYLE_LABELS",
    "normalize_style_name",
    "get_palette",
    "BG",
    "TITLE_BG",
    "TITLE_FG",
    "TITLE_HOVER",
    "TITLE_CLOSE_HOVER",
    "FG",
    "MUTED",
    "BORDER",
    "INPUT_BG",
    "ACCENT",
    "HOVER",
    "SELECT_BG",
    "BTN_BG",
    "PRIMARY_BG",
    "PRIMARY_FG",
    "PRIMARY_HOVER",
    "DANGER",
    "DANGER_BORDER",
    "ERROR",
    "DISABLED",
    "SCROLL_BG",
    "SCROLL_TROUGH",
    "SCROLL_ACTIVE",
    "FONT_FAMILY",
    "FONT_TITLE",
    "FONT_PROMPT",
    "FONT_HEADER",
    "FONT_BODY",
    "FONT_SMALL",
    "FONT_BTN",
    "FONT_BTN_BOLD",
]