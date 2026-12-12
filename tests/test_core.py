from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.app_paths import get_data_base_dir, get_resource_dir
from app.config_store import (
    AuthData,
    DataStore,
    format_reminder_spec,
    infer_user_id_from_jwt,
    parse_reminder_spec,
)
from app.icons import ensure_icons
from app.local_server import LocalSyncServer
from app.monitor_service import MonitorService
from app.ucloud_client import (
    API_BASE,
    PORTAL_BASIC,
    SUBMIT_WORK_ENDPOINT,
    UPLOAD_ATTACHMENT_ENDPOINT,
    AuthExpiredError,
    UcloudClient,
    _extract_content,
    _extract_images,
    _extract_resources,
    normalize_detail_entry,
)
from app.ui_assets_server import UIAssetServer
from app.ui_theme import get_palette, resolve_theme_name
from app.ui_widgets import CORNER_RADIUS, TAG_RADIUS, get_display_refresh_hz, get_frame_interval_ms


def _make_jwt(payload: dict) -> str:
    raw = json.dumps(payload).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{b64}.sig"


class _FakeResponse:
    def __init__(self, payload: dict | None = None, status_code: int = 200) -> None:
        self._payload = payload if payload is not None else {}
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self.responses = list(responses)
        self.post_calls: list[tuple[str, dict]] = []

    def post(self, url: str, **kwargs):
        self.post_calls.append((url, kwargs))
        return self.responses.pop(0)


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


    def test_upload_attachment_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            token = _make_jwt({"user_id": "2023210001"})
            store.auth.blade_auth = token
            file_path = Path(tmp) / "report.pdf"
            file_path.write_bytes(b"%PDF-1.4 test")
            client = UcloudClient(store)

            session = _FakeSession(
                [_FakeResponse({"success": True, "code": 200, "data": "9001"})]
            )
            with patch.object(client, "_session", return_value=session):
                result = client.upload_attachment(file_path)

            self.assertEqual(result, {"id": "9001", "name": "report.pdf"})
            url, kwargs = session.post_calls[0]
            self.assertEqual(url, f"{API_BASE}{UPLOAD_ATTACHMENT_ENDPOINT}")
            self.assertEqual(kwargs["data"], {"userId": "2023210001", "bizType": "3"})
            self.assertEqual(kwargs["timeout"], 120)
            headers = kwargs["headers"]
            self.assertEqual(headers["authorization"], PORTAL_BASIC)
            self.assertEqual(headers["blade-auth"], token)
            self.assertEqual(headers["Tenant-Id"], "000000")
            self.assertEqual(headers["Referer"], "https://ucloud.bupt.edu.cn/")
            self.assertEqual(headers["Accept"], "application/json")
            self.assertNotIn("Content-Type", headers)

            name, fh, mime_type = kwargs["files"]["file"]
            self.assertEqual(name, "report.pdf")
            self.assertEqual(mime_type, "application/pdf")
            self.assertTrue(hasattr(fh, "read"))

    def test_upload_attachment_resource_id_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.auth.user_id = "2023210001"
            store.auth.authorization = "Bearer synced"
            file_path = Path(tmp) / "blob.unknown-ext"
            file_path.write_bytes(b"data")
            client = UcloudClient(store)

            for payload, expected in (
                ({"success": True, "code": 200, "data": " 42 "}, "42"),
                ({"success": True, "data": {"resourceId": 314}}, "314"),
                ({"success": True, "data": {"id": "rid-from-id"}}, "rid-from-id"),
            ):
                session = _FakeSession([_FakeResponse(payload)])
                with patch.object(client, "_session", return_value=session):
                    result = client.upload_attachment(file_path)
                self.assertEqual(result["id"], expected)
                self.assertEqual(result["name"], "blob.unknown-ext")
                _, kwargs = session.post_calls[0]
                self.assertEqual(kwargs["headers"]["authorization"], "Bearer synced")
                self.assertEqual(kwargs["files"]["file"][2], "application/octet-stream")

    def test_upload_attachment_auth_and_business_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.auth.user_id = "2023210001"
            store.auth.blade_auth = "token"
            file_path = Path(tmp) / "a.txt"
            file_path.write_text("hello", encoding="utf-8")
            client = UcloudClient(store)

            session = _FakeSession([_FakeResponse({}, status_code=401)])
            with patch.object(client, "_session", return_value=session):
                with self.assertRaises(AuthExpiredError):
                    client.upload_attachment(file_path)

            session = _FakeSession(
                [_FakeResponse({"success": False, "code": 500, "msg": "附件被拒绝"})]
            )
            with patch.object(client, "_session", return_value=session):
                with self.assertRaisesRegex(RuntimeError, "附件被拒绝"):
                    client.upload_attachment(file_path)

            session = _FakeSession([_FakeResponse({"success": True, "code": 200, "data": ""})])
            with patch.object(client, "_session", return_value=session):
                with self.assertRaisesRegex(RuntimeError, "resourceId"):
                    client.upload_attachment(file_path)

            with self.assertRaises(FileNotFoundError):
                client.upload_attachment(Path(tmp) / "missing.txt")

    def test_resolve_user_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = UcloudClient(DataStore(Path(tmp)))
            self.assertEqual(client._resolve_user_id(AuthData(user_id="u-1")), "u-1")
            jwt_auth = AuthData(authorization="Bearer " + _make_jwt({"user_id": "u-2"}))
            self.assertEqual(client._resolve_user_id(jwt_auth), "u-2")
            with self.assertRaises(AuthExpiredError):
                client._resolve_user_id(AuthData())

    def test_submit_assignment_protocol_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.auth.authorization = "Bearer synced"
            store.auth.blade_auth = _make_jwt({"user_id": "2023210001"})
            client = UcloudClient(store)

            payload = {"success": True, "code": 200, "data": {"id": "sub-1"}}
            session = _FakeSession([_FakeResponse(payload)])
            with patch.object(client, "_session", return_value=session):
                result = client.submit_assignment("aid-1", "我的答案", ["r1", "r2"])

            self.assertEqual(result, payload)
            url, kwargs = session.post_calls[0]
            self.assertEqual(url, f"{API_BASE}{SUBMIT_WORK_ENDPOINT}")
            self.assertEqual(
                kwargs["json"],
                {
                    "attachmentIds": ["r1", "r2"],
                    "assignmentContent": "我的答案",
                    "assignmentId": "aid-1",
                    "assignmentType": 0,
                    "userId": "2023210001",
                    "groupId": "",
                    "commitId": "",
                },
            )
            headers = kwargs["headers"]
            self.assertEqual(headers["authorization"], "Bearer synced")
            self.assertEqual(headers["Content-Type"], "application/json;charset=UTF-8")
            self.assertEqual(headers["Tenant-Id"], "000000")
            self.assertEqual(headers["Accept"], "application/json")

            with self.assertRaisesRegex(ValueError, "请填写作答内容"):
                client.submit_assignment("aid-1", "   ", [])
            with self.assertRaises(ValueError):
                client.submit_assignment("", "content", [])

            failed_session = _FakeSession(
                [_FakeResponse({"success": False, "code": 500, "msg": "作业已截止"})]
            )
            with patch.object(client, "_session", return_value=failed_session):
                with self.assertRaisesRegex(RuntimeError, "作业已截止"):
                    client.submit_assignment("aid-1", "answer", [])

    def test_submit_assignment_with_files_progress_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.auth.user_id = "2023210001"
            client = UcloudClient(store)
            first = Path(tmp) / "first.txt"
            second = Path(tmp) / "second.txt"
            first.write_text("1", encoding="utf-8")
            second.write_text("2", encoding="utf-8")
            progress: list[str] = []

            response = {"success": True, "code": 200}
            with (
                patch.object(
                    client,
                    "upload_attachment",
                    side_effect=[
                        {"id": "rid-1", "name": "first.txt"},
                        {"id": "rid-2", "name": "second.txt"},
                    ],
                ) as upload_mock,
                patch.object(client, "submit_assignment", return_value=response) as submit_mock,
            ):
                result = client.submit_assignment_with_files(
                    "aid-1", "内容", [first, second], on_progress=progress.append
                )

            self.assertEqual(upload_mock.call_count, 2)
            self.assertEqual(
                [call.args[0] for call in upload_mock.call_args_list],
                [first, second],
            )
            submit_mock.assert_called_once_with("aid-1", "内容", ["rid-1", "rid-2"])
            self.assertEqual(
                progress,
                [
                    "正在上传附件 (1/2)：first.txt",
                    "正在上传附件 (2/2)：second.txt",
                    "正在提交作业...",
                ],
            )
            self.assertEqual(
                result,
                {
                    "uploaded": [
                        {"id": "rid-1", "name": "first.txt"},
                        {"id": "rid-2", "name": "second.txt"},
                    ],
                    "response": response,
                },
            )

            with self.assertRaisesRegex(ValueError, "请填写作答内容"):
                client.submit_assignment_with_files("aid-1", "  ", [])

            with patch.object(client, "upload_attachment") as upload_mock:
                with self.assertRaises(FileNotFoundError):
                    client.submit_assignment_with_files(
                        "aid-1", "内容", [first, Path(tmp) / "missing.txt"]
                    )
                upload_mock.assert_not_called()

            with (
                patch.object(
                    client,
                    "upload_attachment",
                    side_effect=RuntimeError("上传中断"),
                ) as upload_mock,
                patch.object(client, "submit_assignment") as submit_mock,
            ):
                with self.assertRaisesRegex(RuntimeError, "上传中断"):
                    client.submit_assignment_with_files("aid-1", "内容", [first])
                upload_mock.assert_called_once_with(first)
                submit_mock.assert_not_called()

    def test_monitor_submit_assignment_async_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.state.details_cache["aid-1"] = {"text": "old"}
            service = MonitorService(
                store,
                icon_path=Path(tmp) / "none.png",
                on_state_updated=lambda: None,
            )
            service.client = MagicMock()
            service.client.submit_assignment_with_files.return_value = {
                "uploaded": [],
                "response": {"success": True},
            }
            refresh_calls: list[bool] = []
            service.refresh_now = MagicMock(side_effect=lambda: refresh_calls.append(True))
            done = threading.Event()
            callback: dict[str, object] = {}

            def _on_done(ok: bool, message: str) -> None:
                callback["ok"] = ok
                callback["message"] = message
                done.set()

            progress: list[str] = []
            service.submit_assignment_async(
                "aid-1",
                "内容",
                [],
                on_progress=progress.append,
                on_done=_on_done,
            )

            self.assertTrue(done.wait(5.0), "submit_assignment_async 未在超时内回调")
            self.assertEqual(callback, {"ok": True, "message": "作业提交成功"})
            self.assertNotIn("aid-1", store.state.details_cache)
            self.assertEqual(refresh_calls, [True])
            service.client.submit_assignment_with_files.assert_called_once()
            self.assertEqual(
                service.client.submit_assignment_with_files.call_args.kwargs["on_progress"],
                progress.append,
            )

    def test_monitor_submit_assignment_async_auth_expired(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.auth.auth_state = "ok"
            updates: list[bool] = []
            service = MonitorService(
                store,
                icon_path=Path(tmp) / "none.png",
                on_state_updated=lambda: updates.append(True),
            )
            service.client = MagicMock()
            service.client.submit_assignment_with_files.side_effect = AuthExpiredError(
                "鉴权失败 (401)"
            )
            service.refresh_now = MagicMock()
            done = threading.Event()
            callback: dict[str, object] = {}

            def _on_done(ok: bool, message: str) -> None:
                callback["ok"] = ok
                callback["message"] = message
                done.set()

            service.submit_assignment_async("aid-1", "内容", [], on_done=_on_done)

            self.assertTrue(done.wait(5.0), "鉴权过期回调超时")
            self.assertEqual(callback["ok"], False)
            self.assertIn("登录凭证已过期", str(callback["message"]))
            self.assertEqual(store.auth.auth_state, "expired")
            self.assertTrue(store.auth.need_renew)
            self.assertEqual(updates, [True])
            service.refresh_now.assert_not_called()

            service.client.submit_assignment_with_files.side_effect = RuntimeError("网络中断")
            done.clear()
            service.submit_assignment_async("aid-1", "内容", [], on_done=_on_done)
            self.assertTrue(done.wait(5.0), "普通异常回调超时")
            self.assertEqual(callback, {"ok": False, "message": "网络中断"})

    def test_extract_dropped_files(self) -> None:
        from app.ui_popup import extract_dropped_files

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "report.pdf"
            f1.write_bytes(b"a" * 2048)
            sub = root / "folder"
            sub.mkdir()
            missing = root / "missing.txt"

            event = {
                "dataTransfer": {
                    "files": [
                        {"pywebviewFullPath": str(f1)},
                        {"pywebviewFullPath": str(f1)},
                        {"pywebviewFullPath": str(sub)},
                        {"pywebviewFullPath": str(missing)},
                        {"name": "no-path.txt"},
                    ]
                }
            }
            files, skipped_dirs = extract_dropped_files(event)
            self.assertEqual(skipped_dirs, 1)
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0]["path"], str(f1))
            self.assertEqual(files[0]["name"], "report.pdf")
            self.assertEqual(files[0]["size"], 2048)
            self.assertEqual(files[0]["sizeText"], "2.0 KB")

    def test_dpapi_and_datastore_cas_credentials_never_plaintext(self) -> None:
        from app.cas_auth import dpapi_decrypt, dpapi_encrypt

        secret = "MyS3cret!北邮密码#2026"
        encrypted = dpapi_encrypt(secret)
        self.assertTrue(encrypted.startswith("dpapi:"))
        self.assertNotIn(secret, encrypted)
        self.assertEqual(dpapi_decrypt(encrypted), secret)

        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.set_cas_credentials("2023210001", secret, enabled=True)
            raw_json = store.auth_path.read_text(encoding="utf-8")
            self.assertNotIn(secret, raw_json)
            self.assertTrue(store.has_cas_credentials())
            self.assertEqual(store.get_cas_credentials(), ("2023210001", secret))

            store.clear_cas_credentials()
            self.assertFalse(store.has_cas_credentials())
            self.assertEqual(store.get_cas_credentials(), ("", ""))

    def test_cas_login_protocol_and_error_handling(self) -> None:
        from app.cas_auth import (
            BuptCasLoginError,
            CAS_OAUTH_BASIC,
            UCLOUD_OAUTH_TOKEN_URL,
            login_ucloud_with_cas,
        )

        class _MockCasResp:
            def __init__(
                self,
                *,
                status_code: int = 200,
                text: str = "",
                headers: dict[str, str] | None = None,
                json_data: object = None,
            ) -> None:
                self.status_code = status_code
                self.text = text
                self.headers = headers or {}
                self._json = json_data

            def json(self) -> object:
                return self._json

        class _MockCasSession:
            def __init__(self, get_resps: list[_MockCasResp], post_resps: list[_MockCasResp]) -> None:
                self._gets = list(get_resps)
                self._posts = list(post_resps)
                self.post_calls: list[tuple[str, dict[str, object]]] = []

            def get(self, url: str, **kwargs: object) -> _MockCasResp:
                return self._gets.pop(0)

            def post(self, url: str, **kwargs: object) -> _MockCasResp:
                self.post_calls.append((url, kwargs))
                return self._posts.pop(0)

        # 1) Full 5-step success picking 学生 role
        jwt_final = _make_jwt({"user_id": "2023210001"})
        sess_ok = _MockCasSession(
            get_resps=[
                _MockCasResp(
                    text='<form><input name="execution" value="exec-token-123" /></form>'
                ),
                _MockCasResp(
                    json_data={
                        "data": [
                            {"id": "role-ta", "roleName": "助教"},
                            {"id": "role-stu", "roleName": "学生"},
                        ]
                    }
                ),
            ],
            post_resps=[
                _MockCasResp(
                    status_code=302,
                    headers={"Location": "https://ucloud.bupt.edu.cn/?ticket=ST-999-cas"},
                ),
                _MockCasResp(
                    json_data={
                        "access_token": "init-token",
                        "refresh_token": "rt-init",
                        "user_id": "2023210001",
                    }
                ),
                _MockCasResp(
                    json_data={
                        "access_token": jwt_final,
                        "refresh_token": "rt-final",
                        "user_id": "2023210001",
                        "expires_in": 3600,
                    }
                ),
            ],
        )
        oauth = login_ucloud_with_cas("2023210001", "pwd", session=sess_ok)  # type: ignore[arg-type]
        self.assertEqual(oauth.access_token, jwt_final)
        self.assertEqual(oauth.refresh_token, "rt-final")
        self.assertEqual(oauth.role_identity, "role-stu")
        self.assertEqual(oauth.authorization, CAS_OAUTH_BASIC)
        self.assertEqual(sess_ok.post_calls[2][0], UCLOUD_OAUTH_TOKEN_URL)
        self.assertEqual(
            sess_ok.post_calls[2][1]["data"],
            {"grant_type": "refresh_token", "refresh_token": "rt-init", "identity": "role-stu"},
        )

        # 2) Captcha detection
        sess_cap = _MockCasSession(
            get_resps=[
                _MockCasResp(text="var config = {}; config.captcha = { id: 'cap-1' };"),
            ],
            post_resps=[],
        )
        with self.assertRaises(BuptCasLoginError) as ctx_cap:
            login_ucloud_with_cas("2023210001", "pwd", session=sess_cap)  # type: ignore[arg-type]
        self.assertTrue(ctx_cap.exception.needs_captcha)

        # 3) Invalid credentials (401)
        sess_401 = _MockCasSession(
            get_resps=[_MockCasResp(text='<input name="execution" value="exec-2" />')],
            post_resps=[
                _MockCasResp(
                    status_code=401,
                    text='<div class="alert alert-danger" id="errorDiv"><p>Invalid credentials.</p></div>',
                )
            ],
        )
        with self.assertRaises(BuptCasLoginError) as ctx_401:
            login_ucloud_with_cas("2023210001", "wrong", session=sess_401)  # type: ignore[arg-type]
        self.assertTrue(ctx_401.exception.invalid_credentials)

    def test_monitor_service_transparent_cas_auto_reauth(self) -> None:
        from app.cas_auth import UcloudOAuthSession

        with tempfile.TemporaryDirectory() as tmp:
            store = DataStore(Path(tmp))
            store.set_cas_credentials("2023210001", "secret-pass", enabled=True)
            service = MonitorService(
                store,
                icon_path=Path(tmp) / "none.png",
                on_state_updated=lambda: None,
            )
            service.client = MagicMock()
            service.client.fetch_undone_assignments.side_effect = [
                AuthExpiredError("鉴权失败 (401)"),
                [{"id": "hw-1", "course": "线代", "title": "作业1", "deadline": ""}],
            ]

            new_sess = UcloudOAuthSession(
                access_token=_make_jwt({"user_id": "2023210001"}),
                refresh_token="rt-new",
                user_id="2023210001",
                role_identity="role-stu",
            )
            with patch("app.monitor_service.login_ucloud_with_cas", return_value=new_sess) as mock_cas:
                service.refresh_now()

            mock_cas.assert_called_once()
            self.assertEqual(service.client.fetch_undone_assignments.call_count, 2)
            self.assertEqual(store.auth.auth_state, "ok")
            self.assertEqual(store.auth.source, "cas_auto_login")
            self.assertEqual(len(store.state.assignments), 1)
            self.assertEqual(store.state.last_error, "")


if __name__ == "__main__":
    unittest.main()
