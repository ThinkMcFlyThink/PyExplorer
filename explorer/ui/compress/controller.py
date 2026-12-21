"""
CompressUI - the Compress utility (a window or a tab, see ui/utility/hosted.py), and the
archives being made.

    show(paths)                          open the panel with these items filled in
    start(sources, target, options)      make an archive in the background

Each archive is a job (core/tasks): it shows in the status bar and the Activity
tab with Cancel. When it is done, the new archive goes into the History tab
(Undo removes it) and the folder refreshes.
"""
from __future__ import annotations

import os
import time
from typing import List, Optional

from ...core.events import Topics
from ...core.formatting import human_size, plural, time_left, time_taken
from ...core.paths import name_of
from ...core.tasks import Cancelled
from ...services import archives
from ..utility.hosted import PanelHost, PanelTab
from .panel import CompressPanel


class CompressRecord:
    _next = 1

    def __init__(self, sources: List[str], target: str, options: archives.CreateOptions) -> None:
        self.id = CompressRecord._next
        CompressRecord._next += 1
        self.sources = sources
        self.target = target
        self.options = options
        self.job = None
        self.state = "running"            # running | done | failed | cancelled
        self.done_bytes = 0
        self.total_bytes = 0
        self.current = ""
        self.started = time.time()
        self.ended: Optional[float] = None
        self.created: List[str] = []
        self.errors: List[str] = []
        self.message = ""

    @property
    def running(self) -> bool:
        return self.state == "running"

    @property
    def progress(self) -> float:
        if self.state == "done":
            return 1.0
        return self.done_bytes / self.total_bytes if self.total_bytes else 0.0

    def packed_size(self) -> int:
        total = 0
        for path in self.created:
            try:
                total += os.path.getsize(path)
            except OSError:
                pass
        return total

    def result(self) -> tuple:
        if self.state == "running":
            return "↻", f"{self.progress * 100:.0f} %", "accent"
        if self.state == "cancelled":
            return "–", "Cancelled", "fg_dim"
        if self.state == "failed":
            return "✗", self.message or "Failed", "error"
        packed = self.packed_size()
        ratio = f" ({packed / self.total_bytes:.0%} of the size)" if self.total_bytes and packed else ""
        if self.errors:
            return "✗", f"Done, {len(self.errors)} file(s) left out{ratio}", "ansi_yellow"
        return "✓", f"Done{ratio}", "ok"

    def from_text(self) -> str:
        if len(self.sources) == 1:
            return name_of(self.sources[0])
        return f"{len(self.sources)} items"

    def size_text(self) -> str:
        if self.state == "done" and self.created:
            return f"{human_size(self.total_bytes)} → {human_size(self.packed_size())}"
        return human_size(self.total_bytes) if self.total_bytes else ""

    def speed_text(self) -> str:
        """As " · 82 MB/s · 1 min 04 s so far, about 40 s left"."""
        took = (self.ended or time.time()) - self.started
        if took <= 0.5 or not self.done_bytes:
            return ""
        speed = self.done_bytes / took
        text = f" · {human_size(speed)}/s · {time_taken(took)}"
        if self.running and self.total_bytes:
            text += f" so far, {time_left((self.total_bytes - self.done_bytes) / speed)} left"
        return text

    def detail_text(self) -> str:
        label = archives.FORMATS.get(self.options.fmt, ("", "", False))[0]
        extra = " · password" if self.options.password else ""
        if self.options.split_mb:
            extra += f" · {self.options.split_mb} MB parts"
        if self.running:
            return f"{human_size(self.done_bytes)} of {human_size(self.total_bytes)}{self.speed_text()}"
        if self.state == "done":
            parts = len(self.created)
            return f"{label}{extra}" + (f" · {parts} parts" if parts > 1 else "") + self.speed_text()
        return self.message or label


class CompressUI(PanelHost):
    KIND, TITLE = "compress", "Compress"
    WHERE, GEOMETRY, SIZE = "archives.compress_in", "archives.window_geometry", (820, 620)

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.records: List[CompressRecord] = []

    def make_panel(self) -> CompressPanel:
        panel = CompressPanel(self.ctx)
        panel.compress_requested.connect(lambda s, t, o: self.start(s, t, o, show=True))
        return panel

    def show(self, paths: Optional[List[str]] = None, activate: bool = True) -> None:
        if paths:
            self._ensure_panel().set_sources([p for p in paths if "://" not in p])
        super().show(activate)

    # -- making archives ---------------------------------------------------------------------------
    def start(self, sources: List[str], target: str, options: archives.CreateOptions, show: bool = True) -> CompressRecord:
        ctx = self.ctx
        rec = CompressRecord(list(sources), target, options)
        self.records.append(rec)
        rec.job = job = ctx.jobs.start(f"Compressing {os.path.basename(target)}")
        job.kind = "compress"

        def progress(done: int, total: int, name: str) -> None:
            rec.done_bytes, rec.total_bytes = done, total
            if name:
                rec.current = name
            ctx.jobs.update(job, done / total if total else None, name or None)

        def work():
            try:
                return archives.create(sources, target, options, job.token, progress)
            finally:
                ctx.jobs.finish(job)

        def done(result: archives.Result) -> None:
            rec.state, rec.ended, rec.created, rec.errors = "done", time.time(), result.created, result.errors
            if not rec.total_bytes:
                rec.total_bytes = sum(os.path.getsize(p) for p in result.created if os.path.exists(p)) or 1
            ctx.bus.publish(Topics.FS_CHANGED, paths=[os.path.dirname(target)])
            ctx.history.record("create", [{"src": None, "dst": p, "dir": False} for p in result.created],
                               source=f"Compressed into {os.path.basename(target)}")
            packed = rec.packed_size()
            text = f"Compressed {plural(result.files, 'file')} into " \
                   f"{os.path.basename(result.created[0]) if result.created else os.path.basename(target)}" \
                   f" ({human_size(packed)})"
            if result.errors:
                text += f" · {len(result.errors)} left out (couldn't be read)"
            ctx.bus.publish(Topics.STATUS_MESSAGE, text=text, level="error" if result.errors else "info")
            self._tick()

        def failed(exc) -> None:
            rec.ended = time.time()
            if isinstance(exc, Cancelled):
                rec.state = "cancelled"
                ctx.bus.publish(Topics.STATUS_MESSAGE, text=f"Compressing {os.path.basename(target)} cancelled")
            else:
                rec.state, rec.message = "failed", str(exc)
                ctx.bus.publish(Topics.STATUS_MESSAGE, text=f"Can't make {os.path.basename(target)}: {exc}",
                                level="error")
            self._tick()

        ctx.runner.submit(work, pool="ops", on_done=done, on_error=failed)
        if show:
            self.show(activate=False)
        if not self.timer.isActive():
            self.timer.start()
        if self.panel is not None:
            self.panel.refresh()
        return rec

    def clear_finished(self) -> None:
        self.records = [r for r in self.records if r.running]

    def progress(self) -> Optional[float]:
        running = [r for r in self.records if r.running]
        if not running:
            return None
        total = sum(r.total_bytes for r in running)
        return sum(r.done_bytes for r in running) / total if total else 0.0


class CompressTab(PanelTab):
    KIND, TITLE, SHAPE, HOST = CompressUI.KIND, CompressUI.TITLE, "archive", "compress_ui"
