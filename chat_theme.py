# -*- coding: utf-8 -*-
"""聊天界面的双主题调色板：暗色（slate 精致化）与亮色（豆包/Claude 风）。

纯数据模块，不依赖 tkinter / pygments / work_timer，便于单元测试。
`ChatTheme` 从 `chat_view` 迁入并扩充；`chat_view` 仍 re-export 该类，
旧的局部构造法（只传原有 8 个颜色字段）保持兼容。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ChatTheme:
    bg: str = "#20242c"               # 窗口/消息区底色
    card: str = "#191e26"             # assistant 气泡卡片色
    border: str = "#2c3442"           # 边框/分隔线
    fg: str = "#e8eaed"               # 正文前景
    accent: str = "#4fc3f7"           # 强调色（名字/光标/链接基色）
    gray: str = "#8b93a1"             # 次要文字
    error: str = "#ff8a80"            # 错误消息
    user_bg: str = "#2d4a5b"          # 用户气泡底色
    user_fg: str = "#eaf6fb"          # 用户气泡前景
    code_bg: str = "#12161c"          # 代码块底色
    code_fg: str = "#d8e6ee"          # 代码块前景（高亮回退色）
    input_bg: str = "#2a2f38"         # 输入框底色
    body_font: tuple = ("Microsoft YaHei UI", 9)
    small_font: tuple = ("Microsoft YaHei UI", 8)
    code_font: tuple = ("Consolas", 9)
    # ---- 富文本升级新增字段 ----
    accent_fg: str = "#111111"        # 强调色底上的文字（发送按钮）
    btn_bg: str = "#3a4048"           # 普通按钮底色
    h1_fg: str = "#4fc3f7"            # 一级标题
    h2_fg: str = "#b39ddb"            # 二级标题
    marker_fg: str = "#ffb74d"        # 列表标记
    link_fg: str = "#64b5f6"          # 链接
    inline_code_bg: str = "#2b323d"   # 行内代码底色（胶囊感）
    inline_code_fg: str = "#f5b8c4"   # 行内代码前景
    quote_bar: str = "#4fc3f7"        # 引用块左边线字符
    quote_bg: str = "#232935"         # 引用块底色
    codebar_bg: str = "#1c222b"       # 代码块工具栏底色
    table_head_fg: str = "#4fc3f7"    # 表头前景
    table_rule_fg: str = "#3a4351"    # 表格分隔线
    name_fg: str = "#4fc3f7"          # 消息名字头
    code_style: str = "monokai"       # Pygments 高亮风格名
    table_font: tuple = ("NSimSun", 9)  # 表格等宽字体（缺失时运行时降级）


DARK_THEME = ChatTheme()

LIGHT_THEME = ChatTheme(
    bg="#f5f6f8",
    card="#ffffff",
    border="#e4e7ec",
    fg="#1f2329",
    accent="#2f6ffb",
    gray="#6b7280",
    error="#d93025",
    user_bg="#dbeafe",
    user_fg="#1e3a8a",
    code_bg="#eceef2",
    code_fg="#24292e",
    input_bg="#ffffff",
    accent_fg="#ffffff",
    btn_bg="#eceef2",
    h1_fg="#2f6ffb",
    h2_fg="#7c3aed",
    marker_fg="#d97706",
    link_fg="#2563eb",
    inline_code_bg="#eef0f4",
    inline_code_fg="#b5443c",
    quote_bar="#2f6ffb",
    quote_bg="#f3f4f7",
    codebar_bg="#e4e7ec",
    table_head_fg="#2f6ffb",
    table_rule_fg="#d5d9e0",
    name_fg="#2f6ffb",
    code_style="friendly",
    table_font=("NSimSun", 9),
)

_THEMES = {"dark": DARK_THEME, "light": LIGHT_THEME}


def normalize_theme_name(value) -> str:
    """把任意配置值规范成 "dark" / "light"；非法一律回退暗色。"""
    if isinstance(value, str) and value.strip().lower() == "light":
        return "light"
    return "dark"


def get_palette(name) -> ChatTheme:
    """按主题名返回调色板；未知名字回退暗色。"""
    return _THEMES[normalize_theme_name(name)]


def load_theme_name(cfg) -> str:
    """从配置 dict 里读 chat_theme 字段并规范化。"""
    if not isinstance(cfg, dict):
        return "dark"
    return normalize_theme_name(cfg.get("chat_theme"))
