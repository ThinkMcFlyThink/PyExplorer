"""
Answers the requests that reach the streaming address (stream_server.py): a file that was shared, or the part of it
that was asked for, read through PyExplorer's own connection. Loaded when the first file is streamed.
"""
from __future__ import annotations

import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

from .stream_server import parse_range

CHUNK = 512 * 1024


def server_for(owner) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Requests", (Requests,), {"owner": owner}))
    server.daemon_threads = True
    return server


class Requests(BaseHTTPRequestHandler):
    owner = None             # the StreamServer
    protocol_version = "HTTP/1.1"
    timeout = 900            # a connection left idle this long closes (players reconnect to seek)

    def log_message(self, fmt, *args) -> None:      # keep the console quiet
        pass

    def do_HEAD(self) -> None:
        self._serve(body=False)

    def do_GET(self) -> None:
        self._serve(body=True)

    def _serve(self, body: bool) -> None:
        parts = self.path.lstrip("/").split("/", 1)
        shared = self.owner.lookup(unquote(parts[0])) if parts and parts[0] else None
        if shared is None:
            self.send_error(404, "Not found")
            return
        path, size, name = shared
        content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        fs = self.owner.vfs.resolve(path)
        try:
            byte_range = parse_range(self.headers.get("Range"), size) if fs.can_seek else None
        except ValueError:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        start, end = byte_range if byte_range else (0, size - 1)
        length = max(0, end - start + 1)
        self.send_response(206 if byte_range else 200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        if fs.can_seek:
            self.send_header("Accept-Ranges", "bytes")
        if byte_range:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if not body or length == 0:
            return
        try:
            with fs.open_read(path) as fh:
                if start:
                    fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass                                  # the player stopped or jumped elsewhere: normal
        except OSError:
            self.close_connection = True
