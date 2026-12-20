"""
SyncTab - the Sync utility: two or more folders side by side, and making them the same.
Tools -> Synchronise folders…, or right-click folders -> Synchronise.

    ┌ ⇄ Sync: Work ⇄ NAS          8,412 files compared just now · last synchronised 9 Dec ┐
    │ [Two-way][Mirror][Update]  Changes made in any folder go to the others...           │
    │ Show [Changes 12][To decide 1][New 3]...              Leaves out: Thumbs.db [Change] │
    │ A /home/me/Work                  │ → │ B smb://nas/Work                              │
    │ ▾ Documents  2 to change         │   │ ▾ Documents                                   │
    │   ● budget.xlsx   91 KB  Today   │ → │   ↻ budget.xlsx   84 KB  2026-11-28           │
    │ A: nothing to change   B: 1 new, 2 replaced    [1 file to decide] [Synchronise…]     │
    └──────────────────────────────────────────────────────────────────────────────────────┘

It takes the place of the panels (or a window of its own: Settings -> Behaviour -> Utilities), starts
with the folders open in them, and changes nothing until "Synchronise…" and "Start". Comparing is
services/sync/, copying the transfer engine: it runs in Transfers, and the result shows here.
"""
from __future__ import annotations

import os
import time
from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu,
                               QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.formatting import human_size, human_time, plural
from ...core.paths import folder_of, is_inside
from ...core.platform_info import home
from ...core.tasks import Cancelled
from ...core.transfer_model import BAD, CANCELLED, ERROR, NO_SPACE, Transfer
from ...services.disk_kind import MEMORY, NETWORK, STICK, disk_of
from ...services.lineup import Side
from ...services.old_versions import OldVersions
from ...services.sync import compare
from ...services.sync.compare import DECIDE, LEAVE, Comparison, Item
from ...services.sync.model import (ASK, BY_CONTENT, BY_DATE, LEAVE_OUT, LETTERS, MIRROR, MOST, NEWEST, TWO_WAY, UPDATE, SyncSetup,
                                    problem_with, short_names)
from ...services.sync.work import Work
from .. import dialogs
from ..elided_label import ElidedLabel
from ..segments import Segments
from ..utility.reading import ReadingTab
from . import look
from .review import ReviewDialog
from .saved import SavedPage, ask_name
from .sides import Sides

HINT = ("Click a version to use it in every folder. Click an arrow to leave that file alone, and again to undo. "
        "Right-click for more, also for several files at once.")


