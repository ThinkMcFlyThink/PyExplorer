"""
PlanView - what is about to happen to which files. The same list for renaming, extracting, merging and
synchronising, in the same words and colours (core/changes.py):

    [All 6] [+ New 3] [↻ Overwrite 1] [✕ Delete 1] [↷ Skip 1]
    Name                  New name        What happens              Size      Folder
    ▾ 📁 docs                             2 new, 1 overwrite        1.2 MB
        📄 plan.txt                       + New                     6 KB
        📄 notes.txt                      ↻ Overwrite               2 KB

    view = PlanView(ctx, "extract", (NEW, OVERWRITE, SKIP), line_of, tree=True)
    view.show_plan(view.arranged([("", rows)]))         (arranged may run in a worker thread)

The rows are the tool's own things - a FileItem of a plan (services/plan.py), a row of the rename rules. What one
of them says is a Line, made by the function given as ``line_of`` when it is needed: only for what is on the
screen, so a plan of 50,000 files costs next to nothing to show. Another order, or only those that are new: that
is worked out by a thread when there are many.

RunBar goes under it: what it comes to, and the button that starts it.
"""
from __future__ import annotations

import os
from collections import Counter
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QAbstractItemView, QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ...core.changes import DECIDE, DELETE, DOES_SOMETHING, KINDS, NEW, OVERWRITE, RENAME, SKIP, in_words, kind_of
from ...core.fileinfo import FileEntry, ext_of
from ...core.formatting import human_size
from ...core.pace import give_way
from ...core.sorting import in_steps, natural_key
from ...core.tasks import CancelToken
from ...core.transfer_model import FileItem
from ..columns import Titles, manage_columns, sort_spec, sorted_by
from ..elided_label import ElidedLabel, reserve
from ..segments import Segments
from ..table_rows import RowTable, RowTree, chosen_rows, rows_on_show, selected_rows
from ..views.cells import RIGHT_MIDDLE, path_columns
from .look import kind_colours

ALL = "all"
NAME, TO, WHAT, SIZE, WHERE = range(5)
OPENED_AT_ONCE = 2000                                        # rows that are unfolded by themselves, at most
AT_ONCE = 2000                                               # rows the window's thread puts in order itself: 10 ms
STEP = 2000                                                  # rows arranged between two turns for the other threads


class Line(NamedTuple):
    """What a row says."""
    kind: str                      # what happens to it (core/changes.py), or "": nothing
    name: str
    folder: str = ""               # where it is, "/" between the folders
    to: str = ""                   # its new name
    size: Optional[int] = None
    is_dir: bool = False
    why: str = ""                  # ...it is skipped, or what else there is to know about it
    bad: bool = False              # it can't be done, and ``why`` says why not
    path: str = ""                 # the file as it is now, before any of it (it can be looked at)
    count: int = 1                 # how many it stands for (a folder that goes in one piece: the files in it)


def line_of_file(f: FileItem, why: str = "") -> Line:
    """What a FileItem of a plan says (services/plan.py)."""
    folder, _, name = f.rel.replace(os.sep, "/").rpartition("/")
    return Line(kind_of(f), name, folder, size=None if f.is_dir else f.size, is_dir=f.is_dir, why=why, path=f.src or f.dst)


class How(NamedTuple):
    """Which rows are shown, and in what order."""
    only: str = ALL                # a kind
    sort: Optional[tuple] = None   # (column, descending); None: as they are in the plan


class Folder:
    """A row that holds others: a folder, or one of the places a plan is about."""
    __slots__ = ("name", "up", "at", "inside", "shown", "counts", "size", "row", "many", "how")

    def __init__(self, name: str, up: Optional["Folder"]) -> None:
        self.name, self.up = name, up
        self.at = 0                            # its place among those shown
        self.inside: list = []                 # folders, and the tool's rows
        self.shown: list = self.inside         # ...those ``how`` lets through, in its order
        self.counts: Counter = Counter()       # {kind: how many in it} - folders only if nothing is in them
        self.size = 0                          # what is to be copied
        self.row = None                        # what happens to the folder itself, if anything does
        self.many = 0                          # rows in it, and in the folders in it
        self.how = How()                       # (asked of the one at the top)

    def folders(self) -> List["Folder"]:
        """It and those in it, each before what it holds."""
        out = [self]
        for folder in out:
            out.extend(c for c in folder.inside if type(c) is Folder)
        return out


