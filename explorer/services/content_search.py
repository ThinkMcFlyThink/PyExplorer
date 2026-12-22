"""
content_search - does a file contain some text? (the Search tab's "Containing")

    matcher = ContentMatcher("invoice 2024", case_sensitive=False)
    snippet = matcher.match_local("/home/me/notes.txt")   # None, or the matching line

A file is read a piece at a time, and ONE regular expression runs over each piece in C: no going line by line in Python.
(Not over the whole file, though: nothing else in the program gets on meanwhile. The window stood still for a second
with a large one, and as long as the disk took.) Plain text is looked for as it is first, which is ten times as fast.

Text is matched as UTF-8 bytes. Case-insensitive matching also handles
accented letters in what you type (é matches É). Files that look binary (a
zero byte near the start) are skipped unless asked otherwise - they are
rarely what you want and can be huge.
"""
from __future__ import annotations

import os
import re
import stat as stat_mod
from typing import Callable, Optional

from ..core.pace import give_way

SNIFF = 4096                      # how much of the start is checked for "binary"
CHUNK = 256 * 1024                # read at a time: 3 ms for an expression
FAR = 1024 * 1024                 # ...from a server
AROUND = 2048                     # what an expression looks at before and after a match, and the line that is shown
LONGEST = 64 * 1024               # a longer match (of an expression) may not be found
SNIPPET = 120                     # characters of context shown in the results


class ContentMatcher:
    def __init__(self, text: str, case_sensitive: bool = False, regex: bool = False,
                 whole_word: bool = False, max_bytes: int = 200 * 1024 * 1024,
                 include_binary: bool = False) -> None:
        self.max_bytes = max_bytes
        self.include_binary = include_binary
        self.plain: Optional[bytes] = None        # the text itself, looked for before the expression is
        self.fold = not case_sensitive            # (...in lower case)
        if regex:
            body = text.encode("utf-8")
            flags = 0 if case_sensitive else re.IGNORECASE
        else:
            body = _literal_bytes(text, case_sensitive)
            flags = 0
            if case_sensitive or text.isascii():
                self.plain = (text if case_sensitive else text.lower()).encode("utf-8")
        if whole_word:
            body = rb"(?<![A-Za-z0-9_])(?:" + body + rb")(?![A-Za-z0-9_])"
        self.regex = re.compile(body, flags | re.MULTILINE)   # raises re.error on a bad regex
        self.overlap = LONGEST if regex else len(text.encode("utf-8")) * 4     # as long as a match can be

    def match_local(self, path: str, token=None) -> Optional["Snippet"]:
        """The matching line (shortened), or None. Never raises."""
        try:
            st = os.stat(path)
            if not stat_mod.S_ISREG(st.st_mode) or not 0 < st.st_size <= self.max_bytes:
                return None
            with open(path, "rb", 0) as fh:
                return self._look(fh.read, st.st_size, CHUNK, token)
        except (OSError, ValueError):
            return None

    def match_stream(self, fs, path: str, size: int, token=None) -> Optional["Snippet"]:
        """The same for a file on another file system (SFTP, SMB, FTP...)."""
        if not 0 < size <= self.max_bytes:
            return None
        try:
            with fs.open_read(path) as fh:
                return self._look(fh.read, size, FAR, token)
        except (OSError, ValueError, EOFError):
            return None

    def _look(self, read: Callable[[int], bytes], size: int, piece: int, token) -> Optional["Snippet"]:
        data = read(min(piece, size))
        if not self.include_binary and b"\0" in data[:SNIFF]:
            return None
        got, at = len(data), 0
        while True:
            more = read(min(piece, size - got)) if data and got < size else b""
            m = self._find(data, at)
            if m is not None and (not more or m.end() + AROUND <= len(data) or m.end() - m.start() > LONGEST):
                return _snippet(data, m.start(), m.end())
            if not more or token is not None and token.cancelled:
                return None
            # What the next match can begin in stays, and what is before it. (One near the end is looked at again,
            # with what comes after it: "for" isn't a word of its own if "mat" follows.)
            begins = m.start() if m is not None else max(at, len(data) - self.overlap)
            cut = max(0, begins - AROUND)
            data, at, got = data[cut:] + more, begins - cut, got + len(more)
            give_way()

    def _find(self, data: bytes, at: int) -> "Optional[re.Match]":
        if self.plain is not None:
            at = (data.lower() if self.fold else data).find(self.plain, at)
            if at < 0:
                return None
        return self.regex.search(data, at)


def _literal_bytes(text: str, case_sensitive: bool) -> bytes:
    """A bytes regex for ``text`` taken literally. Case-insensitive: every
    letter becomes [xX] in UTF-8, so accented letters work too (Python's
    re.IGNORECASE on bytes only knows A-Z)."""
    if case_sensitive:
        return re.escape(text.encode("utf-8"))
    out = []
    for ch in text:
        lo, up = ch.lower(), ch.upper()
        if lo == up or len(lo) != 1 or len(up) != 1:
            out.append(re.escape(ch.encode("utf-8")))
        else:
            out.append(b"(?:" + re.escape(lo.encode("utf-8")) + b"|" + re.escape(up.encode("utf-8")) + b")")
    return b"".join(out)


class Snippet(str):
    """The matching line (a plain str) that also knows where the match is in it:
    ``snippet[snippet.start:snippet.end]`` is the matched text (shown in bold)."""
    start: int = 0
    end: int = 0

    def __new__(cls, text: str, start: int, end: int) -> "Snippet":
        obj = super().__new__(cls, text)
        obj.start = max(0, min(len(text), start))
        obj.end = max(obj.start, min(len(text), end))
        return obj


def _snippet(data, start: int, end: int) -> Snippet:
    """The line around a match, shortened to about SNIPPET characters, keeping
    the match visible - and remembering where in it the match is."""
    line_start = data.rfind(b"\n", max(0, start - 2000), start) + 1
    line_end = data.find(b"\n", end, end + 2000)
    if line_end < 0:
        line_end = min(len(data), end + 2000)
    decode = lambda b: bytes(b).decode("utf-8", "replace").replace("\t", " ")   # noqa: E731
    before = decode(data[line_start:start])
    match = decode(data[start:end])
    after = decode(data[end:line_end])
    before = before.lstrip()
    after = after.rstrip("\r ").rstrip()
    if len(before) + len(match) + len(after) > SNIPPET:
        if len(before) > 24:                          # a little context before the match, then the match
            before = "…" + before[-24:]
        room = max(0, SNIPPET - len(before) - len(match))
        if len(after) > room:
            after = after[:room] + "…"
    text = before + match + after
    return Snippet(text, len(before), len(before) + len(match))
