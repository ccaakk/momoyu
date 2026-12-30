---
name: momoyu-standards
description: momoyu 仓库（WorkTimer 摸鱼计时 + AI 桌宠，Python/Tk 桌面应用 + bin/scripts 的 Node 脚本）的编码规范与审查清单：模块划分、纯逻辑与 Tk 分离、文件与函数行数上限（文件 ≤ 800 行、函数 ≤ 80 行）、冻结的超大文件名单、文件头结构、命名/注释/测试/配置/版本同步要求。只要在 momoyu 仓库里新增功能、修改代码、重构、拆分模块、写测试或新建 Python/JS 文件，都必须先读它并按规范编写；用户说“检查代码 / 审查一下 / code review / 对照规范检查 / 这个文件符不符合规范 / 有没有超标”时也用它，先跑 scripts/check_sizes.py 拿到客观数据，再逐条输出问题清单。
---

# momoyu 编码规范

本规范从 momoyu 现有代码里归纳而来（`pet/pet_zoom.py`、`pet/rig_model.py`、`chat/stream_pacing.py` 等近期拆分出的模块是范本）。
目标是让仓库不再继续长出 `work_timer.py` 这样的巨型文件，并保证纯逻辑模块能在无 GUI 环境下离线单测。

本规范有两种用法：

- **编写模式**：在 momoyu 仓库里写/改代码时，按下面的条款写；不确定风格时去对照范本文件。
- **审查模式**：用户要求检查/审查代码时，执行文末「审查模式」流程。

## 一、模块划分与规模

Python 模块按领域放在根目录的 6 个包中：`agent/`、`pet/`、`chat/`、`fitting_room/`、
`settings/`、`core/`；入口 `work_timer.py` 与版本 `version.py` 留在根目录，测试平铺在
`tests/`。包内保留原模块文件名；每个包的 `__init__.py` 只写 docstring，不导入子模块。
跨模块导入写完整包路径并保留模块别名：`import agent.agent_watch as agent_watch`、
`from pet.pet_skin import ...`；不建顶层兼容壳文件。

### 1.1 行数上限

| 粒度 | 上限 | 说明 |
| --- | --- | --- |
| 单文件 | 800 行 | 超过就按职责拆成新模块 |
| 单函数/方法 | 80 行 | 超过就拆出辅助函数，辅助函数以 `_` 开头 |
| 单类 | 300 行 | 超过就把非 UI 逻辑抽成纯逻辑模块 |

行数是信号而不是目的：如果为了凑行数把职责混在一起，反而更糟。拆分的标准是「一个模块只负责一件事」。

### 1.2 冻结名单（已超标的旧文件）

以下文件已超过 800 行，**冻结**：不允许再往里面加新功能、新类、新对话框；新功能必须开新模块。
只有修 bug 允许改动，且优先把改动涉及的部分抽成新模块。

| 文件 | 现状（2026-12-29） |
| --- | --- |
| `work_timer.py` | 5337 行 |
| `pet/pet_ai.py` | 2228 行 |
| `pet/pet_mind.py` | 1101 行 |
| `pet/pet_skin.py` | 1045 行 |
| `chat/chat_view.py` | 980 行 |
| `pet/petdex.py` | 817 行 |

`work_timer.py` 里新增的入口/编排逻辑，要么调用新模块，要么新建 `*_dialog.py` / `*_view.py`。

### 1.3 纯逻辑模块与 Tk 分离

纯逻辑模块**不得 `import tkinter`**，也不得反向 `import work_timer`。依赖方向是单向的：

```
work_timer.py / *_dialog.py / *_view.py   （UI / 编排）
        │  import
        ▼
纯逻辑模块（无 Tk，可离线单测）
```

当前的纯逻辑模块：`pet/pet_zoom.py`、`pet/rig_model.py`、`chat/stream_pacing.py`、
`pet/pet_mind.py`、`chat/markdown_lite.py`、`chat/chat_theme.py`、`chat/code_highlight.py`、
`pet/pet_ai.py`、`core/app_update.py`、`fitting_room/fitting_room_client.py`、
`fitting_room/fitting_room_meta.py`、`pet/atlas_model.py`、`pet/skin_switch.py`、
`pet/pet_open.py`、`pet/pet_physics.py`、`pet/pet_motion.py`、`pet/pet_state.py`、
`agent/agent_state.py`、`agent/agent_alert.py`、`agent/agent_sessions.py`、
`agent/agent_permission.py`、`agent/agent_confirm_layout.py`、`agent/agent_hooks.py`、
`agent/agent_watch.py`、`settings/settings_save.py`、`core/config_io.py`、`core/crash_log.py`、
`core/single_instance.py`、`core/app_paths.py`、`core/window_layout.py`。

- 新功能只要包含「能算出来、不依赖窗口」的部分，就先把这部分放进纯逻辑模块，再在 UI 层调用它。
- 模块 docstring 要写明「不依赖 tkinter / Pillow，可离线单测」之类的边界声明。
- Pillow / Pygments 只在渲染、高亮、图像相关模块里使用（`pet/rig_render.py`、`pet/rig_pet.py`、
  `pet/rig_cache.py`、`pet/zoom_preview.py`、`pet/pet_icon.py`、`pet/fish_art.py`、
  `chat/code_highlight.py`、`pet/pet_skin.py` 等）；可选依赖缺失必须降级而不是崩溃
  （缺 Pygments 回退纯文本、坏 rig 数据回退大肥鱼）。
