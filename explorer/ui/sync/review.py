"""
Before a sync starts: what will happen in each folder, file by file (the plan dialog of every tool,
ui/plan/dialog.py), where replaced and deleted files go, and what is worth a second look. Deleting much of a
folder has to be confirmed with a tick.

    dialog = ReviewDialog(parent, ctx, found)
    if dialog.exec() == dialog.DialogCode.Accepted: dialog.work        exactly what was shown (services/sync/work.py)
"""
from __future__ import annotations

from typing import List, NamedTuple, Optional, Tuple

from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton

from ...core.changes import DELETE, NEW, OVERWRITE, RENAME, kind_of
from ...core.formatting import plural
from ...core.pace import by_turns
from ...core.paths import folder_key, is_inside
from ...core.transfer_model import FileItem
from ...services.old_versions import BIN, FOLDER, NOWHERE, TRASH, OldVersions
from ...services.sync.compare import DECIDE, Comparison
from ...services.sync.model import LETTERS
from ...services.sync.work import Of, Work
from ..elided_label import ElidedLabel, WrapLabel
from ..plan.dialog import PlanDialog
from ..plan.view import Line

HOW = ("Each file is copied under a temporary name{}, and then put in place: stopping halfway never leaves a broken file. "
       "What is deleted goes last of all, and only if everything else went well.")


class Row(NamedTuple):
    f: FileItem
    rel: str                                                 # the way to it in its folder
    why: str
    count: int                                               # files that go with it


def _line(row: Row) -> Line:
    f = row.f
    way, _, name = row.rel.rpartition("/")
    return Line(kind_of(f), name, way, size=None if f.is_dir else f.size, is_dir=f.is_dir, why=row.why,
                path=f.src or f.dst, count=row.count)


class ReviewDialog(PlanDialog):
    def __init__(self, parent, ctx, found: Comparison) -> None:
        super().__init__(parent, ctx, f"Synchronise {found.setup.title}", "sync", (NEW, OVERWRITE, RENAME, DELETE), _line)
        self.found, self.setup = found, found.setup
        self.work: Optional[Work] = None                     # (what is shown)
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
        self.where = ElidedLabel("", self, objectName="Dim")
        line.addWidget(self.where, 1)
        self.options.addLayout(line)
        how = WrapLabel(HOW.format(", checked" if ctx.settings.get("transfers.verify") else ""), self, objectName="Dim")
        self.layout().insertWidget(self.layout().indexOf(self.bar), how)
        self.say(self._notes())
        much = [text for text in map(found.much_goes, range(found.count)) if text]
        self.ask_to_be_sure("Yes, delete " + " and ".join(much) if much else "")
        self._why_not = ""
        self._make()

    # -- the plan -------------------------------------------------------------------------------------------
    def _make(self) -> None:
        """It depends on where old versions go: a folder that is deleted goes to the trash in one piece."""
        self.folder_btn.setVisible(self.setup.old == FOLDER)
        old = OldVersions(self.ctx.vfs, self.setup.old, self.setup.old_folder, self.ctx.transfers.copy_to)
        work = Work(self.found, old, self.ctx.sync_memories)
        said: List[Tuple[str, str]] = []

        def groups() -> List[Tuple[str, List[Row]]]:
            said.append(self._look_at(old))
            work.plan()
            rows: List[List[Row]] = [[] for _ in self.found.sides]
            for f in by_turns(work.files):
                of = work.of[id(f)]
                rows[of.folder].append(self._row(f, of))
            return [(f"{LETTERS[i]}   {side.root}", rows[i]) for i, side in enumerate(self.found.sides) if rows[i]]

        def shown() -> None:
            self.work = work
            text, self._why_not = said[0]
            self.where.setText(text)
        self.work_out(groups, shown)

    @staticmethod
    def _row(f: FileItem, of: Of) -> Row:
        item, count, why = of.item, 1, ""
        if of.was is not None:
            why = f"from {of.was[0]}"
        elif f.is_dir and f.action == "remove":              # (in one piece)
            go = [each for each in item.walk() if each.act(of.folder) == DELETE]
            files = sum(1 for each in go if not each.is_dir)
            count = sum(1 for each in go if each.counted)
            why = f"with the {f'{files:,} files' if files > 1 else 'file'} in it"
        elif f.replace and item.older(of.folder):
            why = "with an older version"
        return Row(f, item.rel, why, count)

    # -- what is worth knowing -------------------------------------------------------------------------------
    def _notes(self) -> str:
        found, notes = self.found, []
        left = found.counts[DECIDE]
        if left:
            notes.append(f"{plural(left, 'file')} still to decide: left alone this time.")
        gone = sum(t.delete for t in found.totals)
        if not any(found.totals):
            notes.append("There is nothing to copy. Running it only writes down what is in the folders now, so that the next "
                         "time it is known what was changed and deleted.")
        elif not gone:
            notes.append("Nothing is deleted.")
        older = sum(t.older for t in found.totals)
        if older:
            notes.append(f"{plural(older, 'newer file')} {'is' if older == 1 else 'are'} replaced by an older version.")
        if found.unread:
            notes.append(f"{plural(len(found.unread), 'folder')} couldn't be read: what is in "
                         f"{'it' if len(found.unread) == 1 else 'them'} is left alone.")
        return " ".join(notes)

    def why_not(self) -> str:
        return self._why_not

    def always(self) -> bool:
        return not self.found.memory.when

    # -- where old versions go -------------------------------------------------------------------------------
    def _old_changed(self) -> None:
        how = self.old.currentData()
        if how == self.setup.old:
            return
        if how == FOLDER and not self.setup.old_folder and not self._pick_folder():
            self.old.setCurrentIndex(self.old.findData(self.setup.old))
            return
        self.setup.old = how
        self._make()

    def _choose(self) -> None:
        if self._pick_folder():
            self._make()

    def _pick_folder(self) -> bool:
        folder = QFileDialog.getExistingDirectory(self, "Where should replaced and deleted files go?", self.setup.old_folder)
        if folder:
            self.setup.old_folder = folder
        return bool(folder)

    def _look_at(self, old: OldVersions) -> Tuple[str, str]:
        """(Worker thread) What there is to know about the place, and why it can't be used."""
        if self.setup.old == FOLDER:
            folder = self.setup.old_folder
            inside = next((LETTERS[i] for i, side in enumerate(self.found.sides) if
                           is_inside(folder_key(folder), folder_key(side.root))), "")
            return folder, f"The folder for old versions is inside {inside}, so it would be synchronised as well" if inside else ""
        other = [LETTERS[i] for i, side in enumerate(self.found.sides) if not old.uses_trash(side.fs, side.root)] \
            if self.setup.old == TRASH else []
        return "" if not other else (f"{' and '.join(other)} {'has' if len(other) == 1 else 'have'} no trash: there they go to a "
                                     f"hidden folder “{BIN}”, sorted by date. Empty it yourself now and then."), ""
