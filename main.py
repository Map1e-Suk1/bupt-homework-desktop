from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import webview

from app.app_paths import get_data_base_dir, get_resource_dir
from app.config_store import DataStore
from app.icons import ensure_icons, load_tray_image
from app.local_server import LocalSyncServer
from app.monitor_service import MonitorService
from app.ui_assets_server import UIAssetServer
from app.ui_popup import TrayPopupWindow
from app.ui_settings import SettingsWindow
from app.ui_tray_menu import CustomTrayIcon, TrayContextMenu
from app.win32_window import enable_dpi_awareness, set_app_user_model_id
from app.windows_integration import (
    GlobalHotkeyListener,
    UCLOUD_URL,
    acquire_single_instance_mutex,
    open_in_firefox,
)

RESOURCE_DIR = get_resource_dir()
DATA_BASE_DIR = get_data_base_dir()
PROJECT_DIR = RESOURCE_DIR


class HomeworkDesktopApp:
    def __init__(self) -> None:
        enable_dpi_awareness()
        set_app_user_model_id("BUPT.HomeworkDesktop")
        self.store = DataStore(DATA_BASE_DIR)
        self.png_icon, self.ico_icon = ensure_icons(RESOURCE_DIR)
        self._stopping = threading.Event()

        self.assets_server = UIAssetServer(RESOURCE_DIR, data_dir=self.store.data_dir)
        self.assets_server.start()

        self.service = MonitorService(
            self.store,
            icon_path=self.png_icon,
            on_state_updated=self._on_state_updated,
        )

        self.popup = TrayPopupWindow(
            self.store,
            self.service,
            self.assets_server,
            on_open_settings=lambda: self.settings_win.show(),
            on_open_ucloud=self.open_ucloud,
            on_quit=self.quit,
            ico_path=self.ico_icon,
        )
        self.settings_win = SettingsWindow(
            self.store,
            PROJECT_DIR,
            self.assets_server,
            on_saved=self._on_settings_saved,
            on_reset_board_pos=self.popup.reset_position,
            on_theme_preview=self._apply_theme_everywhere,
            on_opacity_preview=self.popup.apply_opacity,
            on_cas_login=self.service.login_with_cas_now,
            on_cas_clear=self._on_state_updated,
            on_unipus_login=self.service.login_with_unipus_now,
            on_unipus_clear=self.service.clear_unipus_account,
            ico_path=self.ico_icon,
        )
        self.tray_menu = TrayContextMenu(
            self.store,
            PROJECT_DIR,
            on_open_settings=lambda: self.settings_win.show(),
            on_quit=self.quit,
        )

        self.sync_server = LocalSyncServer(
            self.store,
            on_token_synced=self.service.refresh_now_async,
            on_renew_result=self.service.handle_renew_result,
        )
        self.hotkey = GlobalHotkeyListener(self.popup.toggle)
        self.tray: CustomTrayIcon | None = None
        self._last_tray_alert: bool | None = None
        self._last_tray_title: str | None = None

    def open_ucloud(self) -> None:
        url = (
            UCLOUD_URL
            if self.store.auth.auth_state != "ok"
            else (self.store.auth.home_url or UCLOUD_URL)
        )
        open_in_firefox(url)

    def _on_state_updated(self) -> None:
        if not self._stopping.is_set():
            self._refresh_all_ui()

    def _apply_theme_everywhere(self) -> None:
        self.popup.apply_preferences(save=False)
        self.popup.refresh_view()
        self.settings_win.apply_theme(force=False)
        self.tray_menu.apply_theme(force=True)

    def _refresh_all_ui(self) -> None:
        self.popup.apply_theme(force=False)
        self.settings_win.apply_theme(force=False)
        self.tray_menu.apply_theme(force=False)
        if self.popup.visible:
            self.popup.refresh_view()
        if self.tray is not None:
            alert = self.store.auth.auth_state == "expired"
            count = len(self.store.state.assignments)
            title = (
                f"BUPT作业看板 ({count}项待办)"
                if not alert
                else "BUPT作业看板 (登录已过期)"
            )
            try:
                if alert != self._last_tray_alert:
                    self.tray.icon = load_tray_image(PROJECT_DIR, badge_alert=alert)
                    self._last_tray_alert = alert
                if title != self._last_tray_title:
                    self.tray.title = title
                    self._last_tray_title = title
            except Exception:
                pass

    def _poll_system_theme_loop(self) -> None:
        while not self._stopping.wait(5.0):
            try:
                if (self.store.config.theme_mode or "system") == "system":
                    changed = self.popup.apply_theme(force=False)
                    if changed:
                        self.settings_win.apply_theme(force=True)
                    self.tray_menu.apply_theme(force=False)
            except Exception:
                pass

    def _on_settings_saved(self) -> None:
        self._apply_theme_everywhere()
        if self.store.config.hotkey_enabled:
            self.hotkey.start()
        else:
            self.hotkey.stop()
        self.service.evaluate_reminders()
        if bool(getattr(self.store.config, "check_updates", True)):
            self.service.check_for_updates_async()

    def _on_tray_left_click(self) -> None:
        self.tray_menu.hide()
        self.popup.show()

    def _on_tray_right_click(self, x: int, y: int) -> None:
        self.tray_menu.show_at(x, y)

    def _build_tray(self) -> None:
        self.tray = CustomTrayIcon(
            "bupt_homework_desktop",
            load_tray_image(PROJECT_DIR, badge_alert=self.store.auth.auth_state == "expired"),
            "BUPT作业看板",
            on_left_click=self._on_tray_left_click,
            on_right_click=self._on_tray_right_click,
        )
        self.tray.run_detached()

    def _on_webview_started(self) -> None:
        # Wait until primary board WinForms Form is constructed on the main STA thread
        for _ in range(100):
            if self.popup._win.native is not None:
                break
            time.sleep(0.05)

        self.popup.ensure_native_setup()
        if self.popup.form is not None:
            self.tray_menu.bind_dispatcher(self.popup.form)

        self.sync_server.start()
        self.service.start()
        if self.store.config.hotkey_enabled:
            self.hotkey.start()
        self._build_tray()

        if self.store.config.board_visible_on_start:
            self.popup.show()

        threading.Thread(target=self._poll_system_theme_loop, daemon=True).start()

    def _configure_webview2_browser_args(self) -> None:
        extra_flags = [
            "--disable-gpu",
            "--renderer-process-limit=1",
            "--js-flags=--max-old-space-size=48",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-domain-reliability",
            "--disable-sync",
            "--disable-default-apps",
            "--disable-extensions",
            "--no-first-run",
            "--disable-features=msSmartScreenProtection,Translate,MediaRouter,OptimizationHints,InterestFeedContentSuggestions",
        ]
        existing = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
        parts = [existing] if existing else []
        for flag in extra_flags:
            if flag not in existing:
                parts.append(flag)
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join(parts)

    def run(self) -> None:
        self._configure_webview2_browser_args()
        cache_dir = self.store.data_dir / "webview_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        webview.start(
            self._on_webview_started,
            gui="edgechromium",
            storage_path=str(cache_dir),
            private_mode=False,
            icon=str(self.ico_icon),
        )

    def quit(self) -> None:
        if self._stopping.is_set():
            return
        self._stopping.set()
        self.tray_menu.hide()
        self.hotkey.stop()
        self.service.stop()
        self.sync_server.stop()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.tray_menu.force_close()
        self.settings_win.force_close()
        self.popup.force_close()
        self.assets_server.stop()


def main() -> None:
    mutex = acquire_single_instance_mutex()
    if mutex is None:
        sys.exit(0)
    app = HomeworkDesktopApp()
    app.run()


if __name__ == "__main__":
    main()
