# -*- coding: utf-8 -*-
"""momoyu-standards 规模与依赖检查：文件/函数行数、冻结文件增长、纯逻辑模块误依赖 Tk。

用法：
    python .claude/skills/momoyu-standards/scripts/check_sizes.py [路径...]

不传路径时检查当前目录（应在仓库根目录运行）。只读，不修改任何文件。
退出码：0 = 没有必须修的问题，1 = 有问题。
"""

from __future__ import annotations

import ast
import os
import sys

MAX_FILE_LINES = 800
MAX_FUNC_LINES = 80

# 已超过 800 行的冻结文件及其基线行数：只允许修 bug，不得继续增长。
FROZEN_BASELINES = {
    "work_timer.py": 5337,
    "pet_ai.py": 2228,
    "pet_mind.py": 1101,
    "pet_skin.py": 1047,
    "chat_view.py": 980,
    "petdex.py": 817,
}

# 纯逻辑模块：不得 import tkinter，也不得反向 import work_timer。
PURE_LOGIC_MODULES = {
    "app_paths.py",
    "pet_zoom.py",
    "rig_model.py",
    "stream_pacing.py",
    "pet_mind.py",
    "markdown_lite.py",
    "chat_theme.py",
    "code_highlight.py",
    "pet_ai.py",
    "app_update.py",
    "fitting_room_client.py",
    "fitting_room_meta.py",
    "atlas_model.py",
    "skin_switch.py",
    "pet_open.py",
    "pet_physics.py",
    "pet_motion.py",
    "pet_state.py",
    "agent_state.py",
    "agent_alert.py",
    "agent_sessions.py",
    "agent_permission.py",
    "agent_confirm_layout.py",
    "agent_hooks.py",
    "agent_watch.py",
    "settings_save.py",
    "config_io.py",
    "crash_log.py",
    "single_instance.py",
    "window_layout.py",
    "taskbar_progress.py",
    "fitting_room_config.py",
    "fitting_room_stream.py",
    "fitting_room_tasks.py",
    "fitting_room_task_runner.py",
}

SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "build", "dist", "payload",
    "node_modules", ".idea", ".claude",
}


def iter_py_files(paths: list[str]) -> list[str]:
    """展开路径参数里的所有 .py 文件（跳过虚拟环境 / 构建产物目录）。"""
    found: list[str] = []
    for raw in paths:
        path = os.path.abspath(raw)
        if os.path.isfile(path):
            if path.endswith(".py"):
                found.append(path)
            continue
        for root, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                if name.endswith(".py"):
                    found.append(os.path.join(root, name))
    return found


def read_lines(path: str) -> list[str]:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read().splitlines()


def function_spans(tree: ast.AST) -> list[tuple[str, int, int]]:
    """返回 (限定名, 起始行, 行数)；嵌套函数也计入。"""
    spans: list[tuple[str, int, int]] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f"{prefix}{child.name}" if not prefix else f"{prefix}.{child.name}"
                end = getattr(child, "end_lineno", None) or child.lineno
                spans.append((qual, child.lineno, end - child.lineno + 1))
                visit(child, qual)
            elif isinstance(child, ast.ClassDef):
                qual = f"{prefix}.{child.name}" if prefix else child.name
                visit(child, qual)
            else:
                visit(child, prefix)

    visit(tree, "")
    return spans


def forbidden_imports(tree: ast.AST, filename: str) -> list[tuple[int, str]]:
    """纯逻辑模块里出现的 tkinter / 反向 work_timer 导入。"""
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        for name in names:
            root = name.split(".")[0]
            if root == "tkinter":
                hits.append((node.lineno, f"import {name}"))
            elif root == "work_timer" and filename != "work_timer.py":
                hits.append((node.lineno, f"import {name}"))
    return hits


def check(files: list[str]) -> tuple[list[str], list[str]]:
    """返回 (必须修的问题, 冻结文件信息)。"""
    issues: list[str] = []
    frozen_notes: list[str] = []
    for path in files:
        rel = os.path.relpath(path)
        base = os.path.basename(path)
        lines = read_lines(path)
        line_count = len(lines)

        frozen = base in FROZEN_BASELINES
        if frozen:
            baseline = FROZEN_BASELINES[base]
            delta = line_count - baseline
            if delta > 0:
                issues.append(
                    f"{rel}: 冻结文件增长 {delta} 行（{baseline} -> {line_count}），"
                    "新功能必须开新模块，只有修 bug 允许改动"
                )
            frozen_notes.append(f"{rel}: {line_count} 行（冻结基线 {baseline}）")
        elif line_count > MAX_FILE_LINES:
            issues.append(
                f"{rel}: {line_count} 行，超过 {MAX_FILE_LINES} 行上限，请拆分模块"
            )

        try:
            tree = ast.parse("\n".join(lines), filename=path)
        except SyntaxError as exc:
            issues.append(f"{rel}: 无法解析（{exc}）")
            continue

        if not frozen:
            for qual, start, span in function_spans(tree):
                if span > MAX_FUNC_LINES:
                    issues.append(
                        f"{rel}:{start} {qual} 共 {span} 行，超过 {MAX_FUNC_LINES} 行上限，请拆函数"
                    )

        if base in PURE_LOGIC_MODULES:
            for lineno, what in forbidden_imports(tree, base):
                issues.append(
                    f"{rel}:{lineno} 纯逻辑模块出现 `{what}`，应保持无 Tk / 无 work_timer 依赖"
                )

    return issues, frozen_notes


def main(argv: list[str]) -> int:
    paths = argv or ["."]
    files = iter_py_files(paths)
    issues, frozen_notes = check(files)

    print(f"检查 {len(files)} 个 .py 文件（文件 ≤ {MAX_FILE_LINES} 行，函数 ≤ {MAX_FUNC_LINES} 行）")
    if frozen_notes:
        print("\n[冻结文件] 只允许修 bug，不得继续增长：")
        for note in frozen_notes:
            print(f"  - {note}")
    if issues:
        print(f"\n[问题] 共 {len(issues)} 项：")
        for item in issues:
            print(f"  - {item}")
        return 1
    print("\n未发现超过阈值或违反模块边界的问题。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
