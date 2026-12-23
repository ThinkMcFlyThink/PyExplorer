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

It starts with the folders open in the panels, and changes nothing until "Synchronise…" and "Run".
Comparing is services/sync/, copying the transfer engine.

While it runs the same lists show how far each file is (live.Run), and in the place of the figures is how far
all of it is (foot.py). What became of each file stays on show until the folders are compared again. It goes on
if the tab is closed, and Sync opened again for these folders shows it again.
"""
from __future__ import annotations

import os
import time
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QStackedWidget, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.formatting import human_size, human_time, plural
from ...core.paths import is_inside
from ...core.platform_info import home
from ...core.tasks import Cancelled
from ...core.transfer_model import BAD, CANCELLED, ERROR, NO_SPACE, Transfer
from ...services.disk_kind import MEMORY, NETWORK, STICK, disk_of
from ...services.lineup import Side
from ...services.old_versions import OldVersions
from ...services.sync import compare
from ...services.sync.compare import DECIDE, LEAVE, Comparison, Item
from ...services.sync.model import (ASK, BY_CONTENT, BY_DATE, LEAVE_OUT, LETTERS, MIRROR, MOST, NEWEST, TWO_WAY, UPDATE, SyncSetup,
                                    problem_with)
from ...services.sync.work import STALE, Work
from .. import dialogs
from ..elided_label import ElidedLabel, reserve
from ..file_rows import file_row
from ..menus import add, named
from ..order_combo import OrderCombo
from ..segments import Segments
from ..utility.hosted import FIGURE_SPACE
from ..utility.reading import ReadingTab
from . import live, look
from .foot import Foot, Step
from .leave_out import LeaveOutDialog
from .live import Run
from .review import ReviewDialog
from .saved import SavedPage, ask_name
from .sides import Sides

HINT = ("Click a version to use it in every folder. Click an arrow to leave that file alone, and again to undo. "
        "Right-click for more, also for several files at once.")
TICK, HIDDEN = 50, 1000                                      # ms between two looks at a sync that runs (not on show: the title only)
WAIT = 10                                                    # ...but so many times what the last look took: it is there to copy
TEXTS = 0.2                                                  # seconds between two changes of the texts: they are to be read


class SyncTab(ReadingTab):
    KIND = "sync"
    TITLE = "Sync"
    SHAPE = "sync"
    START = "Compare"
    CHOOSE = "Saved syncs…"
    AGAIN = "Compare again"
    AGAIN_TIP = "Read the folders again. Your choices are forgotten"
    WINDOW_SIZE = (1180, 744)                                # (folders side by side need the width)

    def build(self, body: QVBoxLayout) -> None:
        self.setup = SyncSetup(folders=["", ""])
        self.found: Optional[Comparison] = None
        self.compared_at = 0.0
        self.run: Optional[Run] = None                       # the sync on show: it runs, or this is how it went
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._tick)
        self._texts_at = 0.0                                 # when the texts are to change next
        self._percent = -1                                   # what the title says
        self._built = (0, 0)                                 # files done and failed when the rows were made
        super().build(body)
        self._unsubs += [self.ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, self._transfer),
                         self.ctx.bus.subscribe(Topics.HISTORY_CHANGED, self._history_changed),
                         self.ctx.bus.subscribe(Topics.SETTINGS_CHANGED, self._on_setting)]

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
        self.bottom = QStackedWidget(main)
        self.bottom.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.foot = Foot(self.ctx, self.bottom)
        self.foot.again.connect(self.start)
        self.bottom.addWidget(self._figures(self.bottom))
        self.bottom.addWidget(self.foot)
        v.addWidget(self.bottom)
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
        self.filters = QStackedWidget(bar)
        self.filter = Segments(list(look.SHOW), self.filters)
        self.filter.set_current(look.CHANGES)
        self.filter.chosen.connect(self._show)
        self.run_filter = Segments(list(live.SHOW), self.filters)
        self.run_filter.chosen.connect(self._show_of_run)
        self._colour_failed()
        self.filters.addWidget(self.filter)
        self.filters.addWidget(self.run_filter)
        row.addWidget(self.filters)
        self.leaves_out = ElidedLabel("", bar, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        self.leaves_out.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.leaves_out, 1)
        self.leave_out_btn = QPushButton("Change…", bar)
        self.leave_out_btn.clicked.connect(self._edit_left_out)
        row.addWidget(self.leave_out_btn)
        return bar

    def _figures(self, parent) -> QWidget:
        page = QWidget(parent)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.hint = ElidedLabel(HINT, page, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        row = QHBoxLayout()
        row.setContentsMargins(12, 6, 12, 6)
        row.addWidget(self.hint)
        v.addLayout(row)
        bar = QFrame(page, objectName="UtilityPanel")
        v.addWidget(bar)
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.figures = ElidedLabel("", bar, mode=Qt.TextElideMode.ElideRight)
        row.addWidget(self.figures, 1)
        self.order_label = QLabel("Order", bar, objectName="Dim")
        row.addWidget(self.order_label)
        self.order = OrderCombo(bar, as_in_settings=True)
        self.order.setToolTip("Which files go first, for this sync. (A saved sync keeps it)")
        self.order.activated.connect(self._set_order)
        row.addWidget(self.order)
        self.decide_btn = QPushButton("", bar)
        self.decide_btn.setToolTip("Show only these")
        self.decide_btn.clicked.connect(lambda: self._show(DECIDE))
        row.addWidget(self.decide_btn)
        self.go_btn = QPushButton("Synchronise…", bar)
        self.go_btn.setToolTip("First you see what will happen; nothing starts before you confirm it")
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(self.review)
        row.addWidget(self.go_btn)
        return page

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
    def name(self) -> str:
        return f"Sync: {self.setup.title}" if not problem_with(self.setup.folders) else self.TITLE

    @property
    def title(self) -> str:
        done = self.progress
        return self.name if done is None else f"{f'{done * 100:.0f}'.rjust(3, FIGURE_SPACE)} % · {self.name}"

    @property
    def progress(self) -> Optional[float]:
        """0..1 while a sync runs, else None. (The tab is shaded as far.)"""
        return self.run.transfer.progress if self._running else None

    def focus_view(self) -> None:
        self.sides.focus_list()

    def select_all(self) -> None:
        if self.sides.panes:
            self.sides.panes[0].view.selectAll()

    def refresh(self, soft: bool = True) -> None:
        """F5."""
        if self.found is not None and not self._running and not self._scanning:
            self.start()

    # ==================================================================
    # The folders
    # ==================================================================
    def set_folders(self, folders: List[str], start: bool = False) -> None:
        """Other folders: what was found before has nothing to do with them."""
        folders = (list(folders) + ["", ""])[:max(2, min(len(folders), MOST))]
        self.cancel()
        self._leave_run()
        self.setup.folders = folders
        self.setup.source = self.setup.source if self.setup.source < len(folders) else 0
        self.setup.id = self.setup.name = ""
        self.found = None
        self.sides.locked = False
        self.sides.set_folders(folders)
        run = next((r for r in self.ctx.sync_runs if r.found.setup.folders == folders), None)
        if run is not None:                                  # (it was started here, and the tab was closed since)
            self.setup, self.found = SyncSetup.from_dict(run.found.setup.to_dict()), run.found
            self.idle.hide()
            self.page.show()
            self.sides.set_found(None)
            self._follow(run)
            self._look_at_places()
            return
        self.sides.set_found(None)
        self._update()
        problem = problem_with(folders)
        self.show_idle(problem or "Compare the folders to see what differs. Nothing is changed by that.")
        self._look_at_places()
        if start and not problem:
            self.start()

    def _held(self) -> bool:
        """Do the folders have to stay what they are? (Says so.)"""
        if self._running:
            self.ctx.commands.status("These folders are being synchronised: they can be changed when that is done, or cancelled")
        return self._running

    def set_folder(self, number: int, path: str) -> None:
        if self._held():
            return
        try:
            path = self.ctx.vfs.from_user_input(path)
            path = self.ctx.vfs.resolve(path).normalize(path)
        except OSError as exc:
            self.ctx.commands.status(str(exc), "error")
            return
        if path != self.setup.folders[number]:
            self.set_folders([path if i == number else f for i, f in enumerate(self.setup.folders)])

    def _browse(self, number: int) -> None:
        if self._held():
            return
        here = self.setup.folders[number]
        folder = QFileDialog.getExistingDirectory(self, f"Folder {LETTERS[number]}", here if os.path.isdir(here) else "")
        if folder:
            self.set_folder(number, folder)

    def _add_folder(self) -> None:
        if len(self.setup.folders) < MOST and not self._held():
            self.set_folders(self.setup.folders + [""])
            self._browse(len(self.setup.folders) - 1)

    def _remove_folder(self, number: int) -> None:
        if len(self.setup.folders) > 2 and not self._held():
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
            self.ctx.runner.submit(lambda: place(path), pool="misc", on_error=lambda exc: None, token=self.while_open,
                                   on_done=lambda text: self.sides.set_about(i, text) if self.setup.folders == folders else None)
        for i, path in enumerate(folders):
            look_at(i, path)

    # ==================================================================
    # Comparing
    # ==================================================================
    def start(self) -> None:
        problem = problem_with(self.setup.folders)
        if problem or self._running:
            if problem:
                self.show_idle(problem)
            return
        self._leave_run()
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
        self.sides.locked = False
        self.idle.hide()
        if not any(found.counts[k] for k in compare.CHANGES):
            self.filter.set_current(look.CHANGES)
        self.sides.set_found(found, self.filter.current)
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
        self.sides.locked = False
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

    def _on_setting(self, key: str = "", **_more) -> None:
        if key == "transfers.order":
            self.order.show_order(self.setup.order, self.ctx.settings.get(key))

    def _set_order(self) -> None:
        """(Nothing has to be looked at again for it.)"""
        self.setup.order = self.order.currentData()
        if self.found is not None:
            self.found.setup.order = self.setup.order

    def _set_compare(self) -> None:
        self.ctx.settings.set("sync.compare", self.compare_by.currentData())
        changed = self.setup.compare != self.compare_by.currentData()
        self.setup.compare = self.compare_by.currentData()
        if changed and (self.found is not None or self._scanning):
            self.start()                                     # (the files have to be looked at in another way)

    def _change(self, **how) -> None:
        """Another way to do it: the same files, looked at again in the background."""
        self._leave_run()
        keeps_choices = set(how) == {"rule"}
        for key, value in how.items():
            setattr(self.setup, key, value)
            if self.found is not None:
                setattr(self.found.setup, key, value)
        if self.found is not None:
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
        if self.found is not None:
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
        """What is to happen to the files selected, and the menu every list of files has: for those folder ``i`` has."""
        items = self.sides.selected()
        if item not in items:
            items = [item]
        here, running = [], self.run is not None and self.sides.rows.list is self.run
        for each in items:
            v = each.versions[i]
            path = self.run.now_in(each, i) if running else v.path if v is not None else ""
            if path:
                here.append(file_row(path, each.is_dir, v.size if v is not None else 0))
        self.show_menu(pos, here, lambda menu: self._own_lines(menu, item, items))

    def _own_lines(self, menu, item: Item, items: List[Item]) -> None:
        found = self.found
        able = [each for each in items if self.sides.may_choose(each) or each.is_dir and not self.sides.locked]
        files = [f for each in able for f in (each.walk() if each.is_dir else (each,)) if not f.is_dir and f.kind != compare.SAME]
        if files:
            what = "this file" if len(items) == 1 and not item.is_dir else plural(len(files), "file")
            has = [sum(1 for f in files if f.has(n)) for n in range(found.count)]
            for n, letter in enumerate(LETTERS[:found.count]):
                lacks = len(files) - has[n]
                if has[n]:
                    add(menu, f"Use {letter}'s version of {what} in every folder" + (
                        f" ({lacks:,} of them {'is not' if lacks == 1 else 'are not'} in {letter}: deleted)" if lacks else ""),
                        lambda c=n: self._choose_version(able, c))
            add(menu, f"Leave {what} alone", lambda: self._choose_version(able, LEAVE))
            for n, letter in enumerate(LETTERS[:found.count]):
                if not has[n]:
                    add(menu, f"Delete {what} everywhere: {letter} doesn't have {'it' if len(files) == 1 else 'them'}",
                        lambda c=n: self._choose_version(able, c))
            if any(f.choice is not None for f in files):
                add(menu, "Undo my choice", lambda: self._choose_version(able, None))
            menu.addSeparator()
        if len(items) == 1 and not self.sides.locked and not item.left_out:
            suffix = os.path.splitext(item.name)[1]
            names = [f"{item.name}/" if item.is_dir else item.name] + ([f"*{suffix}"] if suffix and not item.is_dir else [])
            for name in names:
                add(menu, f"Always leave out “{named(menu, name)}”", lambda n=name: self._leave_out_too(n))
            menu.addSeparator()
        add(menu, "Open all folders", lambda: self.sides.open_all(True))
        add(menu, "Close all folders", lambda: self.sides.open_all(False))

    def _open_file(self, path: str) -> None:
        self.ctx.commands.open_file(path)

    def _show(self, show: str) -> None:
        self.filter.set_current(show)
        self.sides.set_show(show)
        self._say_when_empty()

    def _show_of_run(self, show: str) -> None:
        self.run_filter.set_current(show)
        if self.run.ready:
            self.sides.set_show(show)
            self._built = (self.run.done, self.run.failed)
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
            self.synchronise(dialog.work)

    def synchronise(self, work: Optional[Work] = None) -> Transfer:
        """Start what is shown (``work``: as it was looked through)."""
        found, setup = self.found, self.found.setup
        if work is None:
            work = Work(found, OldVersions(self.ctx.vfs, setup.old, setup.old_folder, self.ctx.transfers.copy_to),
                        self.ctx.sync_memories)
        run = Run(work)
        run.transfer = self.ctx.transfers.start_plan("sync", setup.title, setup.folders, run.make, order=setup.order)
        self.ctx.transfer_ui.shown_elsewhere(run.transfer, lambda: run.shown)
        self.ctx.sync_runs.append(run)
        _when_done(self.ctx, run)
        self._follow(run)
        return run.transfer

    # ==================================================================
    # While it runs, and afterwards
    # ==================================================================
    @property
    def _running(self) -> bool:
        return self.run is not None and self.run.going

    def _follow(self, run: Run) -> None:
        """``run`` is what is on show from now on."""
        self.run, run.shown = run, True
        self.header.set_note("")
        self.sides.locked = True
        self._texts_at, self._percent = 0.0, -1
        self.run_filter.set_current(live.EVERYTHING)
        self.run_filter.buttons[live.FAILED].hide()
        self.filters.setCurrentWidget(self.run_filter)
        self.bottom.setCurrentWidget(self.foot)
        self._update()
        self._tick()

    def _leave_run(self) -> None:
        """Back to the comparison, as it is by now. (A sync that still runs goes on by itself.)"""
        run, self.run = self.run, None
        if run is None:
            return
        self._timer.stop()
        run.shown = False
        if run.going:
            self.ctx.commands.status(f"{run.transfer.title} is still being synchronised (see Transfers)")
            self.found = None                                # (it is brought up to date when that has ended)
        self.sides.locked = False
        self.filters.setCurrentWidget(self.filter)
        self.bottom.setCurrentIndex(0)
        self.filter.set_current(look.CHANGES)
        self.sides.set_found(self.found)

    def _on_show(self) -> bool:
        return self.isVisible() and not self.window().isMinimized()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.run is not None:
            self._timer.start(0)

    def _tick(self) -> None:
        """Bring what is on show up to date. The more there is to look at, the longer it waits until the next time."""
        run, began = self.run, time.monotonic()
        if run is None:
            return
        self._say_percent()
        if not self._on_show():
            if run.going:
                self._timer.start(HIDDEN)
            return
        run.look()
        if run.ready:
            self._show_rows(run)
        if began >= self._texts_at or run.over:
            self._texts_at = began + TEXTS
            self._say_how_far(run)
        if run.going or run.lingering:
            self._timer.start(max(TICK, int((time.monotonic() - began) * 1000 * WAIT)))

    def _show_rows(self, run: Run) -> None:
        gone, show = run.has_gone(), self.run_filter.current
        if self.sides.rows.list is not run:                  # (it is laid out now. Until then the comparison is on show)
            for key, label in live.SHOW:
                reserve(self.run_filter.buttons[key], f"{label} {run.count:,}")
            self.sides.set_run(run, show)
        elif show == live.TO_GO and gone or show == live.DONE and run.done != self._built[0] or \
                show == live.FAILED and run.failed != self._built[1]:
            self.sides.refresh()
        else:
            self.sides.follow(run)
            return
        self._built = (run.done, run.failed)
        self.sides.follow(run)
        self._say_when_empty()

    def _say_how_far(self, run: Run) -> None:
        for (key, label), count in zip(live.SHOW, (run.count, run.to_go, run.done, run.failed)):
            self.run_filter.set_label(key, f"{label} {count:,}" if run.ready else label)
        if run.failed and self.run_filter.buttons[live.FAILED].isHidden():
            self.run_filter.buttons[live.FAILED].show()      # (the last one: nothing moves for it)
        self.header.set_subtitle(run.summary())
        self.foot.show_run(run, self._next_step(run) if run.over else None)

    def _say_percent(self) -> None:
        done = self.progress
        percent = -1 if done is None else int(done * 100)
        if percent != self._percent:
            self._percent = percent
            self.panel.refresh_tab_label(self)
            self.panel.tab_bar.update()

    def _transfer(self, event: str, transfer: Transfer) -> None:
        run = self.run
        if run is None or event != "finished" or transfer is not run.transfer:
            return
        run.over = True                                      # (the comparison is up to date now as well: work.py)
        run.look()
        self.compared_at = time.time()
        self._update()
        self._tick()
        self._look_at_places()
        if self.found.memory.trouble:
            self.ctx.commands.status(self.found.memory.trouble, "error")

    def _next_step(self, run: Run) -> Optional[Step]:
        """What one would do now that it has ended."""
        if run.transfer.message == STALE:
            return None
        if any(run.found.totals):
            if run.transfer.state == CANCELLED:
                return Step("Continue…", "What wasn't done yet: look at it once more, and go on", self._go_on)
            return Step("Try again…", "What wasn't done: look at it once more, and try again", self._go_on)
        left = run.found.counts[DECIDE]
        if left:
            return Step(f"{left:,} to decide", "Show the files that changed in more than one of the folders", self._to_decide)
        record = self._record(run)
        if record is None or not record.pending():
            return None
        return Step("Undo…", "Put everything back as it was before", self._undo)

    def _go_on(self) -> None:
        self._leave_run()
        self._update()
        self.review()

    def _to_decide(self) -> None:
        self._leave_run()
        self._update()
        self._show(DECIDE)

    def _record(self, run: Run):
        """What History has of it."""
        return next((r for r in self.ctx.history.records() if r.about.get("transfer") == run.transfer.id), None)

    def _undo(self) -> None:
        from ..utility.history_tab import ask_before_undoing
        record = self._record(self.run)
        if record is not None and ask_before_undoing(self, [record], len(record.pending())):
            self.ctx.commands.undo_history([record.id])

    def changed_in(self, folders) -> None:
        """Somebody was at the files since they were compared. (The sync itself doesn't count: what it did is known.)"""
        found = self.found
        folders = [f for f in folders if any(is_inside(f, root) for root in self.setup.folders if root)]
        if found is not None and folders and not self._running and not self.header.note:
            self.ctx.runner.submit(lambda: all(map(found.still_so, folders)), pool="misc", token=self.while_open,
                                   on_done=lambda same: None if same or found is not self.found or self._running else self.say_changed(),
                                   on_error=lambda exc: None)

    def _history_changed(self) -> None:
        """Was this sync undone, or one that has to do with these folders? Then they aren't as they were compared."""
        found = self.found
        if found is None or self._running or self._scanning or self.ctx.sync_memories.still(found.memory):
            return
        self._leave_run()
        self.found = None
        self.sides.set_found(None)
        self._update()
        self.show_idle("A sync of these folders was undone, or they were synchronised. Compare them again to see what differs now.")

    def shutdown(self) -> None:
        self._timer.stop()
        run, self.run = self.run, None
        if run is not None:
            run.shown = False
            if run.going:
                self.ctx.commands.status(f"{run.transfer.title} is still being synchronised: open Sync again to see it")
        super().shutdown()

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
        self.stack.setCurrentIndex(0)
        self.set_folders(setup.folders)
        if not self._running:
            self.setup = SyncSetup.from_dict(setup.to_dict())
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
        self.order.show_order(setup.order, self.ctx.settings.get("transfers.order"))
        self.explain.setText(look.what_it_does(setup))
        self.leaves_out.setText("Leaves out: " + (", ".join(setup.leave_out) or "nothing"))
        for key, label in look.SHOW:
            count = "" if found is None else sum(found.counts.values()) if key == look.ALL else \
                sum(found.counts[k] for k in compare.CHANGES) if key == look.CHANGES else found.counts[key]
            self.filter.set_label(key, f"{label} {count:,}" if found is not None else label)
        busy = self._running
        for w in (self.modes, self.sources, self.rule, self.compare_by, self.leave_out_btn, self.rescan_btn):
            w.setEnabled(not busy and not (w is self.rescan_btn and self._scanning))
        self.figures.setText("" if found is None else "      ".join(
            f"{LETTERS[i]}: {look.total_text(total)}" for i, total in enumerate(found.totals)))
        left = found.counts[DECIDE] if found is not None else 0
        self.decide_btn.setVisible(left > 0)
        self.decide_btn.setText(f"{plural(left, 'file')} to decide")
        work = found is not None and any(t for t in found.totals)
        self.go_btn.setEnabled(found is not None and not self._scanning and (work or not found.memory.when))
        self.header.title_label.setText(self.name)
        if found is None:
            self.header.set_note("")
        self.header.set_subtitle(self._subtitle() if self.run is None else self.run.summary())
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
        if self.sides.rows.items or self.run is not None and not self.run.ready:
            self.idle.hide()
            return
        show = self.sides.rows.show
        self.start_btn.hide()
        if self.run is not None:
            text = self.run.why_empty(show)
        elif show == look.CHANGES:
            text = "Nothing to do" if self.found.counts[compare.SKIP] else "The folders are the same"
        else:
            text = "Nothing of this kind"
        self.idle_label.setText(text)
        self.idle.show()
        self._place_idle()

    def summary(self) -> str:
        if self.run is not None:
            return self.run.figures()
        return "" if self.found is None else look.counts_text(self.found)

    def _colour_failed(self) -> None:
        self.run_filter.buttons[live.FAILED].setStyleSheet(f"color: {look.colours(self.ctx.theme.palette)['bad_line']};")

    def _on_theme(self) -> None:
        super()._on_theme()
        self.sides.restyle()
        self.foot.restyle()
        self._colour_failed()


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


def _when_done(ctx, run: Run) -> None:
    """Whatever becomes of the tab that started it: how a saved sync went is kept with it, and what has ended isn't
    among those that run."""
    def heard(event: str, transfer: Transfer) -> None:
        if event == "finished" and transfer is run.transfer:
            unsubscribe()
            ctx.sync_runs.remove(run)
            sync_id = run.found.setup.id
            if sync_id:
                ctx.syncs.note(sync_id, {"when": time.time(), "text": how_it_went(transfer), "ok": transfer.ok})
    unsubscribe = ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, heard)
