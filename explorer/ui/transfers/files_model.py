"""TransferFilesModel - one row per file/folder of a transfer, with its state:
a green tick when it arrived (and was verified), a red cross when it failed.
The row of a big file fills up while it is copied, and again while it is checked (FilesDelegate)."""
from __future__ import annotations

import time
from bisect import bisect_left
from typing import Optional

from PySide6.QtCore import QModelIndex, QRect, Qt
from PySide6.QtGui import QColor, QFont

from ...core import transfer_model as tm
from ...core.formatting import human_size
from ..table_rows import LongList
from ..views.cells import RIGHT_MIDDLE, CellDelegate
from .gauges import fill_row

# state -> (mark, palette colour)
MARKS = {
    tm.VERIFIED: ("✓", "ok"), tm.COPIED: ("✓", "ok"), tm.MOVED: ("✓", "ok"), tm.REMOVED: ("✓", "ok"),
    tm.FAILED: ("✗", "error"), tm.INSIDE_FAILED: ("✗", "error"), tm.VERIFY_FAILED: ("✗", "error"),
    tm.COPYING: ("↻", "accent"), tm.VERIFYING: ("⋯", "accent"),
    tm.PENDING: ("•", "fg_dim"), tm.SKIPPED: ("↷", "ansi_yellow"), tm.NOT_COPIED: ("–", "ansi_yellow"),
}
FILTERS = (("all", "All"), ("problems", "Problems"), ("done", "Done"), ("waiting", "Not done yet"))


def wanted(state: str, which: str) -> bool:
    if which == "problems":
        return state in tm.BAD or state in (tm.NOT_COPIED, tm.SKIPPED)
    if which == "done":
        return state in tm.GOOD
    if which == "waiting":
        return state not in tm.FINAL
    return True


class TransferFilesModel(LongList):
    COLUMNS = ["", "Name", "Size", "Status"]
    RIGHT = (2,)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.transfer: Optional[tm.Transfer] = None
        self.which = "all"
        self._again_at = 0.0                          # (see refresh)
        self._listed: object = None                   # the transfer's files when they were arranged last
        self._bold = QFont(ctx.app.font() if ctx.app else QFont())
        self._bold.setBold(True)

    def size(self) -> int:
        return len(self.transfer.files) if self.transfer is not None else 0

    def wanted(self):
        files, which = self.transfer.files if self.transfer is not None else (), self.which
        return None if which == "all" else lambda n: wanted(files[n].state, which)

    def key(self, number: int, column: int):
        f = self.transfer.files[number]
        if column == 1:
            return f.rel
        if column == 2:
            return None if f.is_dir else f.size
        return f.label if column == 3 else MARKS.get(f.state, ("?", ""))[0]

    def set_transfer(self, transfer: Optional[tm.Transfer]) -> None:
        self.transfer = transfer
        self._arrange_anew()

    def _arrange_anew(self) -> None:
        self._listed = self.transfer.files if self.transfer is not None else None
        self.arrange(another=True)

    def set_filter(self, which: str) -> None:
        self.which = which
        self.arrange()

    def refresh(self) -> None:
        """Called on a timer while the transfer runs: new rows, or others that belong here. (What the rows say is the
        panel's: table_rows.FreshRows.) Filtering or sorting a very long list takes a while, in which less is copied:
        then it is done less often."""
        now, active = time.monotonic(), self.transfer is not None and self.transfer.active
        if self.transfer is not None and self.transfer.files is not self._listed:
            self._arrange_anew()                      # (they go in another order now)
        elif self.which == "all" and self._sort is None or not active or self._arranging is None and now >= self._again_at:
            self.arrange()
            self._again_at = now + self.took * tm.COUNT_SHARE

    def look(self, row: int) -> tuple:
        """What a row says, for FreshRows."""
        f = self.file_at(row)
        return (f.state, f.done, f.error) if f is not None else ()

    def file_at(self, row: int):
        number = self.number(row)
        return self.transfer.files[number] if number >= 0 else None

    def row_of_current(self) -> int:
        """Row of the file being copied now (for "follow")."""
        at = self.transfer.at if self.transfer is not None else -1
        if self._shown is None:
            return at if at < self._count else -1
        if self._sort is None:                        # (filtered: where it is, or would be)
            return min(bisect_left(self._shown, at), self._count - 1) if at >= 0 else -1
        try:
            return self._shown.index(at)
        except ValueError:
            return -1

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        f = self.file_at(index.row())
        if f is None:
            return None
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return MARKS.get(f.state, ("?", ""))[0]
            if col == 1:
                return f.rel + ("/" if f.is_dir else "")
            if col == 2:
                return "" if f.is_dir else human_size(f.size)
            return f"{f.label}: {f.error}" if f.error else f.label
        if role == Qt.ItemDataRole.ForegroundRole and col in (0, 3):
            colour = MARKS.get(f.state, ("", "fg_dim"))[1]
            if col == 3 and f.state in tm.GOOD:
                colour = "fg_dim"
            return QColor(self.ctx.theme.palette.get(colour, "#888888"))
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col == 0:
                return int(Qt.AlignmentFlag.AlignCenter)
            if col == 2:
                return RIGHT_MIDDLE
        if role == Qt.ItemDataRole.ToolTipRole:
            where = [f.src] if f.action == "remove" else [f.dst] if f.action == "mkdir" else \
                [f"From: {f.src}", f"To: {f.dst}"]
            return "\n".join(line for line in (*where, f.label, f.error) if line)
        if role == Qt.ItemDataRole.FontRole and col == 0:
            return self._bold
        return None


class FilesDelegate(CellDelegate):
    """The file that is copied, or checked, has how far it is behind its row."""

    def __init__(self, view, files: TransferFilesModel) -> None:
        super().__init__(view, files.ctx)
        self._files = files

    def paint(self, painter, option, index) -> None:
        f = self._files.file_at(index.row())
        if f is not None and f.done and f.state in (tm.COPYING, tm.VERIFYING):
            painter.save()
            painter.setClipRect(option.rect)
            checking = f.state == tm.VERIFYING
            fill_row(painter, QRect(0, option.rect.top(), self._view.viewport().width(), option.rect.height()),
                     self._files.ctx.theme.palette, 1.0 if checking else f.part, f.part if checking else 0.0)
            painter.restore()
        super().paint(painter, option, index)
