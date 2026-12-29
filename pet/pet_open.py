# -*- coding: utf-8 -*-
"""pet_open.py —— 打开桌宠：同步能开就同步，2.5D 皮肤未缓存时先占位后换皮。

职责：
    PetOpener.open：解析选中皮肤与缩放档
    -> skin_switch 刚加载好的 preloaded 皮肤直接复用（不重复加载）
    -> 普通 / 动作图集 / 已命中磁盘缓存的 rig 皮肤：同步加载并构造桌宠
    -> 未缓存的 rig 皮肤：立刻用占位大肥鱼打开，后台线程加载完成后
       原地换皮（swap_pet_skin），期间界面不冻结；加载失败回退降级鱼并提示

操作 app / pet 的鸭子类型接口（与 skin_switch 同风格），不 import tkinter /
work_timer；Pillow 相关模块（pet_skin / rig_pet）在函数内懒导入，可离线单测。
"""

from __future__ import annotations

from typing import Any, Callable

import pet.pet_zoom as pet_zoom       # 缩放档位换算（纯标准库）
import pet.skin_switch as skin_switch    # SkinSwitcher / swap_pet_skin（不依赖 Tk）

POLL_MS = 50                  # 后台加载结果轮询间隔（毫秒）
WARN_DELAY_MS = 150           # 降级提示延后弹出，避免盖住主窗刚刷新的内容
DEFAULT_REASON = "未找到 assets/girl 素材"
DEGRADED_TEXT = (
    "未找到可用的桌宠素材，已临时使用大肥鱼。\n"
    "原因：{reason}\n"
    "把图片放到程序目录 assets/girl/ 后重新打开桌宠即可切换。")
PILLOW_TEXT = (
    "桌宠需要 Pillow 才能渲染。\n"
    "请运行：py -3.11 -m pip install -r requirements.txt\n"
    "详情：{exc}")


