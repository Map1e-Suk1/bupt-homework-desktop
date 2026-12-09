from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from app.config_store import DataStore


class LocalSyncServer:
    """Tiny localhost HTTP server for Firefox extension token sync & renewal coordination."""

    def __init__(
        self,
        store: DataStore,
        on_token_synced: Callable[[], None],
        on_renew_result: Callable[[str, str], None],
    ) -> None:
        self.store = store
        self.on_token_synced = on_token_synced
        self.on_renew_result = on_renew_result
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._server is not None:
            return
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, code: int, data: dict[str, Any]) -> None:
                raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                    return data if isinstance(data, dict) else {}
                except Exception:
                    return {}

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()

            def do_GET(self) -> None:
                if self.path.startswith("/api/status"):
                    auth = parent.store.auth
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "needRenew": bool(auth.need_renew),
                            "forceRenew": bool(auth.force_renew),
                            "authState": auth.auth_state,
                            "lastSyncAt": auth.last_sync_at,
                        },
                    )
                    return
                self._send_json(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                payload = self._read_json()
                if self.path.startswith("/api/sync-token"):
                    authorization = str(payload.get("authorization", "")).strip()
                    blade_auth = str(payload.get("bladeAuth", "")).strip()
                    home_url = str(payload.get("homeUrl", "")).strip()
                    source = str(payload.get("source", "firefox")).strip()
                    if not authorization and not blade_auth:
                        self._send_json(400, {"ok": False, "error": "missing_tokens"})
                        return
                    should_refresh = parent.store.update_tokens(
                        authorization=authorization,
                        blade_auth=blade_auth,
                        home_url=home_url,
                        source=source,
                    )
                    if should_refresh:
                        parent.on_token_synced()
                    self._send_json(200, {"ok": True})
                    return

                if self.path.startswith("/api/renew-result"):
                    status = str(payload.get("status", "")).strip()
                    detail = str(payload.get("detail", "")).strip()
                    parent.on_renew_result(status, detail)
                    self._send_json(200, {"ok": True})
                    return

                self._send_json(404, {"ok": False, "error": "not_found"})

        port = self.store.config.port or 28765
        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
