"""
ExtractDialog - where to extract, what to do with files that are there already, and what will be in the
destination afterwards. A PlanDialog (ui/plan/dialog.py), with these choices:

    6 files, 3 folders, 1.2 MB · ZIP
    To               [/home/me/Downloads            ] [Browse…]
                     [✓] Into a new folder  [project          ]
    Files that exist [Ask me each time ▾]        Password [•••] (when needed)

The list is what services/extracting.py will carry out, among what is in the folder already.
"""
from __future__ import annotations

import os
import shutil
from typing import List, NamedTuple, Optional

from PySide6.QtCore import QTimer, Signal, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton

from ..core.changes import DECIDE, NEW, OVERWRITE, SKIP
from ..core.fileinfo import FileEntry
from ..core.formatting import human_size, plural
from ..core.paths import name_of
from ..core.sorting import natural_key
from ..services import archives, extracting
from .elided_label import ElidedLabel
from .plan.dialog import PlanDialog
from .plan.view import TO, Line

MAX_EXISTING = 300         # items already in the destination that are listed
POLICIES = ((extracting.ASK, "Ask me each time"), (extracting.REPLACE, "Overwrite them"),
            (extracting.LEAVE, "Skip them (keep what is there)"), (extracting.RENAME, "Keep both (the new ones get other names)"))
WHY = {NEW: "", OVERWRITE: "", DECIDE: "you will be asked", SKIP: "there is one already"}


class Into(NamedTuple):
    """The folder that everything goes into."""
    name: str
    is_new: bool


