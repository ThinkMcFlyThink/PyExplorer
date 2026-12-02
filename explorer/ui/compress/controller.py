"""
CompressUI - where the Compress panel lives (a window, or a Compress tab - its
button moves it, like Transfers), and the archives being made.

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

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ...core.events import Topics
from ...core.formatting import human_size
from ...core.tasks import Cancelled
from ...services import archives
from .panel import CompressPanel, _speed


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
            return os.path.basename(self.sources[0].rstrip("/\\"))
        return f"{len(self.sources)} items"

    def size_text(self) -> str:
        if self.state == "done" and self.created:
            return f"{human_size(self.total_bytes)} → {human_size(self.packed_size())}"
        return human_size(self.total_bytes) if self.total_bytes else ""

    def detail_text(self) -> str:
        label = archives.FORMATS.get(self.options.fmt, ("", "", False))[0]
        extra = " · password" if self.options.password else ""
        if self.options.split_mb:
            extra += f" · {self.options.split_mb} MB parts"
        if self.running:
            now = f"Now: {self.current} · " if self.current else ""
            return f"{now}{human_size(self.done_bytes)} of {human_size(self.total_bytes)} · {_speed(self)}"
        if self.state == "done":
            parts = len(self.created)
            return f"{label}{extra}" + (f" · {parts} parts" if parts > 1 else "") + f" · {_speed(self)}".rstrip(" ·")
        return self.message or label


class CompressWindow(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__(ctx.main, Qt.WindowType.Window)
        self.ctx = ctx
        self.setObjectName("CompressWindow")
        self.setWindowTitle("Compress")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._layout = layout
        geometry = ctx.settings.get("archives.window_geometry") or ""
        if not geometry or not self.restoreGeometry(QByteArray.fromBase64(geometry.encode())):
            self.resize(820, 620)

    def set_panel(self, panel) -> None:
        self._layout.addWidget(panel)
        panel.show()

    def closeEvent(self, event) -> None:
        self.ctx.settings.set("archives.window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        super().closeEvent(event)


class CompressUI:
    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.panel: Optional[CompressPanel] = None
        self.window: Optional[CompressWindow] = None
        self.tab = None
        self.records: List[CompressRecord] = []
        self.in_tab = ctx.settings.get("archives.compress_in", "window") == "tab"
        self.timer = QTimer(ctx.main)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._tick)

    # -- where the panel lives (as Transfers: ui/transfers/controller.py) --------------------------
    def _ensure_panel(self) -> CompressPanel:
        if self.panel is None:
            self.panel = CompressPanel(self.ctx)
            self.panel.mode_requested.connect(self.toggle_mode)
            self.panel.compress_requested.connect(lambda s, t, o: self.start(s, t, o, show=True))
        self.panel.set_mode_label(self.in_tab)
        return self.panel

    def show(self, paths: Optional[List[str]] = None, activate: bool = True) -> None:
        panel = self._ensure_panel()
        if paths:
            panel.set_sources([p for p in paths if "://" not in p])
        if self.in_tab:
            self._show_tab(activate)
        else:
            self._show_window(activate)
        panel.refresh()

    def _show_window(self, activate: bool) -> None:
        if self.window is None:
            self.window = CompressWindow(self.ctx)
        if self.panel.parent() is not self.window:
            self.window.set_panel(self.panel)
        if not self.window.isVisible():
            self.window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not activate)
            self.window.show()
        self.window.raise_()
        if activate:
            self.window.activateWindow()

    def _show_tab(self, activate: bool) -> None:
        if self.tab is None:
            self.ctx.main.panel_area.active_panel.open_utility("compress", activate=activate)   # -> adopt_tab
        elif activate:
            self.tab.panel.activate(self.tab.panel.tab_widget.indexOf(self.tab))

    def adopt_tab(self, tab) -> None:
        if self.tab is not None and self.tab is not tab:
            old, self.tab = self.tab, None
            old.panel.close_tab(old, remember=False)
        self.tab = tab
        self.in_tab = True
        tab.set_panel(self._ensure_panel())
        if self.window is not None:
            self.window.hide()

    def tab_closing(self, tab) -> None:
        if tab is not self.tab:
            return
        self.tab = None
        if self.panel is not None:
            self.panel.setParent(None)
        self.in_tab = self.ctx.settings.get("archives.compress_in", "window") == "tab"

    def toggle_mode(self) -> None:
        if self.in_tab:
            tab = self.tab
            self.in_tab = False
            self._show_window(True)
            if tab is not None:
                self.tab = None
                tab.panel.close_tab(tab, remember=False)
        else:
            self.in_tab = True
            if self.window is not None:
                self.window.hide()
            self._show_tab(True)
        if self.panel is not None:
            self.panel.set_mode_label(self.in_tab)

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
            text = f"Compressed {result.files:,} file{'s' if result.files != 1 else ''} into " \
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

    def overall(self) -> Optional[float]:
        running = [r for r in self.records if r.running]
        if not running:
            return None
        total = sum(r.total_bytes for r in running)
        return sum(r.done_bytes for r in running) / total if total else 0.0

    def _tick(self) -> None:
        if self.panel is not None and self.panel.isVisible():
            self.panel.refresh()
        if self.tab is not None:
            self.tab.panel.refresh_tab_label(self.tab)
            self.tab.panel.tab_bar.update()
        if self.overall() is None and self.timer.isActive():
            self.timer.stop()
