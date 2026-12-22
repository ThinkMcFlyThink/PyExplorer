"""
FileGroups - the list on the Files page: a heading for each group of duplicates, its copies under it, and which of them
are ticked. In every group at least one copy stays unticked, whoever asks for what.

    show_groups(groups)         the groups found, with nothing ticked
    heads()                     their headings, as listed: Head.found, .copies, .ticked
    tick(which, heads)          tick these copies and no others: ``which(head)`` says the paths, for each of ``heads`` (or
                                all). False if that was all copies of a group: one stays
    ticked()                    the ticked copies of all groups
    forget()                    some copies are gone (FilesResult.forget): their rows go, the ticks stay
    toggled                     a tick box was clicked: (head, copy)

There can be thousands of them. So the rows are made without anything in them, and say what they show when they are
asked - which is only when they are seen. (A model written in Python would do the same, but Qt asks it for the parent
of every selected row, many times over: with all of 5,000 groups selected that took 45 seconds.)
"""
from __future__ import annotations

from typing import Callable, Collection, Iterable, List, Optional, Set

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QAbstractItemView, QTreeWidget, QTreeWidgetItem

from ...core.fileinfo import FileEntry
from ...core.formatting import human_size
from ...services import duplicates as dup
from ..columns import SORT_ROLE
from ..table_rows import select_all_rows
from ..views.cells import right_columns
from .common import colours, long_date

COLUMNS = ["Name", "Folder", "Size", "Modified", "Note"]
NAME, FOLDER, SIZE, WHEN, NOTE = range(5)
_RIGHT = (Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter).value
_TEXT, _ALIGNMENT, _INK, _FONT, _ICON, _TICK = (getattr(Qt.ItemDataRole, name + "Role") for name in (
    "Display", "TextAlignment", "Foreground", "Font", "Decoration", "CheckState"))
_PLAIN = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemNeverHasChildren
_TICKABLE = _PLAIN | Qt.ItemFlag.ItemIsUserCheckable
_CHECKED, _UNCHECKED = Qt.CheckState.Checked.value, Qt.CheckState.Unchecked.value

Which = Callable[["Head"], Collection[str]]


class Head(QTreeWidgetItem):
    """A group of files that are the same."""
    __slots__ = ("found", "ticked")

    def __init__(self, found: dup.FileGroup) -> None:
        super().__init__()
        self.found = found
        self.ticked: Set[str] = set()                        # paths
        self.fill()

    def fill(self) -> None:
        self.takeChildren()
        self.addChildren([Copy(c) for c in self.found.copies])

    @property
    def copies(self) -> List[dup.FileCopy]:
        """In the order shown."""
        return [self.child(n).copy for n in range(self.childCount())]

    @property
    def real(self) -> List[dup.FileCopy]:
        """Without hard links: they are the same file, not a copy, and can't be ticked."""
        return [c for c in self.copies if not c.link_of]

    def tick(self, paths: Collection[str]) -> bool:
        real = [c.path for c in self.real]
        self.ticked = {path for path in real if path in paths}
        if len(self.ticked) < len(real):
            return True
        self.ticked.discard(real[0])
        return False

    def data(self, column: int, role: int):
        found = self.found
        if role == _TEXT:
            if column == NAME:
                return f"{found.copies[0].name} · {len([c for c in found.copies if not c.link_of])} copies"
            if column == FOLDER:
                return f"{human_size(found.wasted)} can be freed"
            return human_size(found.size) if column == SIZE else "✓ Content" if column == NOTE else ""
        if role == _FONT:
            return self.treeWidget().bold
        if role == _INK:
            return self.treeWidget().inks[0] if column == NOTE else None
        if role == SORT_ROLE:                                # (by what the group is about)
            return found.wasted if column == FOLDER else found.size if column == SIZE else \
                max(c.mtime for c in found.copies) if column == WHEN else None
        return _RIGHT if role == _ALIGNMENT and column == SIZE else None


