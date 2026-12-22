"""
What is kept between sessions, written safely.

    JsonStore   one JSON file: settings, sidebar categories, folder colours, the session, network connections...
    RowStore    long lists that belong to the entries of such a file, each in a file of its own beside it
    Writer      writes all of it, in a thread of its own while the app runs

Every file is written "atomically": to a temporary file first, which then takes the old one's place. If the computer
crashes mid-save, you keep the old file instead of a half-written, corrupt one.

The window never waits for the disk: one that is busy with a big copy can take a second for the smallest file. And as
Python's JSON encoder lets no other thread run before it is through, long lists are given to it in parts (json_pieces).
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, List, Optional, Set

log = logging.getLogger(__name__)

AT_ONCE = 500                      # so many entries of a list are turned into text in one go: a millisecond or so
STRAY = 24 * 3600                  # seconds: a file of rows that belongs to nothing goes after a day


class Writer:
    """One thing after the other, in the order it was asked for. Until ``start()`` - and after ``finish()``, when the
    app closes - it is written at once, by whoever asks."""

    def __init__(self) -> None:
        self._pool: Optional[ThreadPoolExecutor] = None

    def start(self) -> None:
        self._pool = self._pool or ThreadPoolExecutor(max_workers=1, thread_name_prefix="saving")

    def put(self, job: Callable[[], None]) -> None:
        if self._pool is None:
            job()
        else:
            self._pool.submit(self._run, job)

    def finish(self) -> None:
        """Waits until everything is written."""
        pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown()

    @staticmethod
    def _run(job: Callable[[], None]) -> None:
        try:
            job()
        except Exception:  # noqa: BLE001 - (nobody is waiting for it: and the next one is tried all the same)
            log.exception("Saving failed")


class JsonStore:
    def __init__(self, path: Path | str, writer: Optional[Writer] = None) -> None:
        self.path = Path(path)
        self.writer = writer or Writer()
        self._written: Optional[str] = None                # what the file says, if this session wrote it

    def load(self, default: Any = None) -> Any:
        """Return the file's data, or ``default`` if missing or unreadable."""
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            log.exception("Could not read %s - using defaults", self.path)
            # Keep the broken file around for inspection instead of overwriting it.
            try:
                os.replace(self.path, self.path.with_suffix(self.path.suffix + ".broken"))
            except OSError:
                pass
            return default

    def save(self, data: Any) -> None:
        """Write ``data`` as it is now, unless that is what the file says already."""
        text = json.dumps(data, indent=2, ensure_ascii=False)
        self.writer.put(lambda: self._write(text))

    def save_long(self, make: Callable[[], Any]) -> None:
        """The same for long lists: ``make()`` is called by the thread that writes (what it returns must not change
        any more - make copies of what might)."""
        self.writer.put(lambda: self.write_long(make()))

    def write_long(self, data: Any) -> None:
        """At once: for what is done in the writer's thread anyway."""
        write_file(self.path, json_pieces(data))

    def remove(self) -> None:
        self.writer.put(lambda: self.path.unlink(missing_ok=True))

    def _write(self, text: str) -> None:
        if text != self._written or not self.path.exists():
            self._written = None
            write_file(self.path, (text,))
            self._written = text


class RowStore:
    """Lists of rows, by name (letters and digits). A line of such a file is a list of up to ``AT_ONCE`` rows. (Called by
    the thread that writes, but for ``read``.)"""

    def __init__(self, folder: Path | str) -> None:
        self.folder = Path(folder)
        self.known: Set[str] = set()                       # those this session has to do with
        self._looked = False

    def _path(self, name: str) -> Path:
        return self.folder / f"{name}.jsonl"

    def write(self, name: str, rows: Iterable[list]) -> None:
        self.known.add(name)
        rows = iter(rows)
        write_file(self._path(name), (_text(part) + "\n" for part in iter(lambda: list(islice(rows, AT_ONCE)), [])))

    def read(self, name: str) -> List[list]:
        try:
            with open(self._path(name), "r", encoding="utf-8") as fh:
                return [row for line in fh for row in json.loads(line)]
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            log.exception("Could not read the list %s", name)
            return []

    def keep_only(self, names: Set[str]) -> None:
        """The others go: at once if they are this session's, else after a day (PyExplorer may be open twice)."""
        gone = [self._path(name) for name in self.known - names]
        self.known &= names
        if not self._looked:
            self._looked = True
            wanted = {self._path(name).name for name in names}
            try:
                with os.scandir(self.folder) as found:       # (also what was being written in a crash)
                    gone += [Path(e.path) for e in found if e.name not in wanted and e.stat().st_mtime < time.time() - STRAY]
            except OSError:
                pass
        for path in gone:
            path.unlink(missing_ok=True)


def write_file(path: Path, pieces: Iterable[str]) -> None:
    """Write a file of this text, atomically (temp file + rename). Only this user can read it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.writelines(pieces)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def json_pieces(value: Any) -> Iterator[str]:
    """``value`` as JSON, piece by piece, however long the lists in it are."""
    if isinstance(value, dict):
        yield "{"
        for n, (key, inner) in enumerate(value.items()):
            yield f"{',' if n else ''}{_text(str(key))}:"
            yield from json_pieces(inner)
        yield "}"
    elif isinstance(value, list):
        yield "["
        part: list = []
        weight, comma = 0, ""
        for one in value:
            its = _weight(one)
            if part and weight + its > AT_ONCE:
                yield comma + _text(part)[1:-1]
                part, weight, comma = [], 0, ","
            if its > AT_ONCE:
                yield comma
                yield from json_pieces(one)
                comma = ","
            else:
                part.append(one)
                weight += its
        yield (comma + _text(part)[1:-1] if part else "") + "]"
    else:
        yield _text(value)


def _weight(entry: Any) -> int:
    """How many entries it comes to, with those of the lists in it."""
    return 1 + sum(len(v) for v in entry.values() if isinstance(v, (list, dict))) if isinstance(entry, dict) else 1


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
