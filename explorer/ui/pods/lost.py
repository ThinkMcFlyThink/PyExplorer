"""
Originals that aren't where they were: where they may be now, and links to there.

    ┌ Look for 2 originals ────────────────────────────────────────────┐
    │ Looking in /home/me/Pictures/2024…  4,120 folders         [Stop] │
    │ ✓ Name              It was in             It is now              │
    │ ☑ Brand guide.pdf   /home/me/Downloads    /home/me/Work/Brand    │
    │ ☐ Price list.xlsx   /home/me/Downloads    Not found              │
    │ Brand guide.pdf is now [/home/me/Work/Brand/Brand guide.pdf ▾] [Choose…] │
    │ [Look in another folder…]                 [Cancel] [Link to it]  │
    └──────────────────────────────────────────────────────────────────┘

First the History is asked, as it knows where something went that was moved or renamed in PyExplorer, and under which name.
Then everything with the same name is looked for (services/pod_finder.py). The nearest one is suggested.

It is used for a whole Pod that is gone as well (``pods``): only folders that are Pods count then.

    LostDialog(parent, ctx, [originals]).run() -> {original: where it is now} of those that are ticked
"""
from __future__ import annotations

import os
import time
from typing import Dict, Iterable, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QPushButton,
                               QVBoxLayout)

from ...core.formatting import plural
from ...core.paths import folder_of, name_of
from ...core.pods import is_marked
from ...core.platform_info import home
from ...core.tasks import Cancelled, CancelToken
from ...services import pod_finder
from ..columns import manage_columns
from ..elided_label import ElidedLabel
from ..table_rows import LongList, RowTable
from ..views.cells import path_columns

TICK, NAME, WAS, NOW = range(4)
CHOOSE_AT_MOST = 40                              # places offered for one of them


class Lost:
    """One of them."""
    __slots__ = ("original", "places", "now", "ticked")

    def __init__(self, original: str) -> None:
        self.original = original
        self.places: List[str] = []              # where it may be, the best guess first
        self.now = ""
        self.ticked = False

    def offer(self, places: Iterable[str]) -> None:
        self.places += [p for p in places if p not in self.places]
        if not self.now and self.places:
            self.now, self.ticked = self.places[0], True


class LostModel(LongList):
    COLUMNS = ["", "Name", "It was in", "It is now"]

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.lost: List[Lost] = []
        self.looking = False

    def size(self) -> int:
        return len(self.lost)

    def key(self, number: int, column: int):
        return (not self.lost[number].ticked, name_of(self.lost[number].original), folder_of(self.lost[number].original), self._now(self.lost[number]))[column]

    def at(self, row: int) -> Optional[Lost]:
        number = self.number(row)
        return self.lost[number] if number >= 0 else None

    def _now(self, one: Lost) -> str:
        if not one.now:
            return "Looking…" if self.looking else "Not found"
        renamed = name_of(one.now) != name_of(one.original)
        return one.now if renamed else folder_of(one.now)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        one, column = self.at(index.row()), index.column()
        if one is None:
            return None
        if role == Qt.ItemDataRole.CheckStateRole and column == TICK:
            return Qt.CheckState.Checked if one.ticked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole and column != TICK:
            return (name_of(one.original), folder_of(one.original), self._now(one))[column - 1]
        if role == Qt.ItemDataRole.ForegroundRole and (column == WAS or column == NOW and not one.now):
            return QColor(self.ctx.theme.palette.get("fg_dim", "#888888"))
        if role == Qt.ItemDataRole.ToolTipRole:
            more = f"\n(and {plural(len(one.places) - 1, 'other place')} it may be)" if len(one.places) > 1 else ""
            return one.now + more if column == NOW and one.now else one.original
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:       # noqa: N802
        one = self.at(index.row())
        if role != Qt.ItemDataRole.CheckStateRole or one is None or not one.now:
            return False
        one.ticked = Qt.CheckState(value) == Qt.CheckState.Checked
        self.dataChanged.emit(index, index)
        return True

    def flags(self, index):
        one = self.at(index.row())
        usual = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        return usual | Qt.ItemFlag.ItemIsUserCheckable if index.column() == TICK and one is not None and one.now else usual

    def changed(self) -> None:
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, len(self.COLUMNS) - 1))


