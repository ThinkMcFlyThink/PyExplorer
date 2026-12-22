"""
DirectoryScanner - lists a folder in the background, and STREAMS the results.

Instead of waiting for the whole folder (which could be 100k files on a slow
network share), the worker hands on what it has every ``BATCH`` files or
``EVERY`` seconds, to be put in order and shown (core/folder_model.Arrivals).
The window stays responsive and the first files show up almost immediately.

Every scan has a CancelToken. Navigating away cancels the old scan, and
whatever is still on its way is silently dropped.
"""
from __future__ import annotations

import time
from typing import Any, Callable, List, Optional

from ..core.fileinfo import FileEntry
from ..core.folder_model import Arrivals, Listing
from ..core.pace import give_way
from ..core.tasks import CancelToken, TaskRunner

BATCH, EVERY = 500, 0.03


def stream_listing(fs, path: str, token: CancelToken, emit: Callable[[List[FileEntry]], None]) -> List[FileEntry]:
    """(Worker thread) Calls ``emit(batch)`` again and again. Returns the last ones."""
    batch: List[FileEntry] = []
    last = time.monotonic()
    for entry in fs.list_dir(path):
        batch.append(entry)
        now = time.monotonic()
        if len(batch) >= BATCH or now - last >= EVERY:
            token.check()
            give_way()
            emit(batch)
            batch, last = [], now
    return batch


class DirectoryScanner:
    def __init__(self, vfs, runner: TaskRunner) -> None:
        self._vfs = vfs
        self._runner = runner

    def scan(self, path: str, arrivals: Arrivals, on_done: Callable[[Optional[Listing]], None],
             on_error: Callable[[BaseException], None]) -> None:
        """Start listing ``path``. ``arrivals`` has it shown while it is read; ``on_done`` (UI thread) gets all of it."""
        def work() -> Optional[Listing]:
            try:
                return arrivals.whole(stream_listing(self._vfs.resolve(path), path, arrivals.token, arrivals.add))
            finally:
                self._runner.submit(arrivals.close, pool="rubbish")
        self._runner.submit(work, pool="io", token=arrivals.token, on_done=on_done, on_error=on_error)

    def list_all(self, path: str, on_done: Callable[[Any], None], on_error: Callable[[BaseException], None],
                 prepare: Callable[[List[FileEntry]], Any] = lambda entries: entries) -> None:
        """All of it at once (a folder opened in the tree, the breadcrumb's menus). ``on_done`` gets what ``prepare``
        - in the worker thread - makes of it."""
        self._runner.submit(lambda: prepare(list(self._vfs.resolve(path).list_dir(path))), pool="io",
                            on_done=on_done, on_error=on_error)