def _place(places: Dict[str, Folder], way: str) -> Folder:
    """The folder at ``way`` ("a/b"), made with those it is in if it isn't there yet."""
    above, _, name = way.rpartition("/")
    return places.get(way) or _folder(places, way, above, name)


def _folder(places: Dict[str, Folder], way: str, above: str, name: str) -> Folder:
    up = _place(places, above)
    there = places[way] = Folder(name, up)
    up.inside.append(there)
    return there


def arrange(groups: Sequence[Tuple[str, Iterable]], line_of: Callable[[object], Line], tree: bool, how: How = How()) -> Folder:
    """Rows as PlanView shows them. ``groups``: (a title that holds them or "", rows). ``tree``: in their folders,
    and by name."""
    top = Folder("", None)
    for title, rows in groups:
        root = top
        if title:
            root = Folder(title, top)
            top.inside.append(root)
        places: Dict[str, Folder] = {"": root}
        for n, row in enumerate(rows, 1):
            if n % STEP == 0:
                give_way()
            line = line_of(row)
            up = _place(places, line.folder) if tree else root
            if line.is_dir and tree:                         # (its name may be a whole path: then that is one row)
                way = f"{line.folder}/{line.name}" if line.folder else line.name
                (places.get(way) or _folder(places, way, line.folder, line.name)).row = row
                continue
            up.inside.append(row)
            if line.kind:
                up.counts[line.kind] += 1
                if line.size and line.kind in (NEW, OVERWRITE):
                    up.size += line.size
    by_name = tree and not any(title for title, _rows in groups)
    for folder in reversed(top.folders()):                   # (what is in one counts in those above it)
        up = folder.up
        folder.many += len(folder.inside)
        if by_name if up is None else tree:
            folder.inside = folder.shown = in_steps(folder.inside, lambda c: (0, natural_key(c.name)) if type(c) is Folder
                                                    else (1, natural_key(line_of(c).name)))[1]
        for n, c in enumerate(folder.inside):
            if type(c) is Folder:
                c.at = n
        if up is None:
            continue
        up.many += folder.many
        up.counts.update(folder.counts)
        up.size += folder.size
        if folder.row is not None and not folder.inside:
            line = line_of(folder.row)
            if line.kind:
                up.counts[line.kind] += line.count
    if how != top.how:
        put(pick(top, line_of, how))
    return top


def _key(row, column: int, line_of: Callable[[object], Line]):
    """What a row is sorted by."""
    if type(row) is Folder:
        return row.size if column == SIZE else row.name
    line = line_of(row)
    if column == WHAT:
        return _RANK.get(line.kind, len(_RANK))
    return (line.name, line.to, None, line.size, line.folder)[column]


_RANK = {kind: n for n, kind in enumerate(KINDS)}


def pick(top: Folder, line_of: Callable[[object], Line], how: How, check: Callable[[], None] = lambda: None) -> list:
    """What there is to see of a plan. Nothing is changed yet: a thread may do this while the plan is on the screen."""
    picked: Dict[int, list] = {}                             # {id(folder): what of it is shown}
    out = []
    for folder in reversed(top.folders()):
        check()
        shown = folder.inside
        if how.only != ALL:
            some = []
            for start in range(0, len(shown), STEP):
                some += [c for c in shown[start:start + STEP] if
                         (picked[id(c)] or c.row is not None and line_of(c.row).kind == how.only if type(c) is Folder else
                          line_of(c).kind == how.only)]
                give_way()
            shown = some
        if how.sort is not None:
            folders = [c for c in shown if type(c) is Folder]
            shown = sorted_by(folders, lambda row, column: _key(row, column, line_of), how.sort) + \
                sorted_by([c for c in shown if type(c) is not Folder] if folders else shown,
                          lambda row, column: _key(row, column, line_of), how.sort)
        picked[id(folder)] = shown
        out.append((folder, shown, [(n, c) for n, c in enumerate(shown) if type(c) is Folder], how))
    return out