class LostDialog(QDialog):
    def __init__(self, parent, ctx, originals: List[str], pods: bool = False) -> None:
        super().__init__(parent.window() if parent is not None else None)
        self.ctx, self.pods = ctx, pods
        self.token = CancelToken()
        self._looked: List[str] = []             # folders that have been read
        what = plural(len(originals), "Pod" if pods else "original")
        self.setWindowTitle(f"Look for {what}")
        column = QVBoxLayout(self)
        column.setSpacing(10)
        line = QHBoxLayout()
        self.progress = ElidedLabel("", self, objectName="Dim")
        self.stop_btn = QPushButton("Stop", self, autoDefault=False)
        self.stop_btn.clicked.connect(self.stop)
        line.addWidget(self.progress, 1)
        line.addWidget(self.stop_btn)
        column.addLayout(line)
        self.model = LostModel(ctx, self)
        self.model.lost = [Lost(path) for path in sorted(originals, key=lambda path: name_of(path).lower())]
        self.table = RowTable(self)
        self.table.setModel(self.model)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        manage_columns(self.table, ctx, "pods.lost", fixed=2, widths={TICK: 30, NAME: 190, WAS: 230, NOW: 260}, stretch=NOW, keep_sort=False)
        path_columns(self.table, (WAS, NOW))
        self.model.dataChanged.connect(lambda *_: self._say())
        self.table.selectionModel().currentRowChanged.connect(lambda *_: self._show_one())
        column.addWidget(self.table, 1)
        line = QHBoxLayout()
        self.one_label = ElidedLabel("", self, mode=Qt.TextElideMode.ElideMiddle)
        self.places = QComboBox(self)
        self.places.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.places.setMinimumContentsLength(30)
        self.places.activated.connect(lambda _n: self._chose(self.places.currentText()))
        self.choose_btn = QPushButton("Choose…", self, autoDefault=False)
        self.choose_btn.setToolTip("Show where it is now, whatever it is called there")
        self.choose_btn.clicked.connect(self._choose)
        line.addWidget(self.one_label, 1)
        line.addWidget(self.places, 2)
        line.addWidget(self.choose_btn)
        column.addLayout(line)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.elsewhere_btn = QPushButton("Look in another folder…", self, autoDefault=False)
        self.elsewhere_btn.clicked.connect(self._look_elsewhere)
        self.buttons.addButton(self.elsewhere_btn, QDialogButtonBox.ButtonRole.ResetRole)
        column.addWidget(self.buttons)
        self.model.arrange(another=True)
        self.table.setCurrentIndex(self.model.index(0, NAME))
        self.resize(820, 420)
        self._say()

    def run(self) -> Dict[str, str]:
        self.start()
        try:
            wanted = self.exec() == QDialog.DialogCode.Accepted
        finally:
            self.token.cancel()
            self.deleteLater()
        return self.found() if wanted else {}

    def found(self) -> Dict[str, str]:
        return {one.original: one.now for one in self.model.lost if one.ticked and one.now}

    # -- looking -------------------------------------------------------------------------------
    def start(self) -> None:
        """Where the History says they went, then where something with their name is."""
        records, originals = self.ctx.history.records(), [one.original for one in self.model.lost]

        def work() -> tuple:
            return pod_finder.moved_to(originals, records), pod_finder.places_to_look(originals, home())

        def done(answer: tuple) -> None:
            moved, places = answer
            for one in self.model.lost:
                if one.original in moved:
                    one.offer([moved[one.original]])
            self.look_in(places)
        self._begin("Asking the History…")
        self._submit(work, done)

    def look_in(self, places: List[str]) -> None:
        lost, token, pods = [one.original for one in self.model.lost], self.token, self.pods
        indexes = self.ctx.search.indexes if self.ctx.search is not None else None
        is_pod, post = self.ctx.pods.is_pod, self.ctx.dispatcher.post
        tell = [0.0]

        def progress(folder: str, count: int) -> None:
            if time.monotonic() - tell[0] > 0.1:
                tell[0] = time.monotonic()
                post(self._progress, token, folder, count)

        def work() -> Dict[str, List[str]]:
            named = pod_finder.find_named({name_of(path) for path in lost}, places, indexes, token, progress)
            if pods:
                named = {name: [e for e in found if e.is_dir and is_marked(e.path)] for name, found in named.items()}
            avoid = is_pod if not pods else lambda folder: False
            return {path: pod_finder.likely(path, named[name_of(path)], avoid=avoid)[:CHOOSE_AT_MOST] for path in lost}

        def done(found: Dict[str, List[str]]) -> None:
            for one in self.model.lost:
                one.offer(found.get(one.original, []))
            self._looked += places
            self._end()
        self._begin(f"Looking in {', '.join(places)}…")
        self._submit(work, done)

    def _submit(self, work, done) -> None:
        self.ctx.runner.submit(work, pool="search", token=self.token, on_done=done, on_error=self._failed)

    def _begin(self, text: str) -> None:
        self.model.looking = True
        self.progress.setText(text)
        self.stop_btn.show()
        self.elsewhere_btn.setEnabled(False)
        self.model.changed()
        self._show_one()

    def _progress(self, token: CancelToken, folder: str, count: int) -> None:
        if token is self.token and not token.cancelled and self.model.looking:
            self.progress.set_path("Looking in ", folder, f"  ·  {plural(count, 'folder')}")

    def _failed(self, exc: BaseException) -> None:
        if not isinstance(exc, Cancelled):
            self._end(f"It couldn't be looked for: {exc}")

    def _end(self, text: str = "") -> None:
        self.model.looking = False
        self.stop_btn.hide()
        self.elsewhere_btn.setEnabled(True)
        found = sum(1 for one in self.model.lost if one.now)
        count = len(self.model.lost)
        if not text:
            said = f"{found:,} of {count:,} found" if count > 1 else "Found" if found else "Nothing with this name was found"
            text = f"{said} in {', '.join(self._looked)}" if self._looked else said
        self.progress.setText(text)
        self.model.changed()
        self._show_one()

    def stop(self) -> None:
        self.token.cancel()
        self.token = CancelToken()
        self._end("Stopped")

    def _look_elsewhere(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Look in", home())
        if folder:
            self.look_in([os.path.normpath(folder)])

    # -- one of them ---------------------------------------------------------------------------
    def _one(self) -> Optional[Lost]:
        return self.model.at(self.table.currentIndex().row())

    def _show_one(self) -> None:
        one = self._one()
        self.places.clear()
        self.places.setEnabled(one is not None and bool(one.places))
        self.choose_btn.setEnabled(one is not None)
        self.one_label.setText(f"{name_of(one.original)} is now" if one is not None else "")
        if one is not None:
            self.places.addItems(one.places)
            self.places.setCurrentIndex(self.places.findText(one.now))

    def _chose(self, path: str) -> None:
        one = self._one()
        if one is not None and path:
            if path not in one.places:
                one.places.insert(0, path)
            one.now, one.ticked = path, True
            self.model.changed()
            self._show_one()

    def _choose(self) -> None:
        one = self._one()
        if one is None:
            return
        folder = os.path.dirname(one.now or one.original)
        while folder != os.path.dirname(folder) and not os.path.isdir(folder):
            folder = os.path.dirname(folder)
        asked = f"Where is {name_of(one.original)} now?"
        if self.pods or self._was_folder(one):
            path = QFileDialog.getExistingDirectory(self, asked, folder)
        else:
            path = QFileDialog.getOpenFileName(self, asked, folder)[0]
        if path and self.pods and not is_marked(path):
            self.progress.setText("That folder is not a Pod")
        elif path:
            self._chose(os.path.normpath(path))

    @staticmethod
    def _was_folder(one: Lost) -> bool:
        """(What it was isn't known: a name without an extension is most likely a folder's.)"""
        return os.path.isdir(one.now) if one.now else not os.path.splitext(one.original)[1]

    def _say(self) -> None:
        count = len(self.found())
        self.ok.setEnabled(bool(count))
        if self.pods:
            self.ok.setText("Use it" if len(self.model.lost) == 1 else "Use these")
        else:
            self.ok.setText("Link to it" if len(self.model.lost) == 1 else "Link to this one" if count == 1 else
                            f"Link to these {count:,}" if count else "Link to these")
