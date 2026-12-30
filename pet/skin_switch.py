# -*- coding: utf-8 -*-
"""skin_switch.py —— 桌宠切皮肤：后台加载 + 原地换皮（不 import tkinter）

职责：
    SkinSwitcher：后台线程加载皮肤（latest-wins，过期请求跳过加载）
    -> classify_switch_result：异常 / 空皮肤 / 非兜底退化成鱼都判失败
    -> swap_pet_skin：复用 BigFishPet._apply_display_skin 原地换皮，
       同时重置缩放、动画、AI/心智令牌与聊天窗
    -> SkinSwitchSession：桌宠未开时同步加载并打开（旧行为）；
       桌宠已开时异步加载、原地换皮、写配置并刷新主窗

操作 app / pet 的鸭子类型接口，不依赖 tkinter，可在无 GUI 环境离线单测。
"""

from __future__ import annotations

import queue
import threading
from datetime import datetime
from typing import Any, Callable

import pet.pet_zoom as pet_zoom  # 缩放档位换算（纯标准库）

POLL_MS = 50          # 后台加载结果轮询间隔（毫秒）
CANCEL_TEXT = "已取消"  # 被新请求覆盖时回调给旧请求的提示


# ---------------------------------------------------------------- 加载器
def prepare_skin(skin: Any, path: str | None) -> Any:
    """给已安装的平铺皮肤追加程序化动作；不适用或失败时原样返回。"""
    try:
        import pet.proc_frames as proc_frames
        return proc_frames.prepare(skin, path or "")
    except Exception:
        return skin


def _default_loader(path: str, zoom: float):
    """默认加载器：严格加载，失败抛 SkinError（不静默回退鱼）。"""
    import pet.pet_skin as pet_skin
    return prepare_skin(pet_skin.load_strict(path, zoom=zoom), path)


class SkinSwitcher:
    """后台加载皮肤（latest-wins）：新请求会让旧请求的结果作废。"""

    def __init__(self, loader: Callable[[str, float], Any] | None = None):
        self._loader = loader or _default_loader
        self._lock = threading.Lock()
        self._token = 0
        self._results: queue.Queue = queue.Queue()

    def current_token(self) -> int:
        """当前有效请求的 token（被 cancel 或新请求覆盖后递增）。"""
        with self._lock:
            return self._token

    def request(self, path: str, zoom: float) -> int:
        """发起加载；返回本次请求的 token（旧 token 的结果会被丢弃）。"""
        with self._lock:
            self._token += 1
            token = self._token
        threading.Thread(target=self._work, args=(token, path, zoom),
                         daemon=True).start()
        return token

    def _work(self, token: int, path: str, zoom: float) -> None:
        if token != self.current_token():
            return                      # 启动前已过期：跳过加载
        try:
            skin = self._loader(path, zoom)
        except Exception as exc:  # noqa: BLE001 - 原样交给主线程处理
            self._results.put((token, path, None, exc))
        else:
            self._results.put((token, path, skin, None))

    def poll(self):
        """取出当前 token 的结果 (token, path, skin, exc)；没有则返回 None。"""
        found = None
        while True:
            try:
                item = self._results.get_nowait()
            except queue.Empty:
                break
            if item[0] == self.current_token():
                found = item
        return found

    def cancel(self) -> None:
        """作废进行中的请求并清空结果队列（可重复调用）。"""
        with self._lock:
            self._token += 1
        while True:
            try:
                self._results.get_nowait()
            except queue.Empty:
                break


# ---------------------------------------------------------------- 纯函数
def classify_switch_result(skin: Any, exc: BaseException | None,
                           old_degraded: bool = False) -> str:
    """结果分类：异常 / 空皮肤 / 原本非兜底却退化成鱼 -> 'failed'，否则 'ok'。"""
    if exc is not None or skin is None:
        return "failed"
    if getattr(skin, "degraded", False) and not old_degraded:
        return "failed"
    return "ok"


def initial_frame_key(skin: Any) -> str:
    """新皮肤的首帧：待机首帧 -> idle_t1_b0 -> idle_t0_b0（同 BigFishPet）。"""
    idle_keys = tuple(getattr(skin, "idle_keys", ()) or ())
    frames = getattr(skin, "frames", {}) or {}
    if idle_keys and idle_keys[0] in frames:
        return idle_keys[0]
    if "idle_t1_b0" in frames:
        return "idle_t1_b0"
    return "idle_t0_b0"


