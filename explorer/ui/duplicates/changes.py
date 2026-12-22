"""
ChangesDialog - what a merge will do, or duplicates going to the trash, before it is done: the plan dialog of
every tool (ui/plan/dialog.py), with a plan of services/merging.py or services/duplicates.py in it.

    ChangesDialog(tab, "Merge", "merge", title, [dest], make).open()       ``make(old)`` -> services/plan.Plan

Run has the copy engine carry out exactly the plan that is shown. TEST BUILD: while duplicates.CHANGES_ENABLED is
off, everything is worked out and shown, and Run stays off.
"""
from __future__ import annotations

import os
from typing import Callable, List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from ...core.changes import DELETE, NEW, OVERWRITE
from ...core.transfer_model import FileItem
from ...services import duplicates as dup
from ...services.merging import LETTERS
from ...services.old_versions import OldVersions
from ...services.plan import Plan
from ..plan.dialog import PlanDialog
from ..plan.view import Line, line_of_file


def _whole(f: FileItem) -> bool:
    """A folder that goes with all that is in it: one of the copies, or a copy inside another one."""
    return f.is_dir and f.action == "remove"


class ChangesDialog(PlanDialog):
    def __init__(self, tab, title: str, kind: str, about: str, folders: List[str], make: Callable[[OldVersions], Plan],
                 copies: Sequence[str] = (), note: str = "", tree: bool = True, verify: Optional[Callable[[], None]] = None) -> None:
        """``about``: what it is called in Transfers. ``copies``: the copies of a folder that are merged.
        ``verify``: they aren't known for sure to be the same yet - this finds out, and then it is asked again."""
        super().__init__(tab, tab.ctx, title, "duplicates", (NEW, OVERWRITE, DELETE), self._line, tree)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.plan: Optional[Plan] = None
        self._into = folders[0]
        self._copies = [(root.rstrip(os.sep) + os.sep, LETTERS[i]) for i, root in enumerate(copies)]
        self._verify = verify
        if verify is not None:
            button = QPushButton("Verify with checksums", self)
            button.clicked.connect(self.reject)
            button.clicked.connect(verify)
            self.bar.add(button)
        self.say(note)
        old = OldVersions(tab.ctx.vfs, "trash", copy=tab.ctx.transfers.copy_to)
        made: List[Plan] = []

        def work() -> List[Tuple[str, List[FileItem]]]:
            made.append(make(old))
            return self._groups(made[0])

        def shown() -> None:
            self.plan = made[0]
        self.accepted.connect(lambda: tab.run_plan(kind, about, folders, self.plan))
        self.work_out(work, shown)

    def _groups(self, plan: Plan) -> List[Tuple[str, List[FileItem]]]:
        files = plan.files()
        if not self._copies:
            return [("", files)]
        groups = ((f"Into {self._into}", [f for f in files if not _whole(f)]),
                  ("Then, if all of that went well", [f for f in files if _whole(f)]))
        return [group for group in groups if group[1]]

    def _line(self, f: FileItem) -> Line:
        if _whole(f):
            letter = self._letter(f.src + os.sep)
            return Line(DELETE, f.src, is_dir=True, why=f"{f'copy {letter}, ' if letter else ''}with all that is in it", path=f.src)
        if f.is_dir and f.dst == self._into:                 # the new folder everything goes into: the group's own row
            return Line(NEW, "", is_dir=True)
        letter = self._letter(f.src) if f.dst and f.src else ""
        return line_of_file(f, f"from {letter}" if letter else "")

    def _letter(self, path: str) -> str:
        return next((letter for root, letter in self._copies if path.startswith(root)), "")

    def why_not(self) -> str:
        if not dup.CHANGES_ENABLED:
            return "This is a test build: changes are switched off"
        return "Verify with checksums first" if self._verify is not None else ""