class Copy(QTreeWidgetItem):
    __slots__ = ("copy",)

    def __init__(self, copy: dup.FileCopy) -> None:
        super().__init__()
        self.copy = copy
        self.settle()

    def settle(self) -> None:
        """A hard link has no tick box. (Once the file it is a link of is gone, it is the file.)"""
        self.setFlags(_PLAIN if self.copy.link_of else _TICKABLE)

    def data(self, column: int, role: int):
        copy = self.copy
        if role == _TEXT:
            if column == NAME:
                return copy.name
            if column == FOLDER:
                return copy.folder
            if column == SIZE:
                return human_size(copy.size)
            return long_date(copy.mtime) if column == WHEN else self._note()
        if role == _INK:
            if copy.link_of or column == NOTE:
                return self.treeWidget().inks[copy.link_of != "" or copy.path in self.parent().ticked]
            return None
        if column == NAME:
            if role == _ICON:
                return self.treeWidget().ctx.icons.file(FileEntry(copy.name, copy.path, "", False, copy.size))
            if role == _TICK and not copy.link_of:
                return _CHECKED if copy.path in self.parent().ticked else _UNCHECKED
        elif column == SIZE:
            return _RIGHT if role == _ALIGNMENT else copy.size if role == SORT_ROLE else None
        elif column == WHEN and role == SORT_ROLE:
            return copy.mtime
        return None

    def _note(self) -> str:
        head = self.parent()
        if self.copy.link_of:
            return "hard link (the same file)"
        if self.copy.path not in head.ticked:
            return "Keep"
        return "different name" if self.copy.name != head.found.copies[0].name else ""

    def setData(self, column: int, role: int, value) -> None:      # noqa: N802
        if role == _TICK and not self.copy.link_of and getattr(value, "value", value) != self.data(column, role):
            self.treeWidget().toggled.emit(self.parent(), self.copy)


class FileGroups(QTreeWidget):
    toggled = Signal(object, object)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.bold = QFont()                                  # (only that: the rest as in the list)
        self.bold.setBold(True)
        self.setHeaderLabels(COLUMNS)
        right_columns(self.headerItem(), (SIZE,))
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    @property
    def inks(self) -> tuple:
        """(what stands out: the copy that is kept; the rest)"""
        pal = colours(self.ctx.theme.palette)
        return QColor(pal["accent"]), QColor(pal["fg_dim"])

    def selectAll(self) -> None:                             # noqa: N802
        select_all_rows(self)

    def show_groups(self, groups: Iterable[dup.FileGroup]) -> None:
        before = self.heads()                                # (held until all are gone: let go of one by one while the list
        self.clear()                                         # is cleared, each is looked for among all that are open)
        del before
        self.addTopLevelItems([Head(g) for g in groups])
        self.expandAll()

    def heads(self) -> List[Head]:
        return [self.topLevelItem(n) for n in range(self.topLevelItemCount())]

    def tick(self, which: Which, heads: Optional[List[Head]] = None) -> bool:
        done = [head.tick(which(head)) for head in (self.heads() if heads is None else heads)]
        self.viewport().update()
        return all(done)

    def ticked(self) -> List[dup.FileCopy]:
        return [c for head in self.heads() if head.ticked for c in head.copies if c.path in head.ticked]

    def forget(self) -> None:
        for n in reversed(range(self.topLevelItemCount())):
            head = self.topLevelItem(n)
            if head.childCount() == len(head.found.copies):
                continue
            if head.found.wasted <= 0:
                self.takeTopLevelItem(n)
                continue
            left = {id(c) for c in head.found.copies}
            for k in reversed(range(head.childCount())):
                row = head.child(k)
                if id(row.copy) in left:
                    row.settle()
                else:
                    head.removeChild(row)
            head.tick(head.ticked)                           # (the one that was kept may be gone)
        self.viewport().update()