def _cancel_zoom_timers(pet: Any) -> None:
    """取消缩放预览/终结/轮询定时器并重置缩放状态。"""
    for attr in ("_zoom_preview_after", "_zoom_final_after",
                 "_zoom_poll_after"):
        aid = getattr(pet, attr, None)
        if aid is not None:
            try:
                pet.after_cancel(aid)
            except Exception:
                pass
            setattr(pet, attr, None)
    pet._zoom_token = int(getattr(pet, "_zoom_token", 0)) + 1
    pet._zoom_busy = False
    pet._zoom_dirty = False
    pet._zoom_wheel_residual = 0
    pending = getattr(pet, "_zoom_pending", None)
    if pending is not None:
        pending.clear()
    gesture = getattr(pet, "_zoom_gesture", None)
    if gesture is not None:
        gesture.reset()
    results = getattr(pet, "_zoom_results", None)
    if results is not None:
        while True:
            try:
                results.get_nowait()
            except Exception:
                break


def _reset_pet_runtime(pet: Any) -> None:
    """停动画/表情、作废 AI 与心智生成、关闭聊天窗（同 destroy 的行为）。"""
    pet._anim_token = int(getattr(pet, "_anim_token", 0)) + 1
    pet._expression_token = int(getattr(pet, "_expression_token", 0)) + 1
    pet._anim = "idle"
    pet._active_action = None
    pet._expression = "neutral"
    pet._bob_y = 0
    pet._jump_y = 0
    pet._ai_gen_token = int(getattr(pet, "_ai_gen_token", 0)) + 1
    pet._mind_gen_token = int(getattr(pet, "_mind_gen_token", 0)) + 1
    pet._ai_generating = False
    pet._heartbeat_pending = False
    pet._pool_generating = False
    dlg = getattr(pet, "_chat_dialog", None)
    if dlg is not None:
        try:
            dlg.destroy()
        except Exception:
            pass
        pet._chat_dialog = None


def _trim_skin_cache(skin: Any) -> None:
    """新皮肤成功生效后，按指纹裁剪全局皮肤缓存里的旧皮肤/更高档位。"""
    try:
        import pet.pet_skin as pet_skin
        pct = pet_zoom.zoom_to_percent(
            float(getattr(skin, "zoom", 1.0) or 1.0))
        pet_skin.trim_skin_cache(getattr(skin, "cache_key", None),
                                 max_percent=pct)
    except Exception:
        pass


def swap_pet_skin(pet: Any, skin: Any) -> bool:
    """把已打开的桌宠原地换成新皮肤；桌宠已关闭或窗口失效返回 False。"""
    if getattr(pet, "_closed", True):
        return False
    try:
        pet._save_mind_if_due(datetime.now(), force=True)
    except Exception:
        pass
    _cancel_zoom_timers(pet)
    _reset_pet_runtime(pet)
    first = initial_frame_key(skin)
    pet._frame_base = first
    pet._frame_key = None
    pet._apply_display_skin(skin, final=True)
    if getattr(pet, "skin", None) is not skin:
        return False
    pet._tick_count = 0 if getattr(skin, "idle_keys", ()) else 2
    pet._zoom_base_skin = skin
    ctl = getattr(pet, "_zoom_preview_cache", None)
    if ctl is not None and hasattr(ctl, "reset"):
        ctl.reset(skin)
    pct = pet_zoom.zoom_to_percent(float(getattr(skin, "zoom", 1.0) or 1.0))
    pet._zoom_pct = pct
    pet._zoom_target_pct = pct
    pet._zoom_final_pct = pct
    pet._zoom_preview_pct = pct
    _trim_skin_cache(skin)
    return True


