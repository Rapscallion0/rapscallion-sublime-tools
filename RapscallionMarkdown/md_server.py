# -*- coding: utf-8 -*-
"""Zero-dependency localhost HTTP + SSE server for live Markdown browser preview.

Uses Python 3.8's standard library ThreadingHTTPServer and Server-Sent Events
(EventSource) to push live edits from Sublime Text 4 to the user's browser
with no full-page reloads and no external dependencies.
"""

import html
import inspect
import json
import mimetypes
import os
import queue
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional, Set
from urllib.parse import parse_qs, unquote, urlparse

from .md_shell import build_live_shell_template


_MAX_TOGGLE_BODY_BYTES = 4096
_MAX_SSE_QUEUE_SIZE = 64

_SHELL_HTML = build_live_shell_template()

_PLACEHOLDER_RE = re.compile(r"__INITIAL_TITLE__|__INITIAL_HTML__|__INITIAL_TABLE_CONTROLS__")


class MarkdownPreviewServer:
    """Singleton localhost HTTP + SSE server for live Markdown preview."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._clients: Set[queue.Queue] = set()
        self._state: Dict[str, object] = {
            "html": "<p><em>Waiting for Markdown content...</em></p>",
            "title": "Markdown Preview",
            "source_path": "",
            "view_id": None,
            "cursor_line": 0,
            "allowed_roots": [],
            "sync_scroll": True,
            "highlight_cursor": True,
            "table_controls": True,
        }
        self._on_toggle_task: Optional[Callable] = None

    def set_toggle_task_callback(self, cb: Callable) -> None:
        self._on_toggle_task = cb

    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._server is not None

    def get_url(self) -> Optional[str]:
        with self._lock:
            if not self._running or not self._server:
                return None
            host, port = self._server.server_address
            return f"http://{host}:{port}/"

    def start(self) -> str:
        with self._lock:
            if self._running and self._server:
                host, port = self._server.server_address
                return f"http://{host}:{port}/"

            manager = self

            class _Handler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    return

                def do_GET(self):
                    parsed = urlparse(self.path)
                    if parsed.path == "/":
                        manager._handle_index(self)
                    elif parsed.path == "/events":
                        manager._handle_sse(self)
                    elif parsed.path == "/asset":
                        manager._handle_asset(self, parsed.query)
                    else:
                        self.send_error(404, "Not Found")

                def do_POST(self):
                    parsed = urlparse(self.path)
                    if parsed.path == "/action/toggle_task":
                        manager._handle_toggle_task(self)
                    else:
                        self.send_error(404, "Not Found")

            self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            self._server.daemon_threads = True
            self._running = True
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            host, port = self._server.server_address
            return f"http://{host}:{port}/"

    def stop(self) -> None:
        with self._lock:
            self._running = False
            srv = self._server
            self._server = None
            clients = list(self._clients)
            self._clients.clear()

        for q in clients:
            try:
                while q.full():
                    q.get_nowait()
                q.put_nowait(None)
            except Exception:
                pass

        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass

    def _enqueue_broadcast(self, clients: List[queue.Queue], encoded: str) -> None:
        for q in clients:
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass
                q.put_nowait(encoded)
            except Exception:
                pass

    def publish(
        self,
        html_fragment: str,
        title: str,
        source_path: str = "",
        cursor_line: int = 0,
        allowed_roots: Optional[List[str]] = None,
        view_id: Optional[int] = None,
        sync_scroll: bool = True,
        highlight_cursor: bool = True,
        table_controls: bool = True,
    ) -> None:
        payload = {
            "type": "full",
            "html": html_fragment,
            "title": title,
            "cursor_line": cursor_line,
            "sync_scroll": bool(sync_scroll),
            "highlight_cursor": bool(highlight_cursor),
            "table_controls": bool(table_controls),
        }
        encoded = json.dumps(payload)
        with self._lock:
            self._state["html"] = html_fragment
            self._state["title"] = title
            self._state["source_path"] = source_path
            self._state["view_id"] = view_id
            self._state["cursor_line"] = cursor_line
            self._state["allowed_roots"] = allowed_roots or []
            self._state["sync_scroll"] = bool(sync_scroll)
            self._state["highlight_cursor"] = bool(highlight_cursor)
            self._state["table_controls"] = bool(table_controls)
            clients = list(self._clients)

        self._enqueue_broadcast(clients, encoded)

    def publish_cursor(
        self,
        cursor_line: int,
        sync_scroll: bool = True,
        highlight_cursor: bool = True,
    ) -> None:
        """Broadcast lightweight cursor position updates without triggering full DOM replacement."""
        payload = {
            "type": "cursor",
            "cursor_line": int(cursor_line),
            "sync_scroll": bool(sync_scroll),
            "highlight_cursor": bool(highlight_cursor),
        }
        encoded = json.dumps(payload)
        with self._lock:
            self._state["cursor_line"] = int(cursor_line)
            self._state["sync_scroll"] = bool(sync_scroll)
            self._state["highlight_cursor"] = bool(highlight_cursor)
            clients = list(self._clients)

        self._enqueue_broadcast(clients, encoded)

    def _handle_index(self, handler: BaseHTTPRequestHandler) -> None:
        with self._lock:
            initial_html = str(self._state.get("html", ""))
            initial_title = html.escape(str(self._state.get("title", "Markdown Preview")))
            initial_table_controls = "true" if self._state.get("table_controls", True) else "false"

        # Single-pass replacement ensures __INITIAL_HTML__ inside a title cannot expand twice
        def _sub(m):
            tok = m.group(0)
            if tok == "__INITIAL_TITLE__":
                return initial_title
            if tok == "__INITIAL_TABLE_CONTROLS__":
                return initial_table_controls
            return initial_html

        page = _PLACEHOLDER_RE.sub(_sub, _SHELL_HTML)
        body = page.encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(body)

    def _handle_sse(self, handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Connection", "keep-alive")
        handler.end_headers()

        q: queue.Queue = queue.Queue(maxsize=_MAX_SSE_QUEUE_SIZE)
        with self._lock:
            self._clients.add(q)
            initial_payload = json.dumps({
                "initial": True,
                "html": self._state.get("html", ""),
                "title": self._state.get("title", "Markdown Preview"),
                "cursor_line": self._state.get("cursor_line", 0),
                "sync_scroll": self._state.get("sync_scroll", True),
                "highlight_cursor": self._state.get("highlight_cursor", True),
                "table_controls": self._state.get("table_controls", True),
            })

        try:
            handler.wfile.write(f"data: {initial_payload}\n\n".encode("utf-8"))
            handler.wfile.flush()

            while True:
                with self._lock:
                    if not self._running:
                        break
                try:
                    msg = q.get(timeout=15.0)
                    if msg is None:
                        break
                    handler.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                    handler.wfile.flush()
                except queue.Empty:
                    handler.wfile.write(b": keepalive\n\n")
                    handler.wfile.flush()
        except Exception:
            pass
        finally:
            with self._lock:
                self._clients.discard(q)

    def _validate_localhost_post(self, handler: BaseHTTPRequestHandler) -> bool:
        srv = self._server
        port = srv.server_address[1] if srv else None
        host_hdr = (handler.headers.get("Host") or "").strip().lower()
        if port is not None and host_hdr not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False

        origin = (handler.headers.get("Origin") or "").strip()
        if origin:
            parsed = urlparse(origin)
            if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost"):
                return False
            if port is not None and parsed.port != port:
                return False
        return True

    def _handle_toggle_task(self, handler: BaseHTTPRequestHandler) -> None:
        if not self._validate_localhost_post(handler):
            handler.send_error(403, "Forbidden Origin")
            return
        try:
            length = int(handler.headers.get("Content-Length", "0"))
            if length < 0:
                handler.send_error(400, "Bad Request")
                return
            if length > _MAX_TOGGLE_BODY_BYTES:
                handler.send_error(413, "Payload Too Large")
                return
            raw = handler.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            line = int(data.get("line", 0))
            with self._lock:
                source_path = str(self._state.get("source_path", ""))
                view_id = self._state.get("view_id")
            if line > 0 and self._on_toggle_task:
                try:
                    argc = len(inspect.signature(self._on_toggle_task).parameters)
                except Exception:
                    argc = 2
                if argc >= 3:
                    self._on_toggle_task(line, source_path, view_id)
                else:
                    self._on_toggle_task(line, source_path)
            resp = b'{"ok":true}'
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(resp)))
            handler.end_headers()
            handler.wfile.write(resp)
        except Exception:
            handler.send_error(400, "Bad Request")

    def _handle_asset(self, handler: BaseHTTPRequestHandler, query: str) -> None:
        params = parse_qs(query, keep_blank_values=False)
        rel_path = unquote((params.get("path") or [""])[0])
        if not rel_path:
            handler.send_error(404, "Not Found")
            return

        with self._lock:
            source_path = str(self._state.get("source_path", ""))
            roots = list(self._state.get("allowed_roots", []))

        candidate_bases: List[str] = []
        if source_path:
            candidate_bases.append(os.path.dirname(os.path.abspath(source_path)))
        for r in roots:
            if r:
                candidate_bases.append(os.path.abspath(r))

        resolved: Optional[str] = None
        for base in candidate_bases:
            base_real = os.path.normcase(os.path.realpath(base))
            target_real = os.path.normcase(os.path.realpath(os.path.join(base_real, rel_path)))
            try:
                in_base = (os.path.commonpath([base_real, target_real]) == base_real) and (target_real != base_real)
            except ValueError:
                in_base = False
            if in_base and os.path.isfile(target_real):
                resolved = os.path.realpath(os.path.join(os.path.realpath(base), rel_path))
                break

        if not resolved:
            handler.send_error(404, "Asset Not Found")
            return

        ctype, _ = mimetypes.guess_type(resolved)
        ctype = ctype or "application/octet-stream"
        try:
            with open(resolved, "rb") as f:
                data = f.read()
            handler.send_response(200)
            handler.send_header("Content-Type", ctype)
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
        except Exception:
            handler.send_error(500, "Read Error")
