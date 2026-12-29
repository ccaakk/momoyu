# -*- coding: utf-8 -*-
"""core/app_paths.py —— 应用根目录与资源目录解析。

职责：
    app_dir：冻结态取 exe 所在目录，脚本态取仓库根目录（core 的上一级目录）
    resource_dir：冻结态优先 _MEIPASS，脚本态与 app_dir 相同
纯标准库，不依赖 tkinter / Pillow / work_timer，可离线单测。
"""

from __future__ import annotations

import os
import sys


def app_dir() -> str:
    """应用根目录：exe 模式取 exe 目录，脚本模式取仓库根目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_dir() -> str:
    """打包内置资源目录：冻结态优先 _MEIPASS，否则回退应用根目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", app_dir())
    return app_dir()