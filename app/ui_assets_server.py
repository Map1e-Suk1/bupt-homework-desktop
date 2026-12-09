from __future__ import annotations

import mimetypes
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


class UIAssetServer:
    """Serve static frontend assets, bundled fonts, and cached assignment images over 127.0.0.1."""

    def __init__(self, project_dir: Path, data_dir: Path | None = None) -> None:
        self.project_dir = project_dir.resolve()
        self.web_dir = (self.project_dir / "app" / "web").resolve()
        self.fonts_dir = (self.project_dir / "assets" / "fonts").resolve()
        resolved_data = data_dir.resolve() if data_dir is not None else (self.project_dir / "data").resolve()
        self.image_cache_dir = (resolved_data / "image_cache").resolve()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def start(self) -> int:
        if self._server is not None:
            return self.port

        web_dir = self.web_dir
        fonts_dir = self.fonts_dir
        image_cache_dir = self.image_cache_dir

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def _serve_file(self, root: Path, rel: str, cache_sec: int = 0) -> None:
                clean = unquote(rel).lstrip("/\\")
                if not clean:
                    self.send_error(404)
                    return
                try:
                    target = (root / clean).resolve()
                    if not target.is_relative_to(root) or not target.is_file():
                        self.send_error(404)
                        return
                except Exception:
                    self.send_error(404)
                    return

                suffix = target.suffix.lower()
                if suffix == ".html":
                    ctype = "text/html; charset=utf-8"
                elif suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                elif suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif suffix == ".ttf":
                    ctype = "font/ttf"
                elif suffix == ".otf":
                    ctype = "font/otf"
                else:
                    ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"

                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                if cache_sec > 0:
                    self.send_header("Cache-Control", f"public, max-age={cache_sec}")
                else:
                    self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                path = urlsplit(self.path).path
                if path.startswith("/fonts/"):
                    self._serve_file(fonts_dir, path[len("/fonts/"):], cache_sec=86400)
                    return
                if path.startswith("/image_cache/"):
                    self._serve_file(image_cache_dir, path[len("/image_cache/"):], cache_sec=3600)
                    return
                rel = path.lstrip("/") or "board.html"
                self._serve_file(web_dir, rel, cache_sec=0)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def url(self, route: str) -> str:
        clean = route.lstrip("/")
        return f"http://127.0.0.1:{self.port}/{clean}"

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self.port = 0