class PetOpener:
    """FloatingWindow.toggle_pet 的实现：打开桌宠（必要时后台加载 + 原地换皮）。"""

    def __init__(self, app: Any, *, make_pet: Callable[[Any], Any],
                 warn: Callable[[str], None],
                 error: Callable[[str], None],
                 loader: Callable[[str, float], Any] | None = None):
        self.app = app
        self._make_pet = make_pet
        self._warn = warn
        self._error = error
        self._switcher = skin_switch.SkinSwitcher(loader=loader)
        self._pending: dict[str, Any] | None = None

    # ---- 入口 ----
    def open(self, preloaded: Any = None) -> bool:
        """打开桌宠；返回是否已显示（占位鱼也算已打开），失败弹错误提示。"""
        try:
            import pet.pet_skin as pet_skin
        except Exception as exc:  # 缺 Pillow 等
            return self._fail(exc)
        cfg = getattr(self.app, "cfg", {}) or {}
        pct = pet_zoom.normalize_percent(cfg.get("pet_scale"))
        zoom = pet_zoom.percent_to_zoom(pct)
        path = (pet_skin.resolve_skin_dir(cfg.get("pet_skin"))
                or pet_skin.find_skin_dir())
        if preloaded is not None and self._preloaded_ok(preloaded, path, zoom):
            return self._construct(preloaded)
        if not path:
            try:
                skin = pet_skin.load_or_fallback(None, zoom=zoom)
            except Exception as exc:
                return self._fail(exc)
            return self._construct(skin)
        try:
            self.app._upgrade_skin_if_needed(path)
        except Exception:
            pass
        manifest = self._read_manifest(path)
        if not self._needs_async(path, manifest, zoom):
            try:
                skin = pet_skin.load_or_fallback(path, zoom=zoom)
                skin = skin_switch.prepare_skin(skin, path)
            except Exception as exc:
                return self._fail(exc)
            return self._construct(skin)
        return self._open_async(path, zoom)

    # ---- 同步构造 / 失败 ----
    def _construct(self, skin: Any) -> bool:
        """同步路径：构造桌宠、写回 app、刷新界面、必要时提示降级。"""
        try:
            pet = self._make_pet(skin)
        except Exception as exc:
            return self._fail(exc)
        self.app.pet = pet
        self.app.pet_skin = skin
        self.app._icon_kind = None
        self.app._icon_photo = None
        self._safe_ui()
        self._warn_degraded(skin)
        return True

    def _fail(self, exc: BaseException) -> bool:
        """构造/加载彻底失败（通常是缺 Pillow）：清掉桌宠并弹错误提示。"""
        self.app.pet = None
        self._safe_ui()
        try:
            self._error(PILLOW_TEXT.format(exc=exc))
        except Exception:
            pass
        return False

    # ---- 异步路径（未缓存的 2.5D rig 皮肤） ----
    def _open_async(self, path: str, zoom: float) -> bool:
        """先用占位大肥鱼打开桌宠，后台加载 rig 皮肤完成后原地换皮。"""
        import pet.pet_skin as pet_skin
        try:
            fish = pet_skin._fish_skin(zoom)
            pet = self._make_pet(fish)
        except Exception as exc:
            return self._fail(exc)
        self.app.pet = pet
        self.app.pet_skin = fish
        self.app._icon_kind = None
        self.app._icon_photo = None
        self._safe_ui()
        token = self._switcher.request(path, zoom)
        state = {"pet": pet, "path": path, "zoom": zoom, "token": token,
                 "after": None}
        self._pending = state
        try:
            state["after"] = self.app.root.after(POLL_MS, self._poll)
        except Exception:
            self._pending = None
            self._switcher.cancel()
        return True

    def _poll(self) -> None:
        state = self._pending
        if state is None:
            return
        state["after"] = None
        pet = state["pet"]
        if (getattr(self.app, "pet", None) is not pet
                or getattr(pet, "_closed", False)):
            self._pending = None
            self._switcher.cancel()
            return
        result = self._switcher.poll()
        if result is None or result[0] != state["token"]:
            try:
                state["after"] = self.app.root.after(POLL_MS, self._poll)
            except Exception:
                self._pending = None
                self._switcher.cancel()
            return
        self._pending = None
        _token, _path, skin, exc = result
        self._complete(state, skin, exc)

    def _complete(self, state: dict, skin: Any,
                  exc: BaseException | None) -> None:
        """后台加载结束：校验选择未变后原地换皮；失败回退降级鱼并提示。"""
        import pet.pet_skin as pet_skin
        if not self._still_selected(state):
            return                      # 加载期间改了皮肤/缩放：丢弃结果
        if exc is not None or skin is None:
            try:
                skin = pet_skin._fish_skin(
                    state["zoom"], degraded=True,
                    warning=f"{state['path']}: {exc}")
            except Exception:
                return
        pet = state["pet"]
        if not skin_switch.swap_pet_skin(pet, skin):
            return
        self.app.pet_skin = skin
        self.app._icon_kind = None
        self.app._icon_photo = None
        try:
            pet._init_ai_state()
            pet._init_mind_state()
        except Exception:
            pass
        self._safe_ui()
        self._warn_degraded(skin)

    # ---- 判断与小工具 ----
    def _preloaded_ok(self, skin: Any, path: str | None,
                      zoom: float) -> bool:
        """preloaded 是否正好是当前选中皮肤 + 缩放档（skin_switch 刚加载的）。"""
        import pet.pet_skin as pet_skin
        if not path:
            return False
        try:
            if (pet_zoom.zoom_to_percent(getattr(skin, "zoom", 1.0))
                    != pet_zoom.zoom_to_percent(zoom)):
                return False
            fp = pet_skin._fingerprint(path, pet_skin._read_manifest(path))
            return getattr(skin, "cache_key", None) == fp
        except Exception:
            return False

    @staticmethod
    def _read_manifest(path: str) -> Any:
        try:
            import pet.pet_skin as pet_skin
            return pet_skin._read_manifest(path)
        except Exception:
            return None

    @staticmethod
    def _needs_async(path: str, manifest: Any, zoom: float) -> bool:
        """只有 2.5D rig 皮肤且磁盘缓存未备齐时才需要后台加载。"""
        if not isinstance(manifest, dict):
            return False
        render = manifest.get("render")
        if not isinstance(render, dict) or render.get("kind") != "rig":
            return False
        try:
            import pet.rig_pet as rig_pet
            return not rig_pet.cache_ready(path, manifest, zoom)
        except Exception:
            return False

    def _still_selected(self, state: dict) -> bool:
        """当前配置的选中皮肤与缩放档是否仍是发起加载时的那个。"""
        import pet.pet_skin as pet_skin
        cfg = getattr(self.app, "cfg", {}) or {}
        try:
            pct = pet_zoom.normalize_percent(cfg.get("pet_scale"))
            if pet_zoom.percent_to_zoom(pct) != state["zoom"]:
                return False
            cur = (pet_skin.resolve_skin_dir(cfg.get("pet_skin"))
                   or pet_skin.find_skin_dir())
            return cur == state["path"]
        except Exception:
            return False

    def _safe_ui(self) -> None:
        try:
            self.app._update_pet_btn()
            self.app._refresh()
        except Exception:
            pass

    def _warn_degraded(self, skin: Any) -> None:
        """降级鱼只提示一次（_skin_warned），延后 150ms 弹出。"""
        if not getattr(skin, "degraded", False):
            return
        if getattr(self.app, "_skin_warned", False):
            return
        self.app._skin_warned = True
        reason = getattr(skin, "warning", "") or DEFAULT_REASON
        text = DEGRADED_TEXT.format(reason=reason)

        def show() -> None:
            try:
                self._warn(text)
            except Exception:
                pass

        try:
            self.app.root.after(WARN_DELAY_MS, show)
        except Exception:
            pass


__all__ = [
    "POLL_MS", "WARN_DELAY_MS", "DEFAULT_REASON", "DEGRADED_TEXT",
    "PILLOW_TEXT", "PetOpener",
]