def put(picked: list) -> None:
    """...and now it is."""
    for folder, shown, folders, how in picked:
        folder.shown, folder.how = shown, how
        for n, c in folders:
            c.at = n


_FOLDER_FLAGS = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
_ROW_FLAGS = _FOLDER_FLAGS | Qt.ItemFlag.ItemNeverHasChildren
_TICK_FLAGS = _ROW_FLAGS | Qt.ItemFlag.ItemIsUserCheckable


class PlanModel(Titles, QAbstractItemModel):
    COLUMNS = ("Name", "New name", "What happens", "Size", "Folder")
    RIGHT = (SIZE,)

    def __init__(self, view: "PlanView", line_of: Callable[[object], Line], ticks) -> None:
        super().__init__(view)
        self._view, self.line_of, self._ticks = view, line_of, ticks
        self.top = self.plan = Folder("", None)              # what is on the screen; what is going to be, when a thread is done
        self.how = How()
        self._picking: Optional[CancelToken] = None          # (that thread)
        self._last: Tuple[object, Optional[Line]] = (None, None)      # (a row is asked for a dozen things in turn)
        self._icons: Dict[str, object] = {}
        self._bold = QFont(view.font())
        self._bold.setBold(True)
        self._struck = QFont(view.font())
        self._struck.setStrikeOut(True)
        self.restyle()

    def restyle(self) -> None:
        pal = self._view.ctx.theme.palette
        self._inks = {key: QColor(colour) for key, colour in kind_colours(pal).items()}
        self._dim, self._error = QColor(pal.get("fg_dim", "#888888")), QColor(pal.get("error", "#e05252"))
        self._icons.clear()

    # -- what is shown ----------------------------------------------------------------------------------
    def line(self, row) -> Line:
        if row is not self._last[0]:
            self._last = (row, self.line_of(row))
        return self._last[1]

    def show(self, plan: Optional[Folder] = None, how: Optional[How] = None) -> None:
        """Another plan, or the same one in another way."""
        self.plan = plan = plan or self.plan
        self.how = how = how or self.how
        if self._picking is not None:
            self._picking.cancel()
            self._picking = None
        if plan.how == how:
            self._put(plan, [])
        elif plan.many <= AT_ONCE:
            self._put(plan, pick(plan, self.line_of, how))
        else:
            self._picking = token = CancelToken()
            self._view.ctx.runner.submit(lambda: pick(plan, self.line_of, how, token.check), pool="misc", token=token,
                                         on_done=lambda picked: self._put(plan, picked))

    def _put(self, plan: Folder, picked: list) -> None:
        self._picking, self._last = None, (None, None)
        now, how = self.top, self.how
        if plan is not now and not picked and not self._view.is_tree and len(plan.shown) == len(now.shown) and plan.how == now.how == how and \
                how.only == ALL and (how.sort is None or how.sort[0] == NAME):
            for what in ("inside", "shown", "counts", "size", "many"):       # (typing a new name: what is selected stays so,
                setattr(now, what, getattr(plan, what))                      # it points to this object)
            self.plan = now
            self._view.list.viewport().update()              # (told that all rows changed, Qt asks for each)
            return
        self.beginResetModel()
        put(picked)
        self.top = plan
        self.endResetModel()
        self._view.reopen()

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        """Only what is shown: a plan is carried out in its own order."""
        self.show(how=self.how._replace(sort=sort_spec(column, order) if column >= 0 else None))

    # -- the tree ----------------------------------------------------------------------------------------
    # (An index carries the folder its row is in: rows need no object of their own for it.)
    def node(self, index: QModelIndex):
        """A Folder, or a row of the tool's."""
        folder = index.internalPointer()                     # (None: not a valid one)
        return self.top if folder is None else folder.shown[index.row()]

    def index(self, row: int, column: int, parent=QModelIndex()) -> QModelIndex:
        folder = self.node(parent)
        if type(folder) is Folder and 0 <= row < len(folder.shown) and 0 <= column <= WHERE:
            return self.createIndex(row, column, folder)
        return QModelIndex()

    def parent(self, index=QModelIndex()) -> QModelIndex:                    # noqa: A003
        folder = index.internalPointer()
        if folder is None or folder.up is None:
            return QModelIndex()
        return self.createIndex(folder.at, 0, folder.up)

    def index_of(self, folder: Folder) -> QModelIndex:
        return QModelIndex() if folder.up is None else self.createIndex(folder.at, 0, folder.up)

    def rowCount(self, parent=QModelIndex()) -> int:
        folder = self.node(parent)
        return len(folder.shown) if type(folder) is Folder and parent.column() <= 0 else 0

    def flags(self, index):
        folder = index.internalPointer()                     # (as in node: for each row of a tree that is laid out)
        if folder is None or type(folder.shown[index.row()]) is Folder:
            return _FOLDER_FLAGS
        return _TICK_FLAGS if self._ticks and index.column() == NAME else _ROW_FLAGS

    # -- a row, a cell ---------------------------------------------------------------------------------------
    def fill(self, index: QModelIndex) -> Optional[QColor]:
        """What the row is painted with, if anything happens to it."""
        row = self.node(index)
        if type(row) is Folder:
            row = row.row
        line = self.line(row) if row is not None else None
        return self._inks[line.kind] if line is not None and line.kind and not line.bad else None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, column = self.node(index), index.column()
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return RIGHT_MIDDLE if column == SIZE else None
        if type(row) is Folder:
            return self._folder(row, column, role)
        line = self.line(row)
        if role == Qt.ItemDataRole.DisplayRole:
            if column == WHAT:
                return self._words(line)
            return (line.name, line.to, None, "" if line.size is None else human_size(line.size), line.folder)[column]
        if role == Qt.ItemDataRole.ForegroundRole:
            if line.bad and column in (TO, WHAT):
                return self._error
            if column == WHERE or line.kind in ("", SKIP) or column == NAME and line.kind == DELETE:
                return self._dim
            return self._inks[line.kind + "_ink"] if column in (TO, WHAT) else None
        if role == Qt.ItemDataRole.DecorationRole and column == NAME:
            return self._icon(line)
        if role == Qt.ItemDataRole.FontRole:
            return self._bold if column == TO and line.kind == RENAME else \
                self._struck if column == NAME and line.kind == DELETE else None
        if role == Qt.ItemDataRole.ToolTipRole:
            return line.why if column in (TO, WHAT) else (line.path or None) if column in (NAME, WHERE) else None
        if role == Qt.ItemDataRole.CheckStateRole and column == NAME and self._ticks:
            return Qt.CheckState.Checked if self._ticks[0](row) else Qt.CheckState.Unchecked
        return None

    def _folder(self, folder: Folder, column: int, role):
        line = self.line(folder.row) if folder.row is not None else None
        kind = line.kind if line is not None else ""
        if role == Qt.ItemDataRole.DisplayRole:
            if column == WHAT:
                inside = in_words(folder.counts, KINDS, "")
                return " · ".join(filter(None, (self._words(line) if line is not None else "", inside)))
            return folder.name if column == NAME else human_size(folder.size) if column == SIZE and folder.size else \
                line.to if column == TO and line is not None else ""
        if role == Qt.ItemDataRole.DecorationRole and column == NAME:
            return self._view.ctx.icons.folder()
        if role == Qt.ItemDataRole.FontRole and column == NAME:
            return self._bold if folder.up is self.top and folder.row is None else self._struck if kind == DELETE else None
        if role == Qt.ItemDataRole.ForegroundRole:
            return self._inks[kind + "_ink"] if kind and column == WHAT else self._dim if column == WHAT or \
                line is not None and kind in ("", DELETE) else None
        if role == Qt.ItemDataRole.ToolTipRole and column in (NAME, WHAT):
            return line.why or line.path or None if line is not None else folder.name
        return None

    @staticmethod
    def _words(line: Line) -> str:
        if not line.kind:
            return line.why
        word = f"{KINDS[line.kind].mark} {KINDS[line.kind].word}"
        return f"{word}: {line.why[:1].lower()}{line.why[1:]}" if line.why else word

    def _icon(self, line: Line):
        if line.is_dir:
            return self._view.ctx.icons.folder()
        ext = ext_of(line.name)
        icon = self._icons.get(ext)
        if icon is None:
            icon = self._icons[ext] = self._view.ctx.icons.file(FileEntry(line.name, line.path or line.name, "", False))
        return icon

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.CheckStateRole or not self._ticks:
            return False
        self._ticks[1](self.node(index), Qt.CheckState(value) == Qt.CheckState.Checked)
        self._view.ticked.emit()
        return True