# ---------------------------------------------------------------- 会话
class SkinSwitchSession:
    """app.apply_skin(name, on_done) 的实现：同步（桌宠未开）或异步（已开）。"""

    def __init__(self, app: Any, *, save_config: Callable[[dict], bool],
                 warn: Callable[[str], None],
                 loader: Callable[[str, float], Any] | None = None):
        self.app = app
        self._save_config = save_config
        self._warn = warn
        self._switcher = SkinSwitcher(loader=loader)
        self._pending: dict[str, Any] | None = None

    def apply(self, name: str, on_done: Callable | None = None) -> bool:
        """切换皮肤；桌宠已开时立即返回 True，完成后调用 on_done(ok, err)。"""
        from pet.pet_skin import find_skin_dir, resolve_skin_dir
        path = resolve_skin_dir(name) if name else find_skin_dir()
        if not path:
            msg = f"未找到桌宠素材：{name or 'assets/girl'}"
            self._warn(msg)
            self._finish(on_done, False, msg)
            return False
        try:
            self.app._upgrade_skin_if_needed(path)
        except Exception:
            pass
        pct = pet_zoom.normalize_percent(self.app.cfg.get("pet_scale"))
        zoom = pet_zoom.percent_to_zoom(pct)
        pet = getattr(self.app, "pet", None)
        if pet is not None and not getattr(pet, "_closed", False):
            return self._apply_async(pet, name, path, zoom, on_done)
        return self._apply_sync(name, path, zoom, on_done)

    def cancel(self) -> None:
        """取消进行中的异步切换（旧 on_done 收到 (False, '已取消')）。"""
        state = self._pending
        if state is None:
            return
        self._pending = None
        self._cancel_after(state)
        self._switcher.cancel()
        self._finish(state["on_done"], False, CANCEL_TEXT)

    # ---- 同步路径（桌宠未打开，保持旧行为） ----
    def _apply_sync(self, name: str, path: str, zoom: float,
                    on_done: Callable | None) -> bool:
        from pet.pet_skin import load_skin_cached
        try:
            skin = load_skin_cached(path, zoom=zoom)
            skin = prepare_skin(skin, path)
        except Exception as exc:
            self._warn(f"桌宠素材无法使用：\n{exc}")
            self._finish(on_done, False, str(exc))
            return False
        saved = self._write_cfg(name)
        self.app.pet_skin = skin
        self.app._icon_kind = None
        self.app._icon_photo = None
        try:
            self.app.toggle_pet(preloaded=skin)
        except Exception as exc:
            self._finish(on_done, False, str(exc))
            return False
        _trim_skin_cache(skin)
        if not saved:
            self._warn("配置写入失败，本次切换仅在本次运行有效。")
        self._finish(on_done, True, "")
        return True

    # ---- 异步路径（桌宠已打开，原地换皮） ----
    def _apply_async(self, pet: Any, name: str, path: str, zoom: float,
                     on_done: Callable | None) -> bool:
        self.cancel()
        token = self._switcher.request(path, zoom)
        old_skin = getattr(pet, "skin", None)
        state = {
            "pet": pet, "name": name, "token": token, "on_done": on_done,
            "after": None, "old_degraded": bool(
                getattr(old_skin, "degraded", False)),
        }
        self._pending = state
        try:
            state["after"] = self.app.root.after(POLL_MS, self._poll)
        except Exception:
            self._pending = None
            self._switcher.cancel()
            self._finish(on_done, False, "界面已关闭")
            return False
        return True

    def _poll(self) -> None:
        state = self._pending
        if state is None:
            return
        state["after"] = None
        result = self._switcher.poll()
        if result is None or result[0] != state["token"]:
            try:
                state["after"] = self.app.root.after(POLL_MS, self._poll)
            except Exception:
                self._pending = None
                self._finish(state["on_done"], False, "界面已关闭")
            return
        self._pending = None
        _token, _path, skin, exc = result
        self._complete(state, skin, exc)

    def _complete(self, state: dict, skin: Any,
                  exc: BaseException | None) -> None:
        on_done = state["on_done"]
        if classify_switch_result(skin, exc, state["old_degraded"]) != "ok":
            err = str(exc) if exc is not None else "皮肤加载失败"
            self._warn(f"桌宠素材无法使用：\n{err}")
            self._finish(on_done, False, err)
            return
        pet = state["pet"]
        live = (getattr(self.app, "pet", None) is pet
                and not getattr(pet, "_closed", False))
        if live:
            live = swap_pet_skin(pet, skin)
        saved = self._write_cfg(state["name"])
        self.app.pet_skin = skin
        self.app._icon_kind = None
        self.app._icon_photo = None
        _trim_skin_cache(skin)
        if live:
            try:
                pet._init_ai_state()
                pet._init_mind_state()
            except Exception:
                pass
        try:
            self.app._update_pet_btn()
            self.app._refresh()
        except Exception:
            pass
        if not saved:
            self._warn("配置写入失败，本次切换仅在本次运行有效。")
        self._finish(on_done, True, "")

    # ---- 小工具 ----
    def _write_cfg(self, name: str) -> bool:
        self.app.cfg["pet_skin"] = name or ""
        try:
            return bool(self._save_config(self.app.cfg))
        except Exception:
            return False

    def _cancel_after(self, state: dict) -> None:
        aid = state.get("after")
        if aid is not None:
            try:
                self.app.root.after_cancel(aid)
            except Exception:
                pass
            state["after"] = None

    @staticmethod
    def _finish(on_done: Callable | None, ok: bool, err: str) -> None:
        if on_done is None:
            return
        try:
            on_done(ok, err)
        except Exception:
            pass


__all__ = [
    "POLL_MS", "SkinSwitcher", "classify_switch_result", "initial_frame_key",
    "prepare_skin", "swap_pet_skin", "SkinSwitchSession",
]
