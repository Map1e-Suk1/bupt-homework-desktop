from __future__ import annotations

import ctypes
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import webview

from app.config_store import DataStore
from app.monitor_service import MonitorService
from app.ucloud_client import parse_datetime
from app.ui_assets_server import UIAssetServer
from app.ui_theme import classify_deadline, get_palette
from app.version import APP_VERSION, is_newer_version
from app.windows_integration import open_in_firefox
from app.win32_window import (
    apply_dwm_chrome,
    attach_frameless_resize_subclass,
    attach_hidden_taskbar_owner,
    begin_native_drag,
    begin_native_resize,
    clamp_bounds_to_monitors,
    configure_webview_low_memory,
    enforce_no_taskbar_button,
    force_foreground,
    freeze_webview_layout,
    get_form_hwnd,
    get_monitor_work_rect,
    get_window_bounds,
    get_window_dpi_scale,
    resume_webview,
    set_form_backgrounds,
    set_window_bounds,
    suspend_webview,
    trim_process_working_set,
    unfreeze_webview_layout,
)


def format_due_clock(deadline_str: str) -> str:
    dt = parse_datetime(deadline_str)
    if dt is None:
        return deadline_str or "未设置"
    local_dt = dt.astimezone() if dt.tzinfo else dt
    return local_dt.strftime("%m-%d %H:%M")


def format_sync_clock(iso_str: str) -> str:
    if not iso_str:
        return "尚未刷新"
    try:
        dt = datetime.fromisoformat(iso_str)
        local_dt = dt.astimezone() if dt.tzinfo else dt
        return local_dt.strftime("%m-%d %H:%M")
    except Exception:
        return iso_str[:16]


def _format_short_error(err: str) -> str:
    low = (err or "").lower()
    if "401" in low or "unauthorized" in low or "expired" in low or "过期" in low:
        return "登录已过期，请在 Firefox 打开云邮续期"
    if "timeout" in low or "timed out" in low:
        return "同步超时，请检查网络连接"
    if "connection" in low or "resolve" in low or "network" in low:
        return "网络连接异常，稍后自动重试"
    if len(err) > 48:
        return err[:45] + "..."
    return err


def _format_file_size(size: int) -> str:
    value = float(max(0, int(size or 0)))
    if value < 1024:
        return f"{int(value)} B"
    value /= 1024.0
    if value < 1024:
        return f"{value:.1f} KB"
    value /= 1024.0
    if value < 1024:
        return f"{value:.1f} MB"
    value /= 1024.0
    return f"{value:.1f} GB"


def _build_submission_file_item(path: Path) -> dict[str, Any]:
    try:
        size = int(path.stat().st_size)
    except OSError:
        size = 0
    return {
        "path": str(path),
        "name": path.name,
        "size": size,
        "sizeText": _format_file_size(size),
    }


def extract_dropped_files(event: Any) -> tuple[list[dict[str, Any]], int]:
    """Parse pywebview DOM drop event into attachment payloads and skipped directory count."""
    if not isinstance(event, dict):
        return [], 0
    dt = event.get("dataTransfer")
    if not isinstance(dt, dict):
        return [], 0
    raw_files = dt.get("files")
    if not isinstance(raw_files, list):
        return [], 0

    files: list[dict[str, Any]] = []
    seen: set[str] = set()
    skipped_dirs = 0
    for item in raw_files:
        if not isinstance(item, dict):
            continue
        raw_path = str(item.get("pywebviewFullPath") or item.get("path") or "").strip()
        if not raw_path:
            continue
        p = Path(raw_path)
        if not p.exists():
            continue
        if p.is_dir():
            skipped_dirs += 1
            continue
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        files.append(_build_submission_file_item(p))
    return files, skipped_dirs