- 联网模块（`core/app_update.py`、`fitting_room/fitting_room_client.py`、`pet/pet_ai.py`）
  只在用户操作时发请求，import 时不得有 IO / 网络副作用。

### 1.4 文件命名与职责

- UI 对话框/窗口：`*_dialog.py`、`*_view.py`（如 `fitting_room/fitting_room_dialog.py`、
  `chat/chat_view.py`）。
- 纯逻辑：按领域命名（`pet/pet_zoom.py`、`pet/rig_model.py`、`pet/pet_mind.py`、
  `chat/stream_pacing.py`）。
- 测试：`tests/test_<模块名>.py`。
- 入口脚本：`bin/momoyu.js`（CommonJS）、`scripts/*.mjs`（ESM）。

## 二、文件内部结构

新 Python 文件按以下顺序组织，与 `pet/pet_zoom.py` / `pet/rig_model.py` 一致：

1. `# -*- coding: utf-8 -*-`
2. 模块 docstring：职责列表、设计目标、是否依赖 Tk / 是否可离线单测
3. `from __future__ import annotations`
4. import 分组：标准库 → 第三方 → 本地模块（本地模块后加中文行内注释说明用途）
5. 全大写常量区（带中文行内注释）
6. 函数
7. 类
8. `if __name__ == "__main__":`（仅在需要直接运行的脚本里）

大文件内部（如 `work_timer.py`）用 `# ---------------------------------------------------------------- 分节标题`
分节，沿用现有格式。新文件如果有 3 个以上互不相关的职责，直接拆文件，不要靠分节硬撑。

- 公共函数/类必须有中文 docstring，写清职责和边界条件（非法输入、空值、超长等）。
- 私有辅助函数以 `_` 开头。
- 命名：函数/变量 `snake_case`、类 `PascalCase`、常量 `UPPER_SNAKE_CASE`。
- 新代码带类型注解（参照 `pet/pet_zoom.py` 的 `def normalize_percent(value) -> int:`）。
- 注释与文档串一律用中文。

## 三、编写建议

- **配置**：读写统一走 `work_timer.load_config / save_config`。新配置项要加进 `DEFAULT_CONFIG`，
  读取时做类型/范围归一化（参照 `pet.pet_zoom.normalize_percent` 与 `tests/test_pet_zoom.py` 的用例）。
- **外部输入**（配置、网络、文件）一律做类型/范围校验并给默认值，不裸 `int()` / `float()`；
  非法值返回默认值而不是抛异常。
- **异常不吞**：降级路径要留下默认值或 warning，不静默改变行为；`except` 里至少 `except Exception` 并记录。
- **测试**：`tests/test_<模块名>.py`，`unittest` + `unittest.mock`，文件末尾
  `if __name__ == "__main__": unittest.main()`；纯逻辑模块必须能在无 GUI 环境离线跑通。
  新功能至少覆盖正常路径 + 非法输入回退。
- **Node 侧**：`bin/momoyu.js` 保持 CommonJS + `'use strict'`；`scripts/*.mjs` 保持 ESM，不混用。
- **文档与版本**：用户可见行为变更同步更新 `README.md`；发版时 `version.py` 的 `APP_VERSION`
  与 `package.json` 的 `version` 保持一致（`scripts/prepare-payload.mjs` 会校验）。

## 四、审查模式

用户说“检查代码 / 审查一下 / code review / 对照规范检查 / 符不符合规范”时执行：

1. **先跑客观检查**（只读）：
   ```bash
   python .claude/skills/momoyu-standards/scripts/check_sizes.py .
   ```
   只看用户指定的文件时，把 `.` 换成那些路径。脚本报告：超过 800 行的非冻结文件、
   冻结文件相对基线的增长、超过 80 行的函数、纯逻辑模块里的 `tkinter` / `work_timer` 导入。
   整仓运行会报出下列**存量**问题（2026-12-29 记录，非本次改动引入）：`tests/test_pet_ai.py`
   超 800 行，`pet/rig_model.py:249 validate_rig` 超过 80 行。
   审查时只把与本次改动相关的项算作问题，存量项标注“存量”。
2. **再按条款人工检查** 用户指定的文件（或本次改动），重点看脚本查不出来的部分：
   文件头结构、docstring、命名、配置归一化、异常处理、测试覆盖、README/版本同步。
3. **输出问题清单**，用表格，按「必须修 / 建议」分级：

   | 级别 | 文件:行 | 违反条款 | 问题 | 修复建议 |
   | --- | --- | --- | --- | --- |

   - **必须修**：行数超限、冻结文件增长、纯逻辑模块依赖 Tk、import 副作用、吞异常、
     外部输入未校验、缺测试。
   - **建议**：命名、注释、结构顺序等风格问题，以及纯属偏好分歧的点。
4. **不要直接改代码**，除非用户明确要求修复；没有问题时直接说明“未发现问题”并列出检查了哪些条款。

## 五、写代码前的快速自检

- 新代码放进哪个文件？该文件是否在冻结名单里？在 → 换新模块。
- 新模块是否依赖 Tk / Pillow？能拆出纯逻辑部分吗？
- 有没有 import 时 IO / 网络？
- 配置项进 `DEFAULT_CONFIG` 了吗？非法值怎么回退？
- 写测试了吗？能在无 GUI 下跑通吗？
- README / 版本号要跟着改吗？
