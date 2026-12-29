# -*- coding: utf-8 -*-
"""确认面板的 PowerShell 经典蓝底配色与等宽字体常量（纯常量，不 import tkinter）。

设计目标：
- 独立于 settings_theme（设置窗口的深灰配色），只服务桌宠旁确认面板与其内容体；
- 纯常量模块，不依赖 tkinter / Pillow / work_timer，可在无 GUI 环境离线导入；
- 颜色统一为 #rrggbb 小写十六进制，字体族统一为 Consolas（Windows 自带，中文由 Tk 回退）。
"""

from __future__ import annotations

# ---- 配色（Windows PowerShell 经典蓝底控制台）----
BG = "#012456"            # 控制台主体背景（经典 PowerShell 蓝）
TITLE_BG = "#ffffff"      # 顶部标题条背景（经典白色标题栏）
TITLE_FG = "#1a1a1a"      # 标题条文字 / 窗口控制按钮
TITLE_HOVER = "#e5e5e5"   # 最小化 / 最大化按钮悬停
TITLE_CLOSE_HOVER = "#e81123"  # 关闭按钮悬停（红底白字）
FG = "#f2f2f2"            # 控制台正文文字
MUTED = "#9db5cc"         # 次要信息（队列 / 项目 / 页脚）
BORDER = "#3c6e9f"        # 窗口描边、输入区边框
INPUT_BG = "#001b3f"      # 详情 / 计划正文背景（比主体略深）
ACCENT = "#7fd6ff"        # 强调色（工具名 / 问题 header / 提示符）
HOVER = "#0b3a78"         # 按钮 / 选项悬停背景
SELECT_BG = "#0b3a78"     # 文本选区 / 单复选框选中底色
BTN_BG = BG               # 次级按钮背景
PRIMARY_BG = "#f2f2f2"    # 主按钮：反选白底
PRIMARY_FG = "#012456"    # 主按钮文字：深蓝
PRIMARY_HOVER = "#d7e3f2" # 主按钮悬停
DANGER = "#ff9e9e"        # 危险按钮文字（拒绝）
DANGER_BORDER = "#b05a66" # 危险按钮描边
ERROR = "#ff8a80"         # 错误提示文字
DISABLED = "#6c86a3"      # 禁用按钮 / 控件文字
# 滚动条配色（tk.Scrollbar）
SCROLL_BG = "#0b3a78"
SCROLL_TROUGH = "#012456"
SCROLL_ACTIVE = "#7fd6ff"

# ---- 字体（等宽 Consolas）----
FONT_FAMILY = "Consolas"
FONT_TITLE = (FONT_FAMILY, 10, "bold")
FONT_PROMPT = (FONT_FAMILY, 10, "bold")
FONT_HEADER = (FONT_FAMILY, 9, "bold")
FONT_BODY = (FONT_FAMILY, 10)
FONT_SMALL = (FONT_FAMILY, 9)
FONT_BTN = (FONT_FAMILY, 9)
FONT_BTN_BOLD = (FONT_FAMILY, 9, "bold")

__all__ = [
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