class _BoardJsApi:
    """JS-to-Python bridge for the WebView2 homework board.

    Keep all Python object references prefixed with '_' so pywebview does not inspect them.
    """

    def __init__(self, owner: TrayPopupWindow) -> None:
        self._owner = owner

    def start_drag(self) -> None:
        form = self._owner._form
        if form is not None:
            begin_native_drag(form)

    def start_resize(self, edge: str) -> None:
        form = self._owner._form
        if form is not None:
            begin_native_resize(form, str(edge or ""))

    def toggle_pin(self) -> None:
        self._owner.toggle_topmost()

    def minimize_board(self) -> None:
        self._owner.hide()

    def hide_board(self) -> None:
        self._owner.hide()

    def toggle_compact(self, bar_css_height: float | None = None) -> dict[str, Any]:
        return self._owner.toggle_compact(bar_css_height=bar_css_height)

    def request_close(self) -> dict[str, Any]:
        return self._owner.request_close()

    def confirm_close(self, action: str, remember: bool = False) -> dict[str, Any]:
        return self._owner.confirm_close(str(action or "tray"), bool(remember))

    def set_update_preference(self, enabled: bool) -> dict[str, Any]:
        return self._owner.set_update_preference(bool(enabled))

    def dismiss_update_banner(self, version: str) -> None:
        self._owner.dismiss_update_banner(str(version or ""))

    def open_ucloud(self) -> None:
        self._owner.on_open_ucloud()

    def open_url(self, url: str) -> dict[str, Any]:
        target = str(url or "").strip()
        if not (target.startswith("https://") or target.startswith("http://")):
            return {"ok": False, "error": "无效的跳转链接"}
        try:
            open_in_firefox(target)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def refresh_now(self) -> None:
        self._owner.service.refresh_now_async()

    def open_settings(self) -> None:
        self._owner.on_open_settings()

    def get_initial_state(self) -> dict[str, Any]:
        return self._owner.build_state_payload()

    def fetch_detail(self, aid: str) -> dict[str, Any]:
        return self._owner._fetch_detail_sync(str(aid))

    def open_local_file(self, path_str: str) -> dict[str, Any]:
        p = Path(str(path_str or ""))
        if not p.exists():
            return {"ok": False, "error": "文件不存在"}
        try:
            os.startfile(str(p))
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_resource(self, aid: str, idx: int) -> dict[str, Any]:
        return self._owner._open_resource_sync(str(aid), int(idx))

    def download_resource(self, aid: str, idx: int) -> dict[str, Any]:
        return self._owner._download_resource_sync(str(aid), int(idx))

    def pick_submission_files(self) -> dict[str, Any]:
        return self._owner._pick_submission_files_sync()

    def submit_assignment(self, aid: str, content: str, file_paths: list[str]) -> dict[str, Any]:
        try:
            paths = [Path(str(p)) for p in (file_paths or []) if str(p).strip()]
            return self._owner._submit_assignment_sync(str(aid), str(content or ""), paths)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def add_custom_todo(
        self,
        title: str,
        course: str = "",
        deadline: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        try:
            item = self._owner.service.add_custom_todo(
                title=str(title or ""),
                course=str(course or ""),
                deadline=str(deadline or ""),
                note=str(note or ""),
            )
            return {"ok": True, "item": item}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def update_custom_todo(
        self,
        todo_id: str,
        title: str,
        course: str = "",
        deadline: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        try:
            item = self._owner.service.update_custom_todo(
                str(todo_id or ""),
                title=str(title or ""),
                course=str(course or ""),
                deadline=str(deadline or ""),
                note=str(note or ""),
            )
            return {"ok": True, "item": item}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_custom_todo(self, todo_id: str) -> dict[str, Any]:
        try:
            removed = self._owner.service.delete_custom_todo(str(todo_id or ""))
            return {"ok": bool(removed)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


class TrayPopupWindow:
    """Edge WebView2 homework board floating window with native 200Hz DWM resize/drag."""

    DEFAULT_WIDTH = 424
    MIN_WIDTH = 360
    WIDTH = DEFAULT_WIDTH
    DEFAULT_HEIGHT = 560
    MIN_HEIGHT = 360
    COMPACT_HEIGHT = 48

    def __init__(
        self,
        store: DataStore,
        service: MonitorService,
        assets: UIAssetServer,
        *,
        on_open_settings: Callable[[], None],
        on_open_ucloud: Callable[[], None],
        on_quit: Callable[[], None] | None = None,
        ico_path: Path | None = None,
    ) -> None:
        self.store = store
        self.service = service
        self.assets = assets
        self.on_open_settings = on_open_settings
        self.on_open_ucloud = on_open_ucloud
        self.on_quit = on_quit
        self.ico_path = ico_path

        self.visible = False
        self.expanded_id: str | None = None
        self._compact = False
        self._compact_animating = False
        self._compact_anim_seq = 0
        self._compact_anim_lock = threading.Lock()
        self._dismissed_update_version = ""
        self._allow_close = False
        self._native_hooked = False
        self._drop_hooked = False
        self._loaded = False
        self._applied_theme_name: str | None = None
        self._form: Any = None
        self._suspend_lock = threading.Lock()
        self._suspend_timer: threading.Timer | None = None

        self._cur_w = int(getattr(self.store.config, "board_width", self.DEFAULT_WIDTH) or self.DEFAULT_WIDTH)
        self._cur_h = int(self.store.config.board_height or self.DEFAULT_HEIGHT)
        self._expanded_height = max(self.MIN_HEIGHT, self._cur_h)
        self._cur_x = int(self.store.config.board_x) if self.store.config.board_x is not None else 100
        self._cur_y = int(self.store.config.board_y) if self.store.config.board_y is not None else 100

        self._api = _BoardJsApi(self)
        self._win = webview.create_window(
            "BUPT作业看板",
            url=self.assets.url("board.html"),
            js_api=self._api,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            frameless=True,
            easy_drag=False,
            hidden=True,
        )
        self._win.events.loaded += self._on_loaded

    @property
    def form(self) -> Any:
        return self._form

    def _on_loaded(self) -> None:
        self._loaded = True
        self.ensure_native_setup()
        self._invoke_ui(lambda: configure_webview_low_memory(self._form))
        self._ensure_drop_setup()
        self.refresh_view(force_rebuild=True)
        if not self.visible:
            self._schedule_suspend()

    def _ensure_drop_setup(self) -> None:
        if self._drop_hooked:
            return
        try:
            from webview.dom import DOMEventHandler

            doc = self._win.dom.document
            doc.events.dragover += DOMEventHandler(lambda _e: None, prevent_default=True)
            doc.events.drop += DOMEventHandler(
                self._on_dom_drop,
                prevent_default=True,
            )
            self._drop_hooked = True
        except Exception:
            pass

    def _on_dom_drop(self, event: Any) -> None:
        files, skipped_dirs = extract_dropped_files(event)
        if not files and not skipped_dirs:
            return
        script = (
            "window.__BOARD__ && window.__BOARD__.addDroppedFiles("
            f"{json.dumps(files, ensure_ascii=False)}, {int(skipped_dirs)})"
        )
        self._eval_js_async(script)

    def ensure_native_setup(self) -> None:
        form = self._win.native
        if form is None:
            return
        self._form = form
        if self._native_hooked:
            return
        self._native_hooked = True

        def _init_on_ui() -> None:
            form.FormClosing += self._on_form_closing
            attach_hidden_taskbar_owner(form, ico_path=self.ico_path)
            attach_frameless_resize_subclass(
                form,
                min_w=self.MIN_WIDTH,
                min_h=self.MIN_HEIGHT,
                get_min_height=self._current_min_height,
                max_w_limit=1280,
                allow_resize=True,
                on_bounds_commit=self._on_bounds_commit,
            )
            self._restore_geometry_on_ui()
            self._apply_chrome_on_ui(force=True)

        self._invoke_ui(_init_on_ui, wait=True)

    def _invoke_ui(self, fn: Callable[[], None], *, wait: bool = False) -> None:
        form = self._form or self._win.native
        if form is None:
            return
        import System

        try:
            if form.InvokeRequired:
                if wait:
                    form.Invoke(System.Action(fn))
                else:
                    form.BeginInvoke(System.Action(fn))
            else:
                fn()
        except Exception:
            pass

    def _on_form_closing(self, _sender: Any, args: Any) -> None:
        import System.Windows.Forms as WinForms

        if not self._allow_close and args.CloseReason == WinForms.CloseReason.UserClosing:
            args.Cancel = True
            self.visible = False
            try:
                self._form.Hide()
            except Exception:
                pass
            self._schedule_suspend()

    def _cancel_suspend_timer(self) -> None:
        with self._suspend_lock:
            if self._suspend_timer is not None:
                self._suspend_timer.cancel()
                self._suspend_timer = None

    def _schedule_suspend(self, delay_seconds: float = 1.5) -> None:
        with self._suspend_lock:
            if self._suspend_timer is not None:
                self._suspend_timer.cancel()
            timer = threading.Timer(delay_seconds, self._perform_suspend_if_hidden)
            timer.daemon = True
            self._suspend_timer = timer
            timer.start()

    def _perform_suspend_if_hidden(self) -> None:
        if self.visible or self._allow_close:
            return
        self._invoke_ui(lambda: suspend_webview(self._form))
        trim_process_working_set()

    def _current_min_height(self) -> int:
        return 40 if (self._compact or self._compact_animating) else self.MIN_HEIGHT

    def _on_bounds_commit(self, x: int, y: int, w: int, h: int) -> None:
        self._cur_x, self._cur_y, self._cur_w = x, y, w
        self.store.config.board_x = x
        self.store.config.board_y = y
        self.store.config.board_width = w
        if not self._compact and h >= self.MIN_HEIGHT:
            self._cur_h = h
            self._expanded_height = h
            self.store.config.board_height = h
        self.store.save_config()

    def _restore_geometry_on_ui(self) -> None:
        if self._form is None:
            return
        cfg = self.store.config
        raw_w = int(getattr(cfg, "board_width", self.DEFAULT_WIDTH) or self.DEFAULT_WIDTH)
        raw_h = int(cfg.board_height or self.DEFAULT_HEIGHT)
        if cfg.board_x is not None and cfg.board_y is not None:
            nx, ny, nw, nh = clamp_bounds_to_monitors(int(cfg.board_x), int(cfg.board_y), raw_w, raw_h)
        else:
            left, top, right, bottom = get_monitor_work_rect(100, 100)
            nw = max(self.MIN_WIDTH, min(1160, raw_w))
            nh = max(self.MIN_HEIGHT, min(max(480, (bottom - top) - 20), raw_h))
            nx = max(left + 12, right - nw - 20)
            ny = max(top + 12, bottom - nh - 14)
        self._cur_x, self._cur_y, self._cur_w, self._cur_h = nx, ny, nw, nh
        set_window_bounds(self._form, nx, ny, nw, nh)

    def reset_position(self) -> None:
        self._compact = False
        self._expanded_height = self.DEFAULT_HEIGHT
        self.store.config.board_x = None
        self.store.config.board_y = None
        self.store.config.board_width = self.DEFAULT_WIDTH
        self.store.config.board_height = self.DEFAULT_HEIGHT
        self.store.save_config()
        self.ensure_native_setup()
        self._invoke_ui(self._restore_geometry_on_ui)
        self.refresh_view(force_rebuild=False)

    def set_compact(
        self,
        compact: bool,
        bar_css_height: float | None = None,
        *,
        animate: bool = True,
    ) -> dict[str, Any]:
        target_compact = bool(compact)
        self.ensure_native_setup()

        with self._compact_anim_lock:
            self._compact_anim_seq += 1
            anim_seq = self._compact_anim_seq

        state_box: dict[str, Any] = {}

        def _capture_and_plan() -> None:
            if self._form is None:
                return
            bx, by, bw, bh = get_window_bounds(self._form)
            hwnd = get_form_hwnd(self._form)
            dpi = get_window_dpi_scale(hwnd)
            if target_compact:
                if not self._compact and bh >= self.MIN_HEIGHT:
                    self._expanded_height = bh
                    self._cur_h = bh
                    self.store.config.board_height = bh
                css_h = max(44.0, float(bar_css_height or self.COMPACT_HEIGHT))
                nc_h = 0
                try:
                    nc_h = max(0, bh - int(self._form.ClientSize.Height))
                except Exception:
                    nc_h = 0
                compact_px = max(44, int(round(css_h * dpi)) + nc_h)
                tx, ty, tw, th = bx, by, bw, compact_px
            else:
                restore_h = max(
                    self.MIN_HEIGHT,
                    int(self._expanded_height or self.store.config.board_height or self.DEFAULT_HEIGHT),
                )
                tx, ty, tw, th = clamp_bounds_to_monitors(bx, by, bw, restore_h)
            state_box["bounds"] = (bx, by, bw, bh, tx, ty, tw, th)

        self._invoke_ui(_capture_and_plan, wait=True)
        bounds = state_box.get("bounds")
        self._compact = target_compact
        if not bounds:
            return {"ok": True, "compact": self._compact, "animating": False}

        bx, by, bw, bh, tx, ty, tw, th = bounds
        self._cur_x, self._cur_y, self._cur_w = tx, ty, tw
        if not target_compact:
            self._cur_h = th

        if not animate or (abs(bh - th) < 4 and abs(by - ty) < 2):
            self._compact_animating = False
            self._invoke_ui(lambda: self._form is not None and set_window_bounds(self._form, tx, ty, tw, th), wait=True)
            self._eval_js_async(
                f"window.__BOARD_COMPACT_DONE__ && window.__BOARD_COMPACT_DONE__({json.dumps(target_compact)})"
            )
            return {"ok": True, "compact": self._compact, "animating": False}

        self._compact_animating = True
        frozen_h = max(bh, th)

        def _prepare_freeze() -> None:
            if self._form is not None:
                freeze_webview_layout(self._form, tw, frozen_h)

        self._invoke_ui(_prepare_freeze, wait=True)

        def _animate_worker() -> None:
            winmm = None
            try:
                winmm = ctypes.windll.winmm
                winmm.timeBeginPeriod(1)
            except Exception:
                winmm = None
            try:
                duration = 0.20
                start_t = time.perf_counter()
                last_h = bh
                last_y = by
                while True:
                    with self._compact_anim_lock:
                        if anim_seq != self._compact_anim_seq:
                            return
                    if not self.visible or self._allow_close or self._form is None:
                        self._compact_animating = False
                        self._invoke_ui(lambda: self._form is not None and unfreeze_webview_layout(self._form))
                        return
                    elapsed = time.perf_counter() - start_t
                    progress = min(1.0, elapsed / duration)
                    # Ease-out cubic for crisp deceleration
                    eased = 1.0 - (1.0 - progress) ** 3
                    cur_y = int(round(by + (ty - by) * eased))
                    cur_h = int(round(bh + (th - bh) * eased))
                    if cur_h != last_h or cur_y != last_y or progress >= 1.0:
                        last_h, last_y = cur_h, cur_y
                        self._invoke_ui(
                            lambda y=cur_y, h=cur_h: self._form is not None and set_window_bounds(self._form, tx, y, tw, h),
                            wait=True,
                        )
                    if progress >= 1.0:
                        break
                    time.sleep(0.005)

                with self._compact_anim_lock:
                    if anim_seq != self._compact_anim_seq:
                        return
                    self._compact_animating = False

                def _finish_ui() -> None:
                    if self._form is not None:
                        set_window_bounds(self._form, tx, ty, tw, th)
                        unfreeze_webview_layout(self._form)

                self._invoke_ui(_finish_ui, wait=True)
                self._eval_js_async(
                    f"window.__BOARD_COMPACT_DONE__ && window.__BOARD_COMPACT_DONE__({json.dumps(target_compact)})"
                )
            finally:
                if winmm is not None:
                    try:
                        winmm.timeEndPeriod(1)
                    except Exception:
                        pass

        threading.Thread(target=_animate_worker, daemon=True).start()
        return {"ok": True, "compact": self._compact, "animating": True}

    def toggle_compact(self, bar_css_height: float | None = None) -> dict[str, Any]:
        return self.set_compact(not self._compact, bar_css_height=bar_css_height)

    def _trigger_quit(self) -> None:
        if self.on_quit is not None:
            threading.Thread(target=self.on_quit, daemon=True).start()
        else:
            self.force_close()

    def request_close(self) -> dict[str, Any]:
        action = str(getattr(self.store.config, "close_action", "ask") or "ask").strip().lower()
        if action == "tray":
            self.hide()
            return {"action": "tray"}
        if action == "exit":
            self._trigger_quit()
            return {"action": "exit"}
        if self._compact:
            self.set_compact(False)
        return {"action": "ask", "compact": self._compact}

    def confirm_close(self, action: str, remember: bool = False) -> dict[str, Any]:
        normalized = "exit" if str(action or "").strip().lower() == "exit" else "tray"
        if remember:
            self.store.config.close_action = normalized
            self.store.save_config()
        if normalized == "exit":
            self._trigger_quit()
        else:
            self.hide()
        return {"ok": True, "action": normalized, "remembered": bool(remember)}

    def set_update_preference(self, enabled: bool) -> dict[str, Any]:
        self.store.config.check_updates = bool(enabled)
        self.store.config.update_prompt_asked = True
        self.store.save_config()
        if enabled:
            self.service.check_for_updates_async()
        self.refresh_view(force_rebuild=False)
        return {"ok": True, "check_updates": bool(enabled)}

    def dismiss_update_banner(self, version: str) -> None:
        self._dismissed_update_version = str(version or "").strip()
        self.refresh_view(force_rebuild=False)

    def _apply_chrome_on_ui(self, *, force: bool = False) -> bool:
        if self._form is None:
            return False
        pal = get_palette(self.store.config.theme_mode)
        changed = pal.name != self._applied_theme_name
        if force or changed:
            self._applied_theme_name = pal.name
            set_form_backgrounds(self._form, pal.bg_card)
            hwnd = get_form_hwnd(self._form)
            apply_dwm_chrome(hwnd, is_dark=pal.is_dark, border_color=pal.dwm_border_color)
        try:
            self._form.TopMost = bool(self.store.config.board_topmost)
        except Exception:
            pass
        try:
            op = max(0.4, min(1.0, float(self.store.config.board_opacity or 0.98)))
            self._form.Opacity = op
        except Exception:
            pass
        return changed

    def apply_opacity(self, value: float) -> None:
        def _set() -> None:
            if self._form is not None:
                try:
                    self._form.Opacity = max(0.4, min(1.0, float(value)))
                except Exception:
                    pass

        self._invoke_ui(_set)

    def toggle_topmost(self) -> None:
        self.store.config.board_topmost = not bool(self.store.config.board_topmost)
        self.store.save_config()
        self.apply_preferences(save=False)
        self.refresh_view(force_rebuild=False)

    def apply_preferences(self, *, save: bool = False) -> None:
        self.ensure_native_setup()
        self._invoke_ui(lambda: self._apply_chrome_on_ui(force=False))
        self.apply_theme(force=False)
        if save:
            self.store.save_config()

    def apply_theme(self, *, force: bool = False) -> bool:
        pal = get_palette(self.store.config.theme_mode)
        changed = pal.name != self._applied_theme_name
        if not force and not changed:
            return False
        self._invoke_ui(lambda: self._apply_chrome_on_ui(force=True))
        if self._loaded:
            badges_map = {}
            for item in self.store.state.assignments:
                aid = str(item.get("id", ""))
                dl_str = str(item.get("deadline", ""))
                if item.get("source") == "custom" and not (dl_str and parse_datetime(dl_str)):
                    b_txt, b_fg, b_bg = "待办", pal.text_muted, "transparent"
                else:
                    _, b_txt, b_fg, b_bg, _ = classify_deadline(
                        dl_str,
                        is_dark=pal.is_dark,
                    )
                badges_map[aid] = {"badgeText": b_txt, "badgeFg": b_fg, "badgeBg": b_bg}
            self._eval_js_async(
                f"window.__BOARD__ && window.__BOARD__.applyTheme({json.dumps(pal.name)}, {json.dumps(badges_map)})"
            )
        return True

    def _eval_js_async(self, script: str) -> None:
        if not self._loaded:
            return
        threading.Thread(target=self._safe_eval_js, args=(script,), daemon=True).start()

    def _safe_eval_js(self, script: str) -> None:
        try:
            self._win.evaluate_js(script)
        except Exception:
            pass

    def _to_cached_detail_payload(
        self,
        text: str,
        image_paths: list[str],
        resources: list[dict[str, Any]],
    ) -> dict[str, Any]:
        imgs = []
        for p_str in image_paths:
            p = Path(p_str)
            if p.exists():
                imgs.append({"path": str(p), "url": self.assets.url(f"image_cache/{p.name}")})
        return {
            "text": text,
            "imagePaths": imgs,
            "resources": [dict(r) for r in resources],
        }

    def build_state_payload(self, focus_id: str | None = None) -> dict[str, Any]:
        pal = get_palette(self.store.config.theme_mode)
        state = self.store.state
        auth = self.store.auth
        assignments_out = []
        for item in state.assignments:
            aid = str(item.get("id", ""))
            source = str(item.get("source") or "ucloud")
            deadline = str(item.get("deadline", ""))
            dl_dt = parse_datetime(deadline) if deadline else None
            if source == "custom" and not dl_dt:
                badge_txt, fg_col, bg_col = "待办", pal.text_muted, "transparent"
                due_clock = "无截止时间"
            else:
                _, badge_txt, fg_col, bg_col, _ = classify_deadline(deadline, is_dark=pal.is_dark)
                due_clock = format_due_clock(deadline)
            deadline_local = dl_dt.astimezone().strftime("%Y-%m-%dT%H:%M") if dl_dt else ""

            cached = self.store.state.details_cache.get(aid)
            content = str(item.get("content", "") or "").strip()
            images = list(item.get("images") or [])
            resources = list(item.get("resources") or [])
            if isinstance(cached, dict):
                if not content:
                    content = str(cached.get("text", "") or "").strip()
                if not images:
                    images = list(cached.get("images") or [])
                if not resources:
                    resources = list(cached.get("resources") or [])

            cached_detail_payload = None
            if content and not images and not resources:
                cached_detail_payload = self._to_cached_detail_payload(content, [], [])

            assignments_out.append(
                {
                    "id": aid,
                    "course": str(item.get("course", "") or "未分类课程"),
                    "title": str(item.get("title", "")),
                    "deadline": deadline,
                    "deadlineLocal": deadline_local,
                    "dueClock": due_clock,
                    "badgeText": badge_txt,
                    "badgeFg": fg_col,
                    "badgeBg": bg_col,
                    "cachedDetail": cached_detail_payload,
                    "source": source,
                    "sourceLabel": str(item.get("source_label") or ""),
                    "itemKind": str(item.get("item_kind") or ""),
                    "metaText": str(item.get("meta_text") or ""),
                    "note": str(item.get("note") or ""),
                    "url": str(item.get("url") or ""),
                    "teacher": str(item.get("teacher") or ""),
                    "homeworkType": str(item.get("homework_type") or ""),
                    "platform": str(item.get("platform") or ""),
                    "canSubmit": bool(item.get("can_submit", source not in ("unipus", "custom"))),
                }
            )

        effective_auth_state = auth.auth_state
        if effective_auth_state == "unconfigured" and auth.unipus_auth_state == "ok":
            effective_auth_state = "ok"

        available_update = None
        if bool(getattr(self.store.config, "check_updates", True)):
            info = getattr(state, "latest_version_info", None)
            if isinstance(info, dict):
                ver = str(info.get("version") or "").strip()
                url = str(info.get("url") or "").strip()
                if ver and url and ver != self._dismissed_update_version and is_newer_version(ver, APP_VERSION):
                    available_update = {"version": ver, "url": url}

        return {
            "theme": pal.name,
            "topmost": bool(self.store.config.board_topmost),
            "compact": bool(self._compact),
            "closeAction": str(getattr(self.store.config, "close_action", "ask") or "ask"),
            "appVersion": APP_VERSION,
            "needUpdatePrompt": not bool(getattr(self.store.config, "update_prompt_asked", False)),
            "availableUpdate": available_update,
            "authState": effective_auth_state,
            "unipusAuthState": auth.unipus_auth_state,
            "lastError": state.last_error or "",
            "shortError": _format_short_error(state.last_error or ""),
            "lastSyncClock": format_sync_clock(state.last_refresh_at),
            "assignments": assignments_out,
            "focusId": focus_id,
        }

    def refresh_view(self, force_rebuild: bool = False) -> None:
        self.apply_theme(force=False)
        if not self._loaded:
            return
        payload = self.build_state_payload()
        self._eval_js_async(f"window.__BOARD__ && window.__BOARD__.setState({json.dumps(payload)})")

    def _fetch_detail_sync(self, aid: str) -> dict[str, Any]:
        done = threading.Event()
        holder: dict[str, Any] = {}

        def _on_loaded(detail: dict[str, Any]) -> None:
            holder["detail"] = detail
            done.set()

        self.service.fetch_detail_async(aid, _on_loaded)
        done.wait(timeout=15.0)
        detail = holder.get("detail") or {}
        text = str(detail.get("text", "") or "").strip()
        images = list(detail.get("images") or [])
        image_paths = list(detail.get("image_paths") or [])
        resources = list(detail.get("resources") or [])

        for x in self.store.state.assignments:
            if x.get("id") == aid:
                x["content"] = text
                x["images"] = images
                x["resources"] = resources
                break

        return self._to_cached_detail_payload(text, image_paths, resources)

    def _get_resources_for_aid(self, aid: str) -> list[dict[str, Any]]:
        for x in self.store.state.assignments:
            if x.get("id") == aid:
                res = list(x.get("resources") or [])
                if res:
                    return res
        cached = self.store.state.details_cache.get(aid)
        if isinstance(cached, dict):
            return list(cached.get("resources") or [])
        return []

    def _open_resource_sync(self, aid: str, idx: int) -> dict[str, Any]:
        resources = self._get_resources_for_aid(aid)
        if idx < 0 or idx >= len(resources):
            return {"ok": False, "error": "附件不存在"}
        resource = resources[idx]
        done = threading.Event()
        res_holder: dict[str, Any] = {}

        def _done(path: Path | None, err: str | None) -> None:
            res_holder["path"] = path
            res_holder["err"] = err
            done.set()

        self.service.download_resource_async(resource, None, _done)
        done.wait(timeout=60.0)
        err = res_holder.get("err")
        path = res_holder.get("path")
        if err or path is None:
            return {"ok": False, "error": str(err or "下载超时")}
        try:
            os.startfile(str(path))
            return {"ok": True, "name": path.name}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _ask_save_path(self, filename: str) -> str | None:
        form = self._form
        if form is None:
            return None
        downloads_dir = Path.home() / "Downloads"
        init_dir = str(downloads_dir if downloads_dir.exists() else Path.home())
        ext = Path(filename).suffix
        result_box: dict[str, str | None] = {"path": None}

        def _dialog() -> None:
            import System.Windows.Forms as WinForms

            dlg = WinForms.SaveFileDialog()
            dlg.Title = "保存附件"
            dlg.InitialDirectory = init_dir
            dlg.FileName = filename
            if ext:
                dlg.DefaultExt = ext.lstrip(".")
            dlg.Filter = "所有文件 (*.*)|*.*"
            if dlg.ShowDialog(form) == WinForms.DialogResult.OK:
                result_box["path"] = str(dlg.FileName)

        self._invoke_ui(_dialog, wait=True)
        return result_box["path"]

    def _download_resource_sync(self, aid: str, idx: int) -> dict[str, Any]:
        resources = self._get_resources_for_aid(aid)
        if idx < 0 or idx >= len(resources):
            return {"ok": False, "error": "附件不存在"}
        resource = resources[idx]
        name = str(resource.get("name", "attachment") or "attachment")
        dest = self._ask_save_path(name)
        if not dest:
            return {"cancelled": True}

        done = threading.Event()
        res_holder: dict[str, Any] = {}

        def _done(path: Path | None, err: str | None) -> None:
            res_holder["path"] = path
            res_holder["err"] = err
            done.set()

        self.service.download_resource_async(resource, Path(dest), _done)
        done.wait(timeout=90.0)
        err = res_holder.get("err")
        path = res_holder.get("path")
        if err or path is None:
            return {"ok": False, "error": str(err or "下载超时")}
        return {"ok": True, "name": path.name}

    def _pick_submission_files_sync(self) -> dict[str, Any]:
        form = self._form
        if form is None:
            return {"cancelled": True}
        result: dict[str, Any] = {"cancelled": True}

        def _dialog() -> None:
            import System.Windows.Forms as WinForms

            dlg = WinForms.OpenFileDialog()
            dlg.Title = "选择作业附件"
            dlg.Filter = "所有文件 (*.*)|*.*"
            dlg.Multiselect = True
            if dlg.ShowDialog(form) != WinForms.DialogResult.OK:
                return
            files = [_build_submission_file_item(Path(str(raw))) for raw in dlg.FileNames]
            result.clear()
            result.update({"ok": True, "files": files})

        self._invoke_ui(_dialog, wait=True)
        return result

    def _push_submit_progress(self, aid: str, message: str) -> None:
        script = (
            "window.__BOARD__ && window.__BOARD__.setSubmitProgress("
            f"{json.dumps(str(aid))}, {json.dumps(str(message))})"
        )
        self._safe_eval_js(script)

    def _submit_assignment_sync(
        self,
        aid: str,
        content: str,
        file_paths: list[Path],
    ) -> dict[str, Any]:
        done = threading.Event()
        holder: dict[str, Any] = {}

        def _on_progress(message: str) -> None:
            self._push_submit_progress(aid, message)

        def _on_done(ok: bool, message: str) -> None:
            holder["ok"] = ok
            holder["message"] = message
            done.set()

        self.service.submit_assignment_async(
            aid,
            content,
            file_paths,
            on_progress=_on_progress,
            on_done=_on_done,
        )
        if not done.wait(timeout=240.0):
            return {"ok": False, "error": "提交超时，请检查网络后重试"}
        if holder.get("ok"):
            return {"ok": True, "message": str(holder.get("message") or "作业提交成功")}
        return {"ok": False, "error": str(holder.get("message") or "作业提交失败")}

    def show(self, focus_id: str | None = None) -> None:
        if focus_id is not None:
            self.expanded_id = focus_id
            if self._compact:
                self._compact = False
        self._cancel_suspend_timer()
        self.ensure_native_setup()
        was_visible = self.visible
        self.visible = True

        def _show_ui() -> None:
            if self._form is None:
                return
            resume_webview(self._form)
            configure_webview_low_memory(self._form)
            if not was_visible or (focus_id is not None):
                if not self._compact:
                    self._restore_geometry_on_ui()
            self._apply_chrome_on_ui(force=True)
            self._form.Show()
            hwnd = get_form_hwnd(self._form)
            enforce_no_taskbar_button(hwnd)
            force_foreground(hwnd)
            try:
                self._form.Activate()
            except Exception:
                pass

        self._invoke_ui(_show_ui)
        if self._loaded:
            payload = self.build_state_payload(focus_id=focus_id)
            self._eval_js_async(
                f"window.__BOARD__ && window.__BOARD__.setState({json.dumps(payload)})"
            )

    def minimize(self) -> None:
        self.hide()

    def hide(self) -> None:
        self.visible = False

        def _hide_ui() -> None:
            if self._form is not None:
                try:
                    # Capture latest bounds cleanly before hiding
                    bx, by, bw, bh = get_window_bounds(self._form)
                    if bw >= self.MIN_WIDTH and (self._compact or bh >= self.MIN_HEIGHT):
                        self._on_bounds_commit(bx, by, bw, bh)
                except Exception:
                    pass
                try:
                    self._form.Hide()
                except Exception:
                    pass

        self._invoke_ui(_hide_ui)
        self._schedule_suspend()

    def toggle(self) -> None:
        if self.visible:
            self.hide()
        else:
            self.show()

    def force_close(self) -> None:
        self._allow_close = True
        self._cancel_suspend_timer()
        try:
            self._win.destroy()
        except Exception:
            pass
