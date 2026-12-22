"""
Tests for streaming a file to another program (services/stream_server.py, stream_requests.py), with files of this computer
in place of a server's. (With a real share: test_open_remote.py.)

    python tests/test_streaming.py

1. All of a file, a part of it, only the question how large it is; an address nobody gave out; a part that isn't there.
2. A server whose files can't be read from the middle (FTP): all of it, and nothing is promised.
3. Nothing listens before the first file is shared, nor after it was stopped, and never beyond this computer.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from explorer.core.formatting import reason  # noqa: E402
from explorer.services import stream_server  # noqa: E402
from explorer.services.stream_server import StreamServer, parse_range  # noqa: E402
from explorer.vfs.ftp import FTPFileSystem  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


class OneWay(io.RawIOBase):
    """What FTP gives: from the start to the end."""

    def __init__(self, path):
        super().__init__()
        self._file = open(path, "rb")

    def readable(self):
        return True

    def readinto(self, buffer):
        return self._file.readinto(buffer)

    def close(self):
        self._file.close()
        super().close()

    def seek(self, *_where):
        raise io.UnsupportedOperation("seek")


class Files(LocalFileSystem):
    def open_read(self, path):
        opened.append(path)
        return OneWay(path) if not self.can_seek else super().open_read(path)


class Places:
    def __init__(self):
        self.fs = Files()

    def resolve(self, _path):
        return self.fs


def ask(url, method="GET", **headers):
    """(the answer's number, its headers, what is in it)"""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method=method), timeout=10) as answer:
            return answer.status, answer.headers, answer.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, b""


opened = []
data = os.urandom(1_500_000)
path = os.path.join(tempfile.mkdtemp(prefix="pyx-stream-"), "a film & more.mkv")
with open(path, "wb") as fh:
    fh.write(data)
places = Places()
server = StreamServer(places)

print("a file")
check(server._server is None, "nothing listens before there is something to share")
url = server.url_for(path)
check(url.startswith("http://127.0.0.1:") and url.endswith("/a%20film%20%26%20more.mkv") and len(url.split("/")[3]) >= 24,
      "an address on this computer only, that can't be guessed, with the file's name")
check(server.url_for(path) != url and server.url_for(path).split("/")[2] == url.split("/")[2], "another one each time, from the one server")
status, headers, got = ask(url)
check(status == 200 and got == data and headers["Content-Type"] == "video/x-matroska" and headers["Accept-Ranges"] == "bytes", "all of it")
for given, start, end in (("bytes=1000-1999", 1000, 1999), ("bytes=1499000-", 1_499_000, 1_499_999), ("bytes=-500", 1_499_500, 1_499_999),
                          ("bytes=700000-9999999", 700_000, 1_499_999)):
    status, headers, got = ask(url, Range=given)
    check(status == 206 and got == data[start:end + 1] and headers["Content-Range"] == f"bytes {start}-{end}/{len(data)}", f"a part of it: {given}")
check(ask(url, Range="bytes=0-1,5-6")[0] == 200, "several parts at once: all of it")
opened.clear()
status, headers, got = ask(url, "HEAD")
check(status == 200 and got == b"" and headers["Content-Length"] == str(len(data)) and not opened, "how large it is: the file isn't opened for that")
status, headers, got = ask(url, Range="bytes=9999999-")
check(status == 416 and headers["Content-Range"] == f"bytes */{len(data)}", "a part beyond its end: refused")
check(ask(url.rsplit("/", 2)[0] + "/guessed/a.mkv")[0] == 404 and ask(url.rsplit("/", 2)[0] + "/")[0] == 404, "an address nobody gave out: not found")
check(parse_range("bytes=5-2x", 9) is None and parse_range(None, 9) is None, "something else that isn't a part: all of it")

print("a file that can only be read from its start")
check(not FTPFileSystem.can_seek, "FTP (and FTPS) can't jump around in a file")
places.fs.can_seek = False
status, headers, got = ask(url, Range="bytes=1000-1999")
check(status == 200 and got == data and headers["Accept-Ranges"] is None and headers["Content-Range"] is None,
      "a part asked for: all of it, and no word that parts can be had")
places.fs.can_seek = True

print("in the end")
stream_server.MAX_SHARED, kept = 3, stream_server.MAX_SHARED
last = [server.url_for(path) for _ in range(3)]
check(ask(url, "HEAD")[0] == 404 and all(ask(one, "HEAD")[0] == 200 for one in last), "the oldest addresses stop working when there are very many")
stream_server.MAX_SHARED = kept
server.stop()
try:
    ask(last[0])
    answered = True
except OSError:
    answered = False
check(not answered, "stopped: nobody answers any more")

print("why something failed")
missing = os.path.join(os.path.dirname(path), "nothing here")
try:
    open(missing)
except OSError as exc:
    check(reason(exc) == exc.strerror and missing not in reason(exc) and "[" not in reason(exc), f"in the system's words: {reason(exc)}")
check(reason(ValueError("no such thing")) == "no such thing" and reason(OSError("The disk is gone")) == "The disk is gone" and
      reason(KeyError()) == "KeyError", "...in the program's, or at least by its name")

print("\nAll streaming tests passed.")
sys.stdout.flush()
os._exit(0)