class SyncTab(ReadingTab):
    KIND = "sync"
    TITLE = "Sync"
    SHAPE = "sync"
    START = "Compare"
    CHOOSE = "Saved syncs…"
    AGAIN = "Compare again"
    AGAIN_TIP = "Read the folders again. Your choices are forgotten"

    def build(self, body: QVBoxLayout) -> None:
        self.setup = SyncSetup(folders=["", ""])
        self.found: Optional[Comparison] = None
        self.compared_at = 0.0
        self._running = ""                                   # the transfer that carries out what is shown
        super().build(body)
        self.back_btn = QPushButton("Back to the panels", self.header)
        self.back_btn.setToolTip("Your folders as they were. This stays as it is, and is back when you open Sync again")
        self.back_btn.clicked.connect(self._to_the_panels)
        self.header.buttons.addWidget(self.back_btn)
        self._unsubs.append(self.ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, self._transfer))

    # ==================================================================
    # The parts
    # ==================================================================
    def build_page(self) -> QWidget:
        self.stack = QStackedWidget(self)
        main = QWidget(self.stack)
        v = QVBoxLayout(main)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._options(main))
        v.addWidget(self._filter(main))
        self.sides = Sides(self.ctx, main)
        self.sides.chosen.connect(self._choose_version)
        self.sides.opened.connect(self._open_file)
        self.sides.menu_wanted.connect(self._menu)
        self.sides.folder_chosen.connect(self.set_folder)
        self.sides.browse_wanted.connect(self._browse)
        self.sides.remove_wanted.connect(self._remove_folder)
        self.sides.add_wanted.connect(self._add_folder)
        v.addWidget(self.sides, 1)
        # (what was found, or why there is nothing: in the place of the lines, under the address bars)
        self.idle.setParent(self.sides)
        self.hint = ElidedLabel(HINT, main, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        row = QHBoxLayout()
        row.setContentsMargins(12, 6, 12, 6)
        row.addWidget(self.hint)
        v.addLayout(row)
        v.addWidget(self._bottom(main))
        self.saved = SavedPage(self.ctx, self.stack)
        self.saved.opened.connect(self.open_saved)
        self.saved.back.connect(lambda: self.stack.setCurrentIndex(0))
        self.saved.save_wanted.connect(self._save)
        self.stack.addWidget(main)
        self.stack.addWidget(self.saved)
        return self.stack

    def _options(self, parent) -> QFrame:
        bar = QFrame(parent, objectName="UtilityPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        self.modes = Segments([(TWO_WAY, "Two-way"), (MIRROR, "Mirror"), (UPDATE, "Update")], bar)
        for mode, text in ((TWO_WAY, "Changes made in any of the folders go to the others, deletions too"),
                           (MIRROR, "The others become exact copies of one folder. What only they have is deleted"),
                           (UPDATE, "New and newer files go from one folder to the others. Nothing is deleted")):
            self.modes.buttons[mode].setToolTip(text)
        self.modes.chosen.connect(self._set_mode)
        row.addWidget(self.modes)
        self.from_label = QLabel("from", bar, objectName="Dim")
        row.addWidget(self.from_label)
        self.sources = Segments([(str(i), letter) for i, letter in enumerate(LETTERS)], bar)
        self.sources.chosen.connect(lambda i: self._set_source(int(i)))
        row.addWidget(self.sources)
        self.explain = ElidedLabel("", bar, mode=Qt.TextElideMode.ElideRight)
        row.addWidget(self.explain, 1)
        self.rule_label = QLabel("Changed in more than one", bar, objectName="Dim")
        self.rule_label.setToolTip("What to do with a file that changed in more than one of the folders")
        row.addWidget(self.rule_label)
        self.rule = QComboBox(bar)
        self.rule.addItem("ask me", ASK)
        self.rule.addItem("use newest", NEWEST)
        self.rule.activated.connect(self._set_rule)
        row.addWidget(self.rule)
        row.addWidget(QLabel("Compare by", bar, objectName="Dim"))
        self.compare_by = QComboBox(bar)
        self.compare_by.addItem("size and date", BY_DATE)
        self.compare_by.addItem("content", BY_CONTENT)
        self.compare_by.setToolTip("Size and date: fast, and what most programs go by.\nContent: reads every file that has the same size "
                                   "in more than one folder, and compares checksums. Sure, but slow")
        self.compare_by.activated.connect(self._set_compare)
        row.addWidget(self.compare_by)
        return bar

    def _filter(self, parent) -> QFrame:
        bar = QFrame(parent, objectName="UtilityPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 5, 12, 5)
        row.setSpacing(8)
        row.addWidget(QLabel("Show", bar, objectName="Dim"))
        self.filter = Segments(list(look.SHOW), bar)
        self.filter.set_current(look.CHANGES)
        self.filter.chosen.connect(self._show)
        row.addWidget(self.filter)
        self.leaves_out = ElidedLabel("", bar, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        self.leaves_out.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.leaves_out, 1)
        change = QPushButton("Change…", bar)
        change.clicked.connect(self._edit_left_out)
        row.addWidget(change)
        return bar

    def _bottom(self, parent) -> QFrame:
        bar = QFrame(parent, objectName="UtilityPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.figures = ElidedLabel("", bar, mode=Qt.TextElideMode.ElideRight)
        row.addWidget(self.figures, 1)
        self.decide_btn = QPushButton("", bar)
        self.decide_btn.setToolTip("Show only these")
        self.decide_btn.clicked.connect(lambda: self._show(DECIDE))
        row.addWidget(self.decide_btn)
        self.go_btn = QPushButton("Synchronise…", bar)
        self.go_btn.setToolTip("First you see what will happen; nothing starts before you confirm it")
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(self.review)
        row.addWidget(self.go_btn)
        return bar

    # -- what a ReadingTab asks ---------------------------------------------------------------------------
    def has_result(self) -> bool:
        return True                                          # (the page is always there: it has the folders to choose)

    def show_idle(self, text: str) -> None:
        """``text`` and the Compare button where the lines will be."""
        self.idle_label.setText(text)
        self.start_btn.setEnabled(not problem_with(self.setup.folders))
        self.start_btn.show()
        self.idle.show()
        self.page.show()
        self._place_idle()
        self.updated()

    def _place_idle(self) -> None:
        top = self.sides.panes[0].view.mapTo(self.sides, self.sides.panes[0].view.rect().topLeft()).y() if self.sides.panes else 0
        self.idle.setGeometry(0, top + 40, self.sides.width(), max(120, self.sides.height() - top - 40))
        self.idle.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.idle.isVisible():
            self._place_idle()

    def restore(self, state: dict) -> None:
        s = self.ctx.settings
        for mode, key in ((self.rule, "sync.rule"), (self.compare_by, "sync.compare")):
            mode.setCurrentIndex(max(0, mode.findData(s.get(key))))
        self.setup.leave_out = list(s.get("sync.leave_out") or LEAVE_OUT)
        self.setup.old, self.setup.old_folder = s.get("sync.old", "trash"), s.get("sync.old_folder", "")
        self.setup.rule, self.setup.compare = self.rule.currentData(), self.compare_by.currentData()
        if state.get("saved"):
            self.open_saved(state["saved"])
        else:
            self.set_folders(state.get("folders") or ["", ""], start=bool(state.get("scan")))

    def get_state(self) -> dict:
        return {"utility": self.KIND, "folders": list(self.setup.folders)}

    @property
    def path(self) -> str:
        return next((f for f in self.setup.folders if f), home())

    @property
    def title(self) -> str:
        return f"Sync: {self.setup.title}" if not problem_with(self.setup.folders) else self.TITLE

    def set_mode_label(self, in_window: bool) -> None:
        self.mode_btn.setText("Show in place of the panels" if in_window else "Open in a window")
        self.mode_btn.setToolTip("Move this into the main window, where the panels are" if in_window
                                 else "Move this into a window of its own")
        self.back_btn.setVisible(not in_window)

    def focus_view(self) -> None:
        self.sides.focus_list()

    def select_all(self) -> None:
        if self.sides.panes:
            self.sides.panes[0].view.selectAll()

    def refresh(self, soft: bool = True) -> None:
        """F5."""
        if self.found is not None and not self._running and not self._scanning:
            self.start()

    def _to_the_panels(self) -> None:
        place = self.ctx.utilities.window_of(self)
        if place is not None:
            place.put_away()

    # ==================================================================
    # The folders
    # ==================================================================
    def set_folders(self, folders: List[str], start: bool = False) -> None:
        """Other folders: what was found before has nothing to do with them."""
        folders = (list(folders) + ["", ""])[:max(2, min(len(folders), MOST))]
        self.cancel()
        self._running = ""
        self.setup.folders = folders
        self.setup.source = self.setup.source if self.setup.source < len(folders) else 0
        self.setup.id = self.setup.name = ""
        self.found = None
        self.sides.locked = False
        self.sides.set_folders(folders)
        self.sides.set_found(None)
        self._update()
        problem = problem_with(folders)
        self.show_idle(problem or "Compare the folders to see what differs. Nothing is changed by that.")
        self._look_at_places()
        if start and not problem:
            self.start()

    def set_folder(self, number: int, path: str) -> None:
        try:
            path = self.ctx.vfs.from_user_input(path)
            path = self.ctx.vfs.resolve(path).normalize(path)
        except OSError as exc:
            self.ctx.commands.status(str(exc), "error")
            return
        if path != self.setup.folders[number]:
            self.set_folders([path if i == number else f for i, f in enumerate(self.setup.folders)])

    def _browse(self, number: int) -> None:
        here = self.setup.folders[number]
        folder = QFileDialog.getExistingDirectory(self, f"Folder {LETTERS[number]}", here if os.path.isdir(here) else "")
        if folder:
            self.set_folder(number, folder)

    def _add_folder(self) -> None:
        if len(self.setup.folders) < MOST:
            self.set_folders(self.setup.folders + [""])
            self._browse(len(self.setup.folders) - 1)

    def _remove_folder(self, number: int) -> None:
        if len(self.setup.folders) > 2:
            self.setup.source = 0 if self.setup.source >= number else self.setup.source
            self.set_folders([f for i, f in enumerate(self.setup.folders) if i != number])

    def _look_at_places(self) -> None:
        """Under each address bar: what kind of place it is, and how much room there is."""
        folders = list(self.setup.folders)

        def place(path: str) -> str:
            if not path:
                return "No folder yet: type one above, or choose it with …"
            fs = self.ctx.vfs.resolve(path)
            what = f"Server ({fs.scheme.upper()})"
            if fs.is_local:
                what = {STICK: "USB stick or memory card", NETWORK: "Network drive",
                        MEMORY: "In this computer's memory"}.get(disk_of(path).kind, "This computer")
            usage = fs.disk_usage(path)
            return what + (f" · {human_size(usage[2])} free" if usage else "")

        def look_at(i: int, path: str) -> None:
            self.ctx.runner.submit(lambda: place(path), pool="misc", on_error=lambda exc: None,
                                   on_done=lambda text: self.sides.set_about(i, text) if self.setup.folders == folders else None)
        for i, path in enumerate(folders):
            look_at(i, path)

    # ==================================================================
    # Comparing
    # ==================================================================
    def start(self) -> None:
        problem = problem_with(self.setup.folders)
        if problem:
            self.show_idle(problem)
            return
        self.stack.setCurrentIndex(0)
        token = self.begin("Reading the folders…")
        self.sides.locked = True
        # (a copy: what is being synchronised doesn't change when you choose something else here)
        setup, report = SyncSetup.from_dict(self.setup.to_dict()), self.reporter(token)
        resolve, memories = self.ctx.vfs.resolve, self.ctx.sync_memories
        self.ctx.runner.submit(
            lambda: compare.read(setup, [Side(resolve(f), f) for f in setup.folders], memories, token, report),
            pool="misc", token=token, on_done=lambda found: self._compared(token, found),
            on_error=lambda exc: self._failed(token, exc))
        self._update()

    def rescan(self) -> None:
        self.start()

    def _compared(self, token, found: Comparison) -> None:
        if not self.ended(token):
            return
        self.found, self.compared_at = found, time.time()
        self._running = ""
        self.sides.locked = False
        self.idle.hide()
        if not any(found.counts[k] for k in compare.CHANGES) or self.filter.group.checkedButton() is None:
            self.filter.set_current(look.CHANGES)
            self.sides.rows.show = look.CHANGES
        self.sides.set_found(found)
        self._update()
        self.focus_view()
        self._look_at_places()

    def _failed(self, token, exc) -> None:
        if not self.ended(token):
            return
        self.sides.locked = False
        if not isinstance(exc, Cancelled):
            self.found = None
            self.sides.set_found(None)
            self.show_idle(str(exc))
        self._update()

    def cancelled(self) -> None:
        self.sides.locked = bool(self._running)
        if self.found is None:
            self.show_idle("Cancelled. Nothing was changed.")
        self._update()

    # ==================================================================
    # How
    # ==================================================================
    def _set_mode(self, mode: str) -> None:
        self._change(mode=mode)

    def _set_source(self, source: int) -> None:
        self._change(source=source)

    def _set_rule(self) -> None:
        self.ctx.settings.set("sync.rule", self.rule.currentData())
        self._change(rule=self.rule.currentData())

    def _set_compare(self) -> None:
        self.ctx.settings.set("sync.compare", self.compare_by.currentData())
        changed = self.setup.compare != self.compare_by.currentData()
        self.setup.compare = self.compare_by.currentData()
        if changed and (self.found is not None or self._scanning) and not self._running:
            self.start()                                     # (the files have to be looked at in another way)

    def _change(self, **how) -> None:
        """Another way to do it: the same files, looked at again in the background."""
        keeps_choices = set(how) == {"rule"}
        for key, value in how.items():
            setattr(self.setup, key, value)
            if self.found is not None and not self._running:
                setattr(self.found.setup, key, value)
        if self.found is not None and not self._running:
            if not keeps_choices:
                self.found.forget_choices()
            self._work_out()
        self._update()

    def _work_out(self) -> None:
        found = self.found
        token = self.begin()
        self.sides.locked = True
        self.ctx.runner.submit(lambda: found.decide_again(token), pool="misc", token=token,
                               on_done=lambda _r: self._worked_out(token), on_error=lambda exc: self._failed(token, exc))

    def _worked_out(self, token) -> None:
        if self.ended(token):
            self.sides.locked = False
            self.sides.refresh()
            self._update()

    def _edit_left_out(self) -> None:
        dialog = LeaveOutDialog(self, self.setup.leave_out)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.setup.leave_out = dialog.names()
        self.ctx.settings.set("sync.leave_out", self.setup.leave_out)
        self._update()
        if self.found is not None and not self._running:
            self.start()

    def _leave_out_too(self, name: str) -> None:
        """(From the menu.) Nothing has to be read again for it."""
        self.setup.leave_out = self.setup.leave_out + [name]
        self.ctx.settings.set("sync.leave_out", self.setup.leave_out)
        self.found.leave_out_too(name)
        self.sides.refresh()
        self._update()

    # ==================================================================
    # Choosing
    # ==================================================================
    def _choose_version(self, items: List[Item], choice: Optional[int]) -> None:
        if self.found is None or self.sides.locked:
            return
        if self.found.choose(items, choice):
            self.sides.repaint_all()
            self._update()
        else:
            self._work_out()

    def _menu(self, i: int, item: Item, pos) -> None:
        found = self.found
        items = self.sides.selected()
        if item not in items:
            items = [item]
        menu = QMenu(self)
        able = [each for each in items if self.sides.may_choose(each) or each.is_dir and not self.sides.locked]
        files = [f for each in able for f in (each.walk() if each.is_dir else (each,)) if not f.is_dir and f.kind != compare.SAME]
        if files:
            what = "this file" if len(items) == 1 and not item.is_dir else plural(len(files), "file")
            for n, letter in enumerate(LETTERS[:found.count]):
                has = sum(1 for f in files if f.has(n))
                text = f"Use {letter}'s version of {what} in every folder" if has else \
                    f"Delete {what} everywhere: {letter} doesn't have {'it' if len(files) == 1 else 'them'}"
                lacks = len(files) - has
                if has and lacks:
                    text += f" ({lacks:,} of them {'is not' if lacks == 1 else 'are not'} in {letter}: deleted)"
                menu.addAction(text).triggered.connect(lambda _=False, c=n: self._choose_version(able, c))
            menu.addAction(f"Leave {what} alone").triggered.connect(lambda: self._choose_version(able, LEAVE))
            if any(f.choice is not None for f in files):
                menu.addAction("Undo my choice").triggered.connect(lambda: self._choose_version(able, None))
            menu.addSeparator()
        if len(items) == 1:
            for n, letter in enumerate(LETTERS[:found.count]):
                v = item.versions[n]
                if v is None:
                    continue
                if not item.is_dir:
                    menu.addAction(f"Open {letter}'s version").triggered.connect(lambda _=False, p=v.path: self._open_file(p))
                menu.addAction(f"Show it in {short_names(self.setup.folders)[n]} ({letter})").triggered.connect(
                    lambda _=False, p=v.path: self.navigate(folder_of(p), select=[p]))
            menu.addSeparator()
            if not self.sides.locked and not item.left_out:
                suffix = os.path.splitext(item.name)[1]
                names = [f"{item.name}/" if item.is_dir else item.name] + ([f"*{suffix}"] if suffix and not item.is_dir else [])
                for name in names:
                    menu.addAction(f"Always leave out “{name}”").triggered.connect(lambda _=False, n=name: self._leave_out_too(n))
                menu.addSeparator()
        menu.addAction("Open all folders").triggered.connect(lambda: self.sides.open_all(True))
        menu.addAction("Close all folders").triggered.connect(lambda: self.sides.open_all(False))
        menu.exec(pos)

    def _open_file(self, path: str) -> None:
        self.ctx.commands.open_file(path)

    def _show(self, show: str) -> None:
        self.filter.set_current(show)
        self.sides.set_show(show)
        self._say_when_empty()

    # ==================================================================
    # Doing it
    # ==================================================================
    def review(self) -> None:
        if self.found is None or self.sides.locked:
            return
        busy = next((t for t in self.ctx.transfer_log.active() if t.kind == "sync" and
                     any(is_inside(a, b) or is_inside(b, a) for a in t.sources for b in self.setup.folders)), None)
        if busy is not None:
            dialogs.info(self, "Already being synchronised", f"“{busy.title}” is still running, and has one of these folders. "
                                                             "Wait until it has finished, then compare again.")
            return
        dialog = ReviewDialog(self, self.ctx, self.found)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self.setup.old, self.setup.old_folder = self.found.setup.old, self.found.setup.old_folder
        self.ctx.settings.set("sync.old", self.setup.old)
        self.ctx.settings.set("sync.old_folder", self.setup.old_folder)
        if accepted:
            self.synchronise()

    def synchronise(self) -> Transfer:
        """Start what is shown."""
        found, setup = self.found, self.found.setup
        old = OldVersions(self.ctx.vfs, setup.old, setup.old_folder, self.ctx.transfers.copy_to)
        work = Work(found, old, self.ctx.sync_memories)
        self.sides.locked = True
        t = self.ctx.transfers.start_plan("sync", setup.title, setup.folders, work.plan)
        self._running = t.id
        if setup.id:
            _note_when_done(self.ctx, setup.id, t.id)
        self._update()
        return t

    def _transfer(self, event: str, transfer: Transfer) -> None:
        if event != "finished" or transfer.id != self._running:
            return
        self._running = ""
        self.sides.locked = False
        self.compared_at = time.time()
        self.sides.refresh()
        self._update()
        self._look_at_places()
        if self.found is not None and self.found.memory.trouble:
            self.ctx.commands.status(self.found.memory.trouble, "error")

    # ==================================================================
    # Saved ones
    # ==================================================================
    def _choose(self) -> None:
        self.saved.save_btn.setEnabled(not problem_with(self.setup.folders))
        self.stack.setCurrentIndex(0 if self.stack.currentIndex() else 1)

    def _save(self) -> None:
        name = ask_name(self, self.setup)
        if name:
            same = next((s for s in self.ctx.syncs.syncs if s.name == name), None)
            if same is not None and not dialogs.confirm(self, "Save this sync", f"There is a “{name}” already. Replace it?", "Replace"):
                return
            self.setup.name, self.setup.id = name, same.id if same is not None else ""
            self.ctx.syncs.put(self.setup)
            if self.found is not None:
                self.found.setup.name, self.found.setup.id = self.setup.name, self.setup.id
            self.saved.refresh(self.setup.id)
            self._update()

    def open_saved(self, sync_id: str) -> None:
        setup = self.ctx.syncs.get(sync_id)
        if setup is None:
            return
        self.set_folders(setup.folders)
        self.setup = SyncSetup.from_dict(setup.to_dict())
        self.stack.setCurrentIndex(0)
        self.start()

    # ==================================================================
    # What it says
    # ==================================================================
    def _update(self) -> None:
        setup, found = self.setup, self.found
        n = len(setup.folders)
        self.modes.set_current(setup.mode)
        one_way = setup.from_one
        for w in (self.from_label, self.sources):
            w.setVisible(one_way)
        for i in range(MOST):
            self.sources.buttons[str(i)].setVisible(i < n)
        self.sources.set_current(str(setup.source))
        for w in (self.rule_label, self.rule):
            w.setVisible(not one_way)
        self.rule.setCurrentIndex(max(0, self.rule.findData(setup.rule)))
        self.compare_by.setCurrentIndex(max(0, self.compare_by.findData(setup.compare)))
        self.explain.setText(look.what_it_does(setup))
        self.leaves_out.setText("Leaves out: " + (", ".join(setup.leave_out) or "nothing"))
        for key, label in look.SHOW:
            count = "" if found is None else sum(found.counts.values()) if key == look.ALL else \
                sum(found.counts[k] for k in compare.CHANGES) if key == look.CHANGES else found.counts[key]
            self.filter.set_label(key, f"{label} {count:,}" if found is not None else label)
        busy = bool(self._running)
        for w in (self.modes, self.sources, self.rule, self.compare_by, self.rescan_btn):
            w.setEnabled(not busy and not (w is self.rescan_btn and self._scanning))
        self.figures.setText("" if found is None else "      ".join(
            f"{LETTERS[i]}: {look.total_text(total)}" for i, total in enumerate(found.totals)))
        left = found.counts[DECIDE] if found is not None else 0
        self.decide_btn.setVisible(left > 0)
        self.decide_btn.setText(f"{plural(left, 'file')} to decide")
        work = found is not None and any(t.new or t.replaced or t.renamed or t.deleted for t in found.totals)
        self.go_btn.setEnabled(found is not None and not busy and not self._scanning and (work or not found.memory.when))
        self.go_btn.setText("Synchronising… (see Transfers)" if busy else "Synchronise…")
        self.header.title_label.setText(self.title)
        self.header.set_subtitle(self._subtitle())
        alike = found.alike if found is not None else 0
        self.hint.setText(HINT if not alike else f"{plural(alike, 'file')} to decide {'has' if alike == 1 else 'have'} the same size "
                          "everywhere and only another date: compare by content to see whether they are the same.")
        self._say_when_empty()
        self.updated()

    def _subtitle(self) -> str:
        found = self.found
        if found is None:
            return "Keep folders the same: on this computer, on a stick, on a server"
        when = f"last synchronised: {human_time(found.memory.when)}" if found.memory.when else "not synchronised with each other yet"
        return f"{look.counts_text(found)} · compared: {human_time(self.compared_at)} · {when}"

    def _say_when_empty(self) -> None:
        """Nothing to show in the lines: say why."""
        if self.found is None or self._scanning:
            return
        if self.sides.rows.items:
            self.idle.hide()
            return
        show = self.sides.rows.show
        self.start_btn.hide()
        same = show == look.CHANGES and not self.found.counts[compare.LEFT]
        self.idle_label.setText("The folders are the same" if same else "Nothing to do" if show == look.CHANGES else "Nothing of this kind")
        self.idle.show()
        self._place_idle()

    def summary(self) -> str:
        return "" if self.found is None else look.counts_text(self.found)

    def _on_theme(self) -> None:
        super()._on_theme()
        self.sides.restyle()


def how_it_went(t: Transfer) -> str:
    """One line for the list of saved syncs: "31 copied (84 MB), 2 removed, no problems"."""
    if t.state == CANCELLED:
        return "Cancelled"
    if t.state in (NO_SPACE, ERROR):
        return t.message
    if t.failed:
        first = next((f.error for f in t.files if f.state in BAD and f.error), "")
        return f"{plural(t.failed, 'item')} failed" + (f": {first}" if first else "")
    return f"{t.did()}, no problems" if t.files else "Nothing to do: they were the same"


def _note_when_done(ctx, sync_id: str, transfer_id: str) -> None:
    """How a saved sync went is kept with it, whatever becomes of the tab that started it."""
    def heard(event: str, transfer: Transfer) -> None:
        if event == "finished" and transfer.id == transfer_id:
            unsubscribe()
            ctx.syncs.note(sync_id, {"when": time.time(), "text": how_it_went(transfer), "ok": transfer.ok})
    unsubscribe = ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, heard)


class LeaveOutDialog(QDialog):
    """What takes no part: one name a line."""

    def __init__(self, parent, names: List[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Leave out of the sync")
        self.resize(460, 420)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("One name a line. * stands for any text; a / at the end means folders only:\n"
                           "Thumbs.db     *.tmp     node_modules/     Website/cache/", self, objectName="Dim"))
        self.edit = QPlainTextEdit("\n".join(names), self)
        v.addWidget(self.edit, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.RestoreDefaults, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            lambda: self.edit.setPlainText("\n".join(LEAVE_OUT)))
        v.addWidget(buttons)

    def names(self) -> List[str]:
        return [line.strip() for line in self.edit.toPlainText().splitlines() if line.strip()]
