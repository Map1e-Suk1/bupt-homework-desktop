from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app.app_paths import get_data_base_dir, get_resource_dir
from app.config_store import (
    DataStore,
    format_reminder_spec,
    infer_user_id_from_jwt,
    parse_reminder_spec,
)
from app.icons import ensure_icons
from app.local_server import LocalSyncServer
from app.monitor_service import MonitorService
from app.ucloud_client import _extract_content, _extract_images, _extract_resources, normalize_detail_entry
from app.ui_assets_server import UIAssetServer
from app.ui_theme import get_palette, resolve_theme_name
from app.ui_widgets import CORNER_RADIUS, TAG_RADIUS, get_display_refresh_hz, get_frame_interval_ms


def _make_jwt(payload: dict) -> str:
    raw = json.dumps(payload).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{b64}.sig"


class CoreTests(unittest.TestCase):
    def test_parse_and_format_reminder_spec(self) -> None:
        mins = parse_reminder_spec("48h, 24h, 6h, 30m, 2d, 1.5h")
        self.assertEqual(mins, [2880, 1440, 360, 90, 30])
        self.assertEqual(format_reminder_spec(mins), "2d, 24h, 6h, 1.5h, 30m")
        with self.assertRaises(ValueError):
            parse_reminder_spec("abc")

    def test_infer_user_id_from_jwt(self) -> None:
        token = _make_jwt({"user_id": "2023210001"})
        self.assertEqual(infer_user_id_from_jwt(token), "2023210001")

    def test_icons_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "firefox-extension").mkdir()
            png_path, ico_path = ensure_icons(base)
            self.assertTrue(png_path.exists())
            self.assertTrue(ico_path.exists())
            self.assertTrue((base / "firefox-extension" / "icon48.png").exists())
            self.assertTrue((base / "firefox-extension" / "icon96.png").exists())

    def test_reminders_and_cas_expiry_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            store = DataStore(base)
            store.config.reminder_minutes = [48 * 60, 24 * 60, 6 * 60, 60]
            due_soon = (datetime.now().astimezone() + timedelta(hours=5)).isoformat()
            store.state.assignments = [
                {
                    "id": "hw-1",
                    "title": "实验报告",
                    "course": "计算机网络",
                    "deadline": due_soon,
                    "content": "",
                }
            ]
            sent: list[tuple[str, str]] = []
            service = MonitorService(
                store,
                icon_path=base / "none.png",
                on_state_updated=lambda: None,
            )

            with patch(
                "app.monitor_service.send_windows_toast",
                side_effect=lambda t, m, **kw: sent.append((t, m)),
            ):
                service.evaluate_reminders()
                # Only 1 toast (tightest crossed threshold: 6h)
                self.assertEqual(len(sent), 1)
                self.assertIn("6h", sent[0][0])

                # Second pass does not duplicate
                service.evaluate_reminders()
                self.assertEqual(len(sent), 1)

                # CAS login required fires once until token re-synced
                service.handle_renew_result("cas_login_required", "expired")
                service.handle_renew_result("cas_login_required", "expired")
                self.assertEqual(len(sent), 2)
                self.assertIn("过期", sent[1][0])

                # Re-syncing token resets notified flag
                store.update_tokens(
                    authorization="Bearer abc",
                    blade_auth=_make_jwt({"user_id": "12345"}),
                )
                service.handle_renew_result("cas_login_required", "expired")
                self.assertEqual(len(sent), 3)

    def test_local_sync_server_endpoints(self) -> None:
        import requests

        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.config.port = 29876
            synced_flag = []
            renew_results = []
            srv = LocalSyncServer(
                store,
                on_token_synced=lambda: synced_flag.append(True),
                on_renew_result=lambda s, d: renew_results.append((s, d)),
            )
            srv.start()
            try:
                r1 = requests.get("http://127.0.0.1:29876/api/status", timeout=3)
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.json()["authState"], "unconfigured")

                jwt = _make_jwt({"user_id": "2023001"})
                r2 = requests.post(
                    "http://127.0.0.1:29876/api/sync-token",
                    json={"authorization": "Basic xxx", "bladeAuth": jwt},
                    timeout=3,
                )
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(store.auth.user_id, "2023001")
                self.assertEqual(store.auth.auth_state, "ok")
                self.assertTrue(synced_flag)

                r3 = requests.post(
                    "http://127.0.0.1:29876/api/renew-result",
                    json={"status": "cas_login_required", "detail": "test"},
                    timeout=3,
                )
                self.assertEqual(r3.status_code, 200)
                self.assertEqual(renew_results, [("cas_login_required", "test")])
            finally:
                srv.stop()

    def test_extract_images_and_resources(self) -> None:
        payload = {
            "data": {
                "assignmentContent": '<p><img src="https://fileucloud.bupt.edu.cn/a.png"> </p>',
                "assignmentResource": [
                    {
                        "resourceId": "2124678673641881601",
                        "resourceName": "题目.pdf",
                        "resourceType": "pdf",
                    }
                ],
            }
        }
        self.assertEqual(_extract_content(payload), "")
        self.assertEqual(_extract_images(payload), ["https://fileucloud.bupt.edu.cn/a.png"])
        self.assertEqual(
            _extract_resources(payload),
            [
                {
                    "id": "2124678673641881601",
                    "name": "题目.pdf",
                    "type": "pdf",
                    "url": "",
                }
            ],
        )
        self.assertEqual(
            normalize_detail_entry("old text"),
            {"text": "old text", "images": [], "resources": []},
        )

    def test_legacy_sticky_config_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data_dir = base / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "config.json").write_text(
                json.dumps(
                    {
                        "port": 28765,
                        "sticky_visible": True,
                        "sticky_topmost": True,
                        "board_topmost": True,
                        "board_height": 680,
                        "board_x": 120,
                        "board_y": 80,
                    }
                ),
                encoding="utf-8",
            )
            store = DataStore(base)
            self.assertTrue(store.config.board_topmost)
            self.assertEqual(store.config.board_height, 680)
            self.assertEqual((store.config.board_x, store.config.board_y), (120, 80))
            self.assertFalse(hasattr(store.config, "sticky_visible"))

    def test_theme_resolution_and_palettes(self) -> None:
        self.assertEqual(resolve_theme_name("light"), "light")
        self.assertEqual(resolve_theme_name("dark"), "dark")
        self.assertIn(resolve_theme_name("system"), ("light", "dark"))
        self.assertIn(resolve_theme_name("system", for_tray=True), ("light", "dark"))
        lp = get_palette("light")
        dp = get_palette("dark")
        self.assertFalse(lp.is_dark)
        self.assertTrue(dp.is_dark)
        self.assertNotEqual(lp.bg_card, dp.bg_card)
        self.assertNotEqual(lp.tray_bg, dp.tray_bg)
        self.assertEqual(CORNER_RADIUS, 8)
        self.assertEqual(TAG_RADIUS, 8)
        hz = get_display_refresh_hz()
        self.assertGreaterEqual(hz, 30)
        self.assertGreaterEqual(get_frame_interval_ms(), 2)

    def test_frozen_paths_and_asset_server_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "bundle"
            exe_dir = root / "exedir"
            local_app = root / "localapp"
            (bundle / "app" / "web").mkdir(parents=True)
            (bundle / "assets" / "fonts").mkdir(parents=True)
            exe_dir.mkdir(parents=True)
            data_dir = local_app / "BUPTHomeworkDesktop" / "data"

            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(bundle), create=True),
                patch.object(sys, "executable", str(exe_dir / "云邮作业看板.exe")),
                patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}),
            ):
                self.assertEqual(get_resource_dir(), bundle.resolve())
                self.assertEqual(get_data_base_dir(), (local_app / "BUPTHomeworkDesktop").resolve())

            srv = UIAssetServer(bundle, data_dir=data_dir)
            self.assertEqual(srv.web_dir, (bundle / "app" / "web").resolve())
            self.assertEqual(srv.image_cache_dir, (data_dir / "image_cache").resolve())


if __name__ == "__main__":
    unittest.main()
