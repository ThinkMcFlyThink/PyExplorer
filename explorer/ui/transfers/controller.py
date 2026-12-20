"""
TransferUI - where the transfer panel lives, and keeping everything that
shows progress up to date.

* ONE TransferPanel for the whole app, shown in a pop-up window (default) or
  in a Transfers tab (Settings -> Transfers -> "Show transfers in"); the
  panel's button moves it between the two at any time.
* Shows itself when a transfer takes longer than a moment, or fails (Settings -> Transfers ->
  "Opens by itself"): a file moved to the next folder is done before a window could be read. It
  never takes the keyboard from what you are doing.
* While anything runs, a timer refreshes the panel, the tab's progress
  shading, the window title, and the taskbar/dock progress (ui/taskbar.py) -
  in both window and tab mode.
* Warns when a transfer did not start because it would not fit; reports how
  each transfer ended in the status bar; optionally hides the window when all
  is done (off by default).
* Asks before quitting while transfers are running.
"""
from __future__ import annotations

import time
from typing import Dict, Optional, Tuple

from PySide6.QtWidgets import QApplication

from ...core import transfer_model as tm
from ...core.events import Topics
from ...core.formatting import human_size, plural
from ..taskbar import create_taskbar_progress
from ..utility.hosted import PanelHost, PanelTab
from .panel import TransferPanel

POPUP_AFTER = 1.0                  # seconds a transfer runs before the window opens by itself


class TransferUI(PanelHost):
    KIND, TITLE = "transfers", "Transfers"
    WHERE, GEOMETRY = "transfers.show_in", "transfers.window_geometry"

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self._waiting: Dict[str, list] = {}      # id -> [transfer, since when]: running, not shown yet
        self.taskbar = create_taskbar_progress(ctx.main, windows=lambda: [ctx.main, self.window])
        self._unsub = ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, self._on_event)

    def make_panel(self) -> TransferPanel:
        return TransferPanel(self.ctx)

    def show(self, transfer: Optional[tm.Transfer] = None, activate: bool = True) -> None:
        if transfer is not None:
            self._ensure_panel().select(transfer)
        super().show(activate)

    # ==================================================================
    # Events from the engine
    # ==================================================================
    def _on_event(self, event: str, transfer: tm.Transfer) -> None:
        if event == "started":
            # Appear, but don't take the keyboard away from what the user is doing (Ctrl+J focuses it).
            if self.ctx.settings.get("transfers.popup", "long") == "always" or self._on_show():
                self.show(transfer, activate=False)
            else:
                self._waiting[transfer.id] = [transfer, time.monotonic()]
            if not self.timer.isActive():
                self.timer.start()
        elif event == "no_space":
            from .. import dialogs
            parent = self.window if self.window is not None and self.window.isVisible() else self.ctx.main
            dialogs.show_errors(parent, "Not enough space" if transfer.state == tm.NO_SPACE and
                                not transfer.done_bytes else "The drive is full", [transfer.message])
        elif event == "finished":
            self.ctx.transfer_log.dirty = True
            if self._waiting.pop(transfer.id, None) is not None and transfer.failed:
                self.show(transfer, activate=False)          # (what failed, and why)
            self.ctx.bus.publish(Topics.STATUS_MESSAGE, text=self.describe_end(transfer),
                                 level="info" if transfer.ok else "error")
            self._tick()
            if not self.ctx.transfer_log.active() and transfer.ok and \
                    self.ctx.settings.get("transfers.close_when_done", False) and \
                    self.window is not None and not self.in_tab:
                self.window.hide()

    def _on_show(self) -> bool:
        return self.tab is not None or (self.window is not None and self.window.isVisible())

    def _show_long_ones(self) -> None:
        """Transfers that turn out to take a while: now the window opens."""
        if not self._waiting or self.ctx.settings.get("transfers.popup", "long") == "problems":
            return
        now = time.monotonic()
        for transfer_id, waiting in list(self._waiting.items()):
            if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
                waiting[1] = now                             # (you are being asked something: that takes the time)
            elif now - waiting[1] >= POPUP_AFTER:
                del self._waiting[transfer_id]
                self.show(waiting[0], activate=False)

    @staticmethod
    def describe_end(t: tm.Transfer) -> str:
        c = t.counts()
        good = sum(c.get(k, 0) for k in tm.GOOD)
        text = f"{t.verb} {plural(good, 'file')} ({human_size(t.done_bytes)})"
        if t.title:                                          # (a sync, a merge: it may have renamed and removed as well)
            copied = c.get(tm.VERIFIED, 0) + c.get(tm.COPIED, 0)
            did = [f"{copied:,} copied ({human_size(t.done_bytes)})"] if copied else []
            did += [f"{c[state]:,} {word}" for state, word in ((tm.MOVED, "renamed"), (tm.REMOVED, "removed")) if c.get(state)]
            text = f"{t.verb} {t.title}: " + (", ".join(did) or "nothing to do")
        if t.done_bytes:
            text += f" at {human_size(t.average_speed)}/s"
        if t.state == tm.NO_SPACE:
            return t.message.split(". ")[0] + (f" - {text}" if good else "")
        if t.state == tm.CANCELLED:
            return f"Cancelled - {text}"
        if t.failed:
            return f"{text} - {t.failed:,} failed (see Transfers)"
        return text + (" - all verified" if t.verify and good else "")

    # ==================================================================
    # Progress everywhere (timer)
    # ==================================================================
    def overall(self) -> Tuple[Optional[float], bool, bool]:
        """(progress 0..1 or None, all paused, something failed) over running transfers."""
        active = self.ctx.transfer_log.active() if self.ctx.transfer_log else []
        if not active:
            return None, False, False
        total = sum(t.total_bytes for t in active)
        progress = (sum(t.done_bytes for t in active) / total) if total else \
            sum(t.progress for t in active) / len(active)
        return (max(0.0, min(1.0, progress)), all(t.state == tm.PAUSED for t in active),
                any(t.failed for t in active))

    def progress(self) -> Optional[float]:
        return self.overall()[0]

    def _tick(self) -> None:
        self._show_long_ones()
        progress, paused, error = self.overall()
        self.taskbar.set(progress, paused=paused, error=error)
        super()._tick()

    def confirm_quit(self) -> bool:
        active = self.ctx.transfer_log.active()
        if not active:
            return True
        from .. import dialogs
        n = len(active)
        if not dialogs.confirm(self.ctx.main, "Transfers running",
                               f"{n} transfer{'s are' if n != 1 else ' is'} still running.\n\n"
                               "Quit anyway? Files not copied yet will be marked \"not copied\".",
                               "Cancel transfers && quit", danger=True):
            return False
        for t in active:
            self.ctx.transfers.cancel(t)
        return True

    def shutdown(self) -> None:
        self.timer.stop()
        self.taskbar.set(None)
        self._unsub()


class TransfersTab(PanelTab):
    KIND, TITLE, SHAPE, HOST = TransferUI.KIND, TransferUI.TITLE, "transfer", "transfer_ui"