# (An item view with a stylesheet draws no BackgroundRole: the two lists draw the colour of what happens to a row themselves.)
class _Tree(RowTree):
    """In folders."""

    def drawRow(self, painter, option, index) -> None:       # noqa: N802
        fill = self.model().fill(index)
        if fill is not None:
            painter.fillRect(option.rect, fill)
        super().drawRow(painter, option, index)


class _Rows(RowTable):
    """Without folders."""

    def paintEvent(self, event) -> None:                     # noqa: N802
        painter, model, wide = QPainter(self.viewport()), self.model(), self.viewport().width()
        for row in rows_on_show(self):
            fill = model.fill(model.index(row, 0))
            if fill is not None:
                painter.fillRect(0, self.rowViewportPosition(row), wide, self.rowHeight(row), fill)
        painter.end()
        super().paintEvent(event)


class PlanView(QWidget):
    ticked = Signal()                          # a tick was set or taken away
    menu_wanted = Signal(list, object)         # rows, where on the screen

    def __init__(self, ctx, key: str, kinds: Sequence[str], line_of: Callable[[object], Line], tree: bool = False,
                 ticks: Optional[Tuple[Callable[[object], bool], Callable[[object, bool], None]]] = None,
                 renames: bool = False, parent=None) -> None:
        """``key``: its columns are remembered under it. ``kinds``: those that can come up. ``ticks``: (is a row
        ticked?, tick it or not). ``renames``: with a column for new names."""
        super().__init__(parent)
        self.ctx, self.kinds, self.is_tree = ctx, tuple(kinds), tree
        self._ticks = ticks
        self.row = QHBoxLayout()                              # (more can be put at the end of it)
        self.row.setSpacing(6)
        self.filter = Segments([(ALL, "All"), *((kind, KINDS[kind].word) for kind in self.kinds)], self)
        self.filter.set_current(ALL)
        self.filter.chosen.connect(self._show_only)
        self.row.addWidget(self.filter, 1)
        self.list = _Tree(self) if tree else _Rows(self)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.model = PlanModel(self, line_of, ticks)
        self.list.setModel(self.model)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.columns = manage_columns(self.list, ctx, f"plan.{key}", fixed=1, widths={NAME: 300, TO: 300, WHAT: 190, SIZE: 80},
                                      stretch=WHAT)
        self.show_column(TO, renames)
        self.show_column(WHERE, not tree)
        path_columns(self.list, (WHERE,))
        path_columns(self.list, (WHAT,), Qt.TextElideMode.ElideRight)
        if ticks:
            QShortcut(QKeySequence(Qt.Key.Key_Space), self.list, activated=self._tick_selected)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addLayout(self.row)
        column.addWidget(self.list, 1)
        for kind in (ALL, *self.kinds):
            reserve(self.filter.buttons[kind], self._label(kind, 88_888))
        self._label_all(Counter())

    # -- what is in it ---------------------------------------------------------------------------------
    @property
    def counts(self) -> Counter:
        return self.model.plan.counts

    @property
    def to_copy(self) -> int:
        """Bytes."""
        return self.model.plan.size

    def show_plan(self, plan: Folder) -> None:
        """What ``arranged`` made of the rows."""
        how = self.model.how
        if how.only != ALL and not plan.counts[how.only]:
            self.filter.set_current(ALL)                      # (there is none of them any more)
            how = how._replace(only=ALL)
        self.model.show(plan, how)
        self._label_all(plan.counts)

    def show_column(self, column: int, on: bool) -> None:
        """TO: only where something gets another name. WHERE: only if they are in different folders. SIZE: only if
        something is copied."""
        self.columns.set_available(column, on)

    def arranged(self, groups: Sequence[Tuple[str, Iterable]]) -> Folder:
        """Rows, for ``show_plan``: (a title that holds them or "", rows)... (Also in a worker thread.)"""
        return arrange(groups, self.model.line_of, self.is_tree, self.model.how)

    def _label(self, kind: str, count: int) -> str:
        return f"All {count:,}" if kind == ALL else f"{KINDS[kind].mark} {KINDS[kind].word} {count:,}"

    def _label_all(self, counts: Counter) -> None:
        for kind, button in self.filter.buttons.items():
            count = sum(counts[k] for k in self.kinds) if kind == ALL else counts[kind]
            button.setText(self._label(kind, count))
            button.setEnabled(kind == ALL or count > 0)

    def _show_only(self, kind: str) -> None:
        self.model.show(how=self.model.how._replace(only=kind))

    def reopen(self) -> None:
        """The first folders are open, and those with something in them that is overwritten or to be decided."""
        if not self.is_tree:
            return
        room = OPENED_AT_ONCE
        for folder in self.model.top.folders()[1:]:
            depth, up = 0, folder.up
            while up.up is not None:
                depth, up = depth + 1, up.up
            if folder.shown and (depth < 2 or self.model.how.only != ALL or folder.counts[OVERWRITE] or folder.counts[DECIDE]):
                room -= len(folder.shown)
                if room < 0:
                    break
                self.list.setExpanded(self.model.index_of(folder), True)

    # -- selecting, ticking --------------------------------------------------------------------------------
    def selected(self, indexes: Optional[list] = None) -> list:
        """The tool's rows that are selected, or at ``indexes`` (folders that nothing happens to are left out)."""
        nodes = map(self.model.node, selected_rows(self.list) if indexes is None else indexes)
        return [n for n in (n.row if type(n) is Folder else n for n in nodes) if n is not None]

    def _tick_selected(self) -> None:
        rows = self.selected()
        if rows:
            on = not self._ticks[0](rows[0])
            for row in rows:
                self._ticks[1](row, on)
            self.ticked.emit()

    def _menu(self, pos) -> None:
        rows = self.selected(chosen_rows(self.list, pos))
        if rows:
            self.menu_wanted.emit(rows, self.list.viewport().mapToGlobal(pos))

    def restyle(self) -> None:
        self.model.restyle()
        self.list.viewport().update()


