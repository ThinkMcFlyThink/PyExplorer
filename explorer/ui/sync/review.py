"""
Before a sync starts: what will happen in each folder, where replaced and deleted files go, and what
is worth a second look. Deleting much of a folder has to be confirmed with a tick.
"""
from __future__ import annotations

from typing import List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from ...core.formatting import human_size, plural
from ...core.paths import folder_key, is_inside
from ...services.old_versions import BIN, FOLDER, NOWHERE, TRASH, OldVersions
from ...services.sync.compare import DECIDE, Comparison
from ...services.sync.model import LETTERS
from ..columns import manage_columns
from ..elided_label import ElidedLabel


class ReviewDialog(QDialog):
    def __init__(self, parent, ctx, found: Comparison) -> None:
        super().__init__(parent)
        self.ctx, self.found, self.setup = ctx, found, found.setup
        self.setWindowTitle(f"Synchronise {found.setup.title}")
        v = QVBoxLayout(self)
        v.setSpacing(12)
        self.table = QTreeWidget(self)
        self.table.setRootIsDecorated(False)
        self.table.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setHeaderLabels(["Folder", "New", "Replaced", "Renamed", "Deleted", "To copy"])
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for i, (side, total) in enumerate(zip(found.sides, found.totals)):
            item = QTreeWidgetItem([f"{LETTERS[i]}   {side.root}", *(f"{n:,}" if n else "–" for n in (
                total.new, total.replaced, total.renamed, total.deleted)), human_size(total.copy) if total.copy else "–"])
            item.setToolTip(0, side.root)
            self.table.addTopLevelItem(item)
            for column in range(1, 6):
                item.setTextAlignment(column, right)
        for column in range(1, 6):
            self.table.headerItem().setTextAlignment(column, right)
        manage_columns(self.table, ctx, "sync_review", fixed=1, widths={0: 300, 1: 70, 2: 80, 3: 80, 4: 80, 5: 90}, stretch=0)
        row = self.table.sizeHintForRow(0)
        self.table.setFixedHeight(self.table.header().sizeHint().height() + row * found.count + 4)
        v.addWidget(self.table)

        line = QHBoxLayout()
        line.addWidget(QLabel("Replaced and deleted files go to", self))
        self.old = QComboBox(self)
        self.old.addItem("the trash", TRASH)
        self.old.addItem("a folder I choose, with the date in their names", FOLDER)
        self.old.addItem("nowhere: they are gone for good", NOWHERE)
        self.old.setCurrentIndex(max(0, self.old.findData(self.setup.old)))
        self.old.currentIndexChanged.connect(self._old_changed)
        line.addWidget(self.old)
        self.folder_btn = QPushButton("Choose…", self)
        self.folder_btn.clicked.connect(self._choose)
        line.addWidget(self.folder_btn)
        line.addStretch(1)
        v.addLayout(line)
        self.where = ElidedLabel("", self, objectName="Dim")
        v.addWidget(self.where)

        self.note = QLabel("", self)
        self.note.setWordWrap(True)
        v.addWidget(self.note)
        self.sure = QCheckBox("", self)
        self.sure.toggled.connect(lambda _on: self._update())
        v.addWidget(self.sure)
        how = QLabel("Every file is copied under a temporary name, checked, and then put in place, so stopping halfway never "
                     "leaves a broken file. Deleting comes last, and only if everything else went well. It runs in "
                     "Transfers: pause, resume or cancel it there.", self, objectName="Dim")
        how.setWordWrap(True)
        v.addWidget(how)
        v.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.start_btn = buttons.addButton("Start", QDialogButtonBox.ButtonRole.AcceptRole)
        self.start_btn.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        self._fill_notes()
        self._update()
        self.resize(760, 320)

    def _fill_notes(self) -> None:
        found, notes = self.found, []
        left = found.counts[DECIDE]
        if left:
            notes.append(f"{plural(left, 'file')} still to decide: left alone this time.")
        gone = sum(t.deleted for t in found.totals)
        if not any(t.new or t.replaced or t.renamed or t.deleted for t in found.totals):
            notes.append("There is nothing to copy. Starting only writes down what is in the folders now, so that the next time "
                         "it is known what was changed and deleted.")
        else:
            notes.append(f"{plural(gone, 'item')} {'is' if gone == 1 else 'are'} deleted." if gone else "Nothing is deleted.")
        older = sum(t.older for t in found.totals)
        if older:
            notes.append(f"{plural(older, 'newer file')} {'is' if older == 1 else 'are'} replaced by an older version.")
        if found.unread:
            notes.append(f"{plural(len(found.unread), 'folder')} couldn't be read: what is in "
                         f"{'it' if len(found.unread) == 1 else 'them'} is left alone.")
        self.note.setText(" ".join(notes))
        much: List[str] = [text for text in (found.much_goes(i) for i in range(found.count)) if text]
        self.sure.setText("Yes, delete " + " and ".join(much) if much else "")
        self.sure.setVisible(bool(much))

    def _old_changed(self) -> None:
        if self.old.currentData() == FOLDER and not self.setup.old_folder and not self._choose():
            self.old.setCurrentIndex(self.old.findData(self.setup.old))
            return
        self.setup.old = self.old.currentData()
        self._update()

    def _choose(self) -> bool:
        folder = QFileDialog.getExistingDirectory(self, "Where should replaced and deleted files go?", self.setup.old_folder)
        if folder:
            self.setup.old_folder = folder
            self._update()
        return bool(folder)

    def _update(self) -> None:
        self.folder_btn.setVisible(self.old.currentData() == FOLDER)
        old = OldVersions(self.ctx.vfs, self.setup.old, self.setup.old_folder)
        text = ""
        if self.setup.old == FOLDER:
            text = self.setup.old_folder
        elif self.setup.old == TRASH:
            other = [LETTERS[i] for i, side in enumerate(self.found.sides) if not old.uses_trash(side.fs, side.root)]
            if other:
                text = (f"{' and '.join(other)} {'has' if len(other) == 1 else 'have'} no trash: there they go to a hidden folder "
                        f"“{BIN}” in it, sorted by date. Empty it yourself now and then.")
        inside = next((LETTERS[i] for i, side in enumerate(self.found.sides) if self.setup.old == FOLDER and
                       is_inside(folder_key(self.setup.old_folder), folder_key(side.root))), "")
        if inside:
            text = f"{text} is inside {inside}, so it would be synchronised as well. Choose a folder outside"
        self.where.setText(text)
        self.where.setVisible(bool(text))
        self.start_btn.setEnabled((self.sure.isChecked() or self.sure.text() == "") and not inside)