class ExtractDialog(PlanDialog):
    chosen = Signal(object, str)          # (extracting.Extraction, password)

    def __init__(self, ctx, path: str, roots: Optional[List[str]], base: str, dest: str, parent=None) -> None:
        super().__init__(parent or ctx.main, ctx, f"Extract {os.path.basename(path)}", "extract", (NEW, OVERWRITE, DECIDE, SKIP),
                         self._line)
        self.path, self.roots, self.base = path, roots, base
        self.index: Optional[archives.Index] = None
        self.what: Optional[extracting.Extraction] = None
        self._into = ""                                      # (of what is being worked out)
        self._free: Optional[int] = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        self.about = ElidedLabel("Reading the archive…", self, objectName="Dim")
        self.options.addWidget(self.about)
        form = QGridLayout()
        form.setHorizontalSpacing(8)
        form.addWidget(QLabel("To", self), 0, 0)
        self.dest_edit = QLineEdit(dest, self)
        self.dest_edit.textChanged.connect(self._schedule)
        form.addWidget(self.dest_edit, 0, 1)
        browse = QPushButton("Browse…", self)
        browse.clicked.connect(self._browse)
        form.addWidget(browse, 0, 2)
        line = QHBoxLayout()
        self.into_check = QCheckBox("Into a new folder", self)
        self.into_name = QLineEdit(archives.stem(os.path.basename(path)), self)
        self.into_check.toggled.connect(self._schedule)
        self.into_check.toggled.connect(self.into_name.setEnabled)
        self.into_name.textChanged.connect(self._schedule)
        line.addWidget(self.into_check)
        line.addWidget(self.into_name, 1)
        form.addLayout(line, 1, 1)
        form.addWidget(QLabel("Files that exist", self), 2, 0)
        self.policy = QComboBox(self)
        for value, label in POLICIES:
            self.policy.addItem(label, value)
        self.policy.setCurrentIndex(max(0, self.policy.findData(ctx.settings.get("archives.conflicts", extracting.ASK))))
        self.policy.currentIndexChanged.connect(self._schedule)
        form.addWidget(self.policy, 2, 1)
        self.password_label = QLabel("Password", self)
        self.password = QLineEdit(self, placeholderText="needed for the encrypted files")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addWidget(self.password_label, 3, 0)
        form.addWidget(self.password, 3, 1)
        self.password_label.hide()
        self.password.hide()
        self.options.addLayout(form)
        self.preview_title = ElidedLabel("", self)
        self.preview_title.setStyleSheet("font-weight: bold;")
        self.options.addWidget(self.preview_title)
        self.bar.say("")
        self._timer = QTimer(self, singleShot=True, interval=180, timeout=self._look)
        ctx.runner.submit(lambda: archives.read_index(path), pool="misc", on_done=self._read, on_error=self._unreadable)

    # -- what is chosen ---------------------------------------------------------------------------------
    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Extract to", self.dest_edit.text())
        if folder:
            self.dest_edit.setText(folder)

    def folder(self) -> str:
        """The folder chosen..."""
        return os.path.expanduser(self.dest_edit.text().strip())

    def into(self) -> str:
        """...and the name of a new one in it that everything goes into ("" = none)."""
        return self.into_name.text().strip().strip("/\\") if self.into_check.isChecked() else ""

    def destination(self) -> str:
        return os.path.join(self.folder(), self.into()) if self.into() else self.folder()

    def _schedule(self, *_) -> None:
        self.what = None
        self.bar.say("Working it out…")
        if self.index is not None:
            self._timer.start()

    # -- reading ------------------------------------------------------------------------------------------
    def _read(self, index: archives.Index) -> None:
        self.index = index
        if self.roots is None:
            from .archive_ops import ArchiveOps
            self.about.setText(ArchiveOps.describe(index))
            own = self.ctx.settings.get("archives.new_folder", "auto")
            self.into_check.setChecked(own == "always" or own == "auto" and len(index.list(self.base)) != 1)      # (several: kept together)
        else:
            self.about.setText(plural(len(self.roots), "selected item") + (f" from {self.base}" if self.base else ""))
        self.into_name.setEnabled(self.into_check.isChecked())
        self.password_label.setVisible(index.encrypted)
        self.password.setVisible(index.encrypted)
        self._schedule()

    def _unreadable(self, exc) -> None:
        self.about.setText(f"Can't read this archive: {exc}")
        self.about.setStyleSheet(f"color: {self.ctx.theme.palette.get('error', '#d33')};")

    def _look(self) -> None:
        """What would be done, and what is there now."""
        folder, final, into = self.folder(), self.destination(), self.into()
        index, roots, base, policy = self.index, self.roots, self.base, self.policy.currentData()
        self._into = into
        found: dict = {}

        def make() -> list:
            what = extracting.plan_extract(index, final, roots, base, policy)
            planned = {into} if into else {i.rel.split("/", 1)[0] for i in what.items}
            found.update(what=what, there=os.path.isdir(folder), free=_free(folder))
            first = [Into(into, not os.path.isdir(final))] if into else []
            return [("", [*first, *what.items, *(_existing(folder, planned) if found["there"] else ())])]

        def then() -> None:
            self.what, self._free = found["what"], found["free"]
            self.view.show_column(TO, policy == extracting.RENAME)
            new = "" if found["there"] else " (a new folder)"
            self.preview_title.setText(f"“{name_of(folder)}”{new} after extracting")
        self.work_out(make, then)

    # -- the list -------------------------------------------------------------------------------------------
    def _line(self, row) -> Line:
        if isinstance(row, FileEntry):
            return Line("", row.name, is_dir=row.is_dir, why="Already here", path=row.path)
        if isinstance(row, Into):
            return Line(NEW if row.is_new else "", row.name, is_dir=True, why="" if row.is_new else "Already here")
        m = row.member
        folder, _, name = row.rel.rpartition("/")
        why = f"“{m.basename}” is there already" if row.renamed else WHY.get(row.status, "Already here" if m.is_dir else "")
        return Line(row.status, m.basename, "/".join(filter(None, (self._into, folder))), name if row.renamed else "",
                    None if m.is_dir else m.size, m.is_dir, why)

    def more(self) -> str:
        if self._free is None or self.what is None:
            return ""
        return f"{'only ' if self.what.bytes_to_write > self._free else ''}{human_size(self._free)} free"

    def accept(self) -> None:
        if self.what is not None:
            self.ctx.settings.set("archives.conflicts", self.policy.currentData())
            self.chosen.emit(self.what, self.password.text())
            super().accept()


def _existing(folder: str, planned: set) -> List[FileEntry]:
    """What is in ``folder`` besides what goes into it."""
    def is_dir(d) -> bool:
        try:
            return d.is_dir()
        except OSError:
            return False
    there = []
    try:
        with os.scandir(folder) as found:
            there = [FileEntry(d.name, d.path, folder, is_dir(d)) for d in found if d.name not in planned]
    except OSError:                                          # (it can't be read: then this can't be shown)
        pass
    if len(there) > MAX_EXISTING:
        there.sort(key=lambda e: (not e.is_dir, natural_key(e.name)))
        there[MAX_EXISTING:] = [FileEntry(f"… {len(there) - MAX_EXISTING:,} more", "", folder, False)]
    return there


def _free(folder: str) -> Optional[int]:
    """Room on the drive ``folder`` is on, or will be."""
    while folder and not os.path.isdir(folder):
        above = os.path.dirname(folder)
        folder = above if above != folder else ""
    try:
        return shutil.disk_usage(folder).free if folder else None
    except OSError:
        return None