class RunBar(QFrame):
    """What a plan comes to, and the one button that starts any of them. What was done is in Transfers and
    in History afterwards, where it can be undone."""
    run = Signal()

    def __init__(self, parent=None, kinds: Sequence[str] = DOES_SOMETHING) -> None:
        super().__init__(parent, objectName="UtilityFooter")
        self._kinds = kinds
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(12, 6, 12, 6)
        self.summary = ElidedLabel("", self, mode=Qt.TextElideMode.ElideRight)
        self.row.addWidget(self.summary, 1)
        self.button = QPushButton("Run", self)
        self.button.setDefault(True)
        self.button.setToolTip("It is shown in Transfers while it runs, and History can undo it")
        self.button.clicked.connect(self.run)
        reserve(self.button, "Run 888,888 changes")
        self.row.addWidget(self.button)

    def add(self, button: QPushButton) -> None:
        """Another button, before Run."""
        self.row.insertWidget(self.row.count() - 1, button)

    def show_counts(self, counts: Counter, size: int = 0, more: str = "", why_not: str = "", ready: bool = True,
                    always: bool = False) -> None:
        """``more``: what else there is to say. ``why_not``: why it can't start. ``ready``: may it (there is something
        else to do first)? ``always``: also when nothing would change."""
        number = sum(counts[kind] for kind in self._kinds)
        text = in_words(counts, (*self._kinds, DECIDE, SKIP))
        if size:
            text += f" · {human_size(size)} to copy"
        self.summary.setText(" · ".join(filter(None, (why_not, text, more))))
        self.button.setText(f"Run {number:,} change{'' if number == 1 else 's'}" if number else "Run")
        self.button.setEnabled(ready and not why_not and (number > 0 or always))

    def say(self, text: str) -> None:
        """Nothing to start (yet): why."""
        self.summary.setText(text)
        self.button.setText("Run")
        self.button.setEnabled(False)
