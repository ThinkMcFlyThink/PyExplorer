"""
RenameTab - the bulk Rename utility (Ctrl+F2), in the spirit of Bulk Rename Utility.

    ┌ Rename ───────────────────────── in Downloads · 34 items             [Undo last rename] ┐
    │ Show [Files and folders ▾]  Only [*.jpg     ]  [ ] Include subfolders   Tick: all none ⇄ │
    │ [All 34] [✎ Rename 2] [↷ Skip 1]                                                         │
    │ Name                      │ New name                  │ What happens                    │
    │ ✓ IMG_0042.JPG            │ Rome 0042 001.jpg         │ ✎ Rename                        │
    │ ✓ IMG_0043.JPG            │ Rome 0043 002.jpg         │ ✎ Rename                        │
    ├──────────────────────────────────────────────────────────────────────────────────────────┤
    │ [Replace] [Remove] [Add] [Move/Copy] [Case & Name] [Numbering] [Extension]   (cards)      │
    ├──────────────────────────────────────────────────────────────────────────────────────────┤
    │ 2 rename, 1 skip                                         [Reset rules]  [Run 2 changes]  │

Two ways in:
  * a FOLDER: everything in it (optionally its sub-folders too), filtered by
    type and a name pattern - opened with Ctrl+F2 in a folder tab;
  * a LIST of files: exactly the items selected when you pressed Ctrl+F2 / F2
    (also search results from many folders).

The rules and the checks are core/rename_rules.py (pure, tested); the safe
renaming (swaps, chains) is services/bulk_rename.py; the list and the Run
button are those of every tool that shows a plan first (ui/plan/). This file
is only the widgets.
"""
from __future__ import annotations

import re
from fnmatch import translate
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QToolButton, QVBoxLayout, QWidget)

from ...core.changes import RENAME, SKIP
from ...core.events import Topics
from ...core.formatting import plural
from ...core.paths import folder_of, name_of
from ...core.platform_info import home
from ...core.rename_rules import PlanRow, RenameItem, RenameRules, plan
from ...core.sorting import natural_key
from ...core.tasks import CancelToken
from ...core.transfer_model import MOVED
from ...services.bulk_rename import rename_plan
from ..file_rows import file_row
from ..menus import add
from ..plan.view import SIZE, WHERE, Folder, Line, PlanView, RunBar
from .base import UtilityTab

PREVIEW_DELAY_MS = 60
AT_ONCE = 1000                                      # so many new names the window's thread works out itself: 5 ms


def line_of(row: PlanRow) -> Line:
    """What a row of the rules says (ui/plan/view.py)."""
    item, bad = row.item, row.status == "error"
    kind, why = {"rename": (RENAME, ""), "error": (SKIP, row.message), "skip": (SKIP, "Not ticked"),
                 "same": ("", "Stays the same")}[row.status]
    return Line(kind, item.name, item.parent, "" if row.status in ("same", "skip") else row.new, None, item.is_dir, why, bad, item.path)


class CardGrid(QWidget):
    """The rule cards, in as many columns as fit the scroll area around them
    (re-flowed whenever its width changes). ``on_reflow`` is called after a
    re-flow, when the height the cards need may have changed."""
    CARD_WIDTH = 270

    def __init__(self, scroll: QScrollArea, on_reflow=lambda: None) -> None:
        super().__init__(scroll.viewport())
        self.scroll = scroll
        self.on_reflow = on_reflow
        self.cards: List[QWidget] = []
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(10, 8, 10, 8)
        self.grid.setSpacing(8)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._columns = 0

    def show_cards(self, cards: List[QWidget]) -> None:
        self.cards = cards
        for card in cards:     # never squash a card (scroll instead); grow to the row's tallest card
            card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self._place(1)
        self.scroll.viewport().installEventFilter(self)

    def _place(self, columns: int) -> None:
        if columns == self._columns:
            return
        self._columns = columns
        for card in self.cards:
            self.grid.removeWidget(card)
        for c in range(8):
            self.grid.setColumnStretch(c, 0)
        for k, card in enumerate(self.cards):         # (no alignment: cards in a row share one height)
            self.grid.addWidget(card, k // columns, k % columns)
        for c in range(columns):
            self.grid.setColumnStretch(c, 1)

    def needed_height(self) -> int:
        """Height that shows every card without a scroll bar."""
        self.grid.activate()
        return self.grid.minimumSize().height()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            # The scroll AREA's width (not the viewport's) decides, so a scroll bar
            # coming or going can't flip the number of columns back and forth.
            before = self._columns
            self._place(max(1, min(4, (self.scroll.width() - 32) // self.CARD_WIDTH)))
            if self._columns != before:
                QTimer.singleShot(0, self.on_reflow)
        return False


# ---------------------------------------------------------------------------
# The tab
# ---------------------------------------------------------------------------
class RenameTab(UtilityTab):
    KIND = "rename"
    TITLE = "Rename"
    SHAPE = "rename"

    def __init__(self, panel, ctx, state: Optional[dict] = None) -> None:
        self.folder: Optional[str] = None
        self.files: List[str] = []
        self.items: List[RenameItem] = []
        self.rows: List[PlanRow] = []
        self.rule_widgets: Dict[str, QWidget] = {}
        self._taken: Dict[str, Set[str]] = {}       # parent folder -> names in it (for "already exists")
        self._initial: Optional[Set[str]] = None    # opened with a selection: tick only these (once)
        self._unticked: Set[str] = set()            # what the user unticked (kept across reloads)
        self._running = ""                         # the transfer that is renaming
        self._last = ""                            # the last one that has (History can undo it...)
        self._undone: Set[int] = set()             # (...and what of it was)
        self._loading = False
        self._visible: List[RenameItem] = []        # those the "Only" box lets through
        self._planning: Optional[CancelToken] = None    # a thread is working out the new names
        self._turn = 0
        self._rule_error = ""
        self._restoring = True
        super().__init__(panel, ctx, state)
        self._timer = QTimer(self, singleShot=True, interval=PREVIEW_DELAY_MS, timeout=lambda: self._preview())
        self._restoring = False
        self.reload()

    # ==================================================================
    # Widgets
    # ==================================================================
    def build(self, body: QVBoxLayout) -> None:
        self.undo_btn = QPushButton("Undo last rename", self)
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self.undo)
        self.header.buttons.addWidget(self.undo_btn)
        self._unsubs.append(self.ctx.bus.subscribe(Topics.HISTORY_CHANGED, lambda **_: self._history_changed()))
        self._unsubs.append(self.ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, self._transfers_changed))

        # -- which items ------------------------------------------------------
        bar = QFrame(self, objectName="UtilityPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(6)
        self.show_label = QLabel("Show", self, objectName="UtilitySection")
        self.show_combo = QComboBox(self)
        for value, label in (("all", "Files and folders"), ("files", "Files only"), ("folders", "Folders only")):
            self.show_combo.addItem(label, value)
        self.show_combo.currentIndexChanged.connect(lambda _: self.reload())
        self.mask_label = QLabel("Only", self, objectName="UtilitySection")
        self.mask_edit = QLineEdit(self, placeholderText="e.g. *.jpg;*.png", clearButtonEnabled=True)
        self.mask_edit.setMaximumWidth(220)
        self.mask_edit.textChanged.connect(lambda _: self._apply_mask())
        self.sub_cb = QCheckBox("Include subfolders", self)
        self.sub_cb.toggled.connect(lambda _: self.reload())
        for w in (self.show_label, self.show_combo, self.mask_label, self.mask_edit, self.sub_cb):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(QLabel("Tick", self, objectName="UtilitySection"))
        for text, tip, fn in (("All", "Tick every item", lambda: self.tick("all")),
                              ("None", "Untick every item", lambda: self.tick("none")),
                              ("Invert", "Swap ticked and unticked", lambda: self.tick("invert")),
                              ("Selected", "Tick only the rows selected in the list", lambda: self.tick("selected"))):
            b = QToolButton(self, text=text, toolTip=tip, autoRaise=True)
            b.clicked.connect(fn)
            row.addWidget(b)
        body.addWidget(bar)

        # -- before / after table + rules, one above the other ---------------------------
        split = QSplitter(Qt.Orientation.Vertical, self)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(1)                      # a 1px line like everywhere else (Qt keeps a 5px grab area)
        self.preview = PlanView(self.ctx, "rename", (RENAME, SKIP), line_of, ticks=(self._is_ticked, self._set_ticked), renames=True,
                              parent=split)
        self.preview.layout().setContentsMargins(12, 8, 12, 0)
        self.preview.show_column(SIZE, False)
        self.preview.ticked.connect(self._preview)
        self.preview.menu_wanted.connect(self._menu)
        self.table = self.preview.list
        split.addWidget(self.preview)

        scroll = QScrollArea(split)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        # Compact cards, Bulk Rename Utility style, in the order the rules apply.
        self.cards = CardGrid(scroll, on_reflow=self._fit_rules)
        self.cards.show_cards([self._card_case(), self._card_replace(), self._card_remove(), self._card_move(),
                               self._card_add(), self._card_numbering(), self._card_extension(), self._card_order()])
        scroll.setWidget(self.cards)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumHeight(120)
        self.rules_scroll = scroll
        split.addWidget(scroll)
        split.setStretchFactor(0, 1)                 # the list takes whatever the rules don't need
        split.setStretchFactor(1, 0)
        split.setCollapsible(0, False)
        split.splitterMoved.connect(self._user_moved_split)
        self.split = split
        self._user_split = False
        body.addWidget(split, 1)

        # -- what it comes to ---------------------------------------------------------------------------
        self.bar = RunBar(self, (RENAME,))
        reset = QPushButton("Reset rules", self.bar)
        reset.clicked.connect(self.reset_rules)
        self.bar.add(reset)
        self.bar.run.connect(self.apply)
        body.addWidget(self.bar)

    def _fit_rules(self) -> None:
        """The rules panel: exactly as tall as its cards (no scroll bar, no empty
        space) - unless the window is too short, then the list keeps ~5 rows and
        the rules scroll. Re-done when the cards re-flow into more/fewer columns."""
        need = self.cards.needed_height()
        self.rules_scroll.setMaximumHeight(need)
        total = self.split.height()
        if total <= 0:
            return
        min_list = 6 * (self.table.fontMetrics().height() + 8) + self.preview.height() - self.table.viewport().height()
        rules = max(self.rules_scroll.minimumHeight(), min(need, total - min_list - self.split.handleWidth()))
        if self.split.sizes()[1] == rules:
            return
        self.split.setSizes([total - rules - self.split.handleWidth(), rules])

    def _user_moved_split(self, *_) -> None:
        self._user_split = True                     # from now on the user's position stays

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._user_split:
            QTimer.singleShot(0, self._fit_rules)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._user_split:                     # a taller window: show more of the rules, up to all of them
            QTimer.singleShot(0, self._fit_rules)

    # -- rule cards ----------------------------------------------------------------------------------
    def _card(self, title: str):
        box = self._box = QGroupBox(title, self.cards)      # (the theme puts the title inside the card's frame)
        form = QGridLayout(box)
        form.setContentsMargins(10, 2, 10, 10)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)
        form.setRowStretch(20, 1)                  # keep the rows together at the top
        return box, form

    def _text(self, attr: str, placeholder: str = "") -> QLineEdit:
        w = QLineEdit(self._box, placeholderText=placeholder)
        w.setMinimumWidth(40)
        w.textChanged.connect(self.schedule_preview)
        self.rule_widgets[attr] = w
        return w

    def _check(self, attr: str, text: str) -> QCheckBox:
        w = QCheckBox(text, self._box)
        w.toggled.connect(self.schedule_preview)
        self.rule_widgets[attr] = w
        return w

    def _number(self, attr: str, lo: int, hi: int, value: int = 0, special: str = "") -> QSpinBox:
        w = QSpinBox(self._box, minimum=lo, maximum=hi, value=value)
        w.setMaximumWidth(72)
        if special:
            w.setSpecialValueText(special)                 # shown at the minimum, e.g. "off"
        w.valueChanged.connect(self.schedule_preview)
        self.rule_widgets[attr] = w
        return w

    def _choice(self, attr: str, choices) -> QComboBox:
        w = QComboBox(self._box)
        for value, label in choices:
            w.addItem(label, value)
        w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        w.setMinimumContentsLength(5)
        w.currentIndexChanged.connect(self.schedule_preview)
        self.rule_widgets[attr] = w
        return w

    def _card_replace(self) -> QGroupBox:
        box, f = self._card("Replace")
        f.addWidget(QLabel("Find", box), 0, 0)
        f.addWidget(self._text("replace_find", "text to find"), 0, 1)
        f.addWidget(QLabel("With", box), 1, 0)
        f.addWidget(self._text("replace_with", "replacement (may be empty)"), 1, 1)
        f.addWidget(self._check("replace_case", "Match case"), 2, 1)
        regex = self._check("replace_regex", "Regular expression")
        regex.setToolTip("Python regular expression; use \\1, \\2 in With for the groups")
        f.addWidget(regex, 3, 1)
        return box

    def _card_remove(self) -> QGroupBox:
        box, f = self._card("Remove")
        f.addWidget(QLabel("First", box), 0, 0)
        f.addWidget(self._number("remove_first", 0, 999, 0, "–"), 0, 1)
        f.addWidget(QLabel("Last", box), 0, 2)
        f.addWidget(self._number("remove_last", 0, 999, 0, "–"), 0, 3)
        f.addWidget(QLabel("From", box), 1, 0)
        f.addWidget(self._number("remove_from", 0, 999, 0, "–"), 1, 1)
        f.addWidget(QLabel("To", box), 1, 2)
        f.addWidget(self._number("remove_to", 0, 999, 0, "–"), 1, 3)
        f.addWidget(QLabel("Crop", box), 2, 0)
        f.addWidget(self._choice("crop_mode", [("none", "—"), ("before", "Before"), ("after", "After")]), 2, 1)
        f.addWidget(self._text("crop_text", "text"), 2, 2, 1, 2)
        f.addWidget(QLabel("Chars", box), 3, 0)
        f.addWidget(self._text("remove_chars", "e.g. _-()"), 3, 1, 1, 3)
        f.addWidget(self._check("remove_digits", "Digits"), 4, 0, 1, 2)
        f.addWidget(self._check("remove_trim", "Trim ends"), 4, 2, 1, 2)
        f.addWidget(self._check("remove_double_spaces", "Double spaces"), 5, 0, 1, 2)
        return box

    def _card_add(self) -> QGroupBox:
        box, f = self._card("Add")
        f.addWidget(QLabel("Prefix", box), 0, 0)
        f.addWidget(self._text("add_prefix", "at the start"), 0, 1, 1, 3)
        f.addWidget(QLabel("Insert", box), 1, 0)
        f.addWidget(self._text("add_insert", "text"), 1, 1)
        f.addWidget(QLabel("at", box), 1, 2)
        f.addWidget(self._number("add_insert_pos", -99, 999, 1), 1, 3)
        f.addWidget(QLabel("Suffix", box), 2, 0)
        f.addWidget(self._text("add_suffix", "before the extension"), 2, 1, 1, 3)
        words = self._check("add_word_space", "Space between words")
        words.setToolTip("HolidayPhotoRome → Holiday Photo Rome")
        f.addWidget(words, 3, 0, 1, 4)
        return box

    def _card_move(self) -> QGroupBox:
        box, f = self._card("Move / Copy")
        f.addWidget(self._choice("move_mode", [("none", "—"), ("move", "Move"), ("copy", "Copy")]), 0, 0)
        f.addWidget(self._choice("move_what", [("first", "first"), ("last", "last")]), 0, 1)
        f.addWidget(self._number("move_count", 0, 999, 0, "N"), 0, 2)
        f.addWidget(QLabel("chars to", box), 1, 0)
        f.addWidget(self._choice("move_to", [("end", "the end"), ("start", "the start"), ("position", "pos.")]), 1, 1)
        f.addWidget(self._number("move_pos", -99, 999, 1), 1, 2)
        f.addWidget(QLabel("Separator", box), 2, 0)
        f.addWidget(self._text("move_sep", "e.g.  - "), 2, 1, 1, 2)
        return box

    def _card_case(self) -> QGroupBox:
        box, f = self._card("Case && Name")
        f.addWidget(QLabel("Case", box), 0, 0)
        f.addWidget(self._choice("case_mode", [("same", "Same"), ("lower", "lower case"), ("upper", "UPPER CASE"),
                                               ("title", "Title Case"), ("sentence", "Sentence case"),
                                               ("invert", "iNVERT cASE")]), 0, 1, 1, 2)
        f.addWidget(QLabel("Name", box), 1, 0)
        f.addWidget(self._choice("name_mode", [("keep", "Keep"), ("remove", "Remove"), ("fixed", "Replace with"),
                                               ("reverse", "Reverse")]), 1, 1)
        f.addWidget(self._text("name_text", "new name"), 1, 2)
        return box

    def _card_numbering(self) -> QGroupBox:
        box, f = self._card("Numbering")
        f.addWidget(QLabel("Mode", box), 0, 0)
        f.addWidget(self._choice("num_mode", [("none", "—"), ("prefix", "Prefix"), ("suffix", "Suffix"),
                                              ("insert", "Insert at")]), 0, 1)
        f.addWidget(self._number("num_pos", -99, 999, 1), 0, 2)
        f.addWidget(QLabel("Start", box), 1, 0)
        f.addWidget(self._number("num_start", -99999, 999999, 1), 1, 1)
        f.addWidget(QLabel("Step", box), 1, 2)
        f.addWidget(self._number("num_step", -999, 999, 1), 1, 3)
        f.addWidget(QLabel("Digits", box), 2, 0)
        f.addWidget(self._number("num_pad", 1, 10, 1), 2, 1)
        f.addWidget(QLabel("Sep.", box), 2, 2)
        sep = self._text("num_sep", "")
        sep.setText(" ")
        f.addWidget(sep, 2, 3)
        return box

    def _card_extension(self) -> QGroupBox:
        box, f = self._card("Extension")
        f.addWidget(self._choice("ext_mode", [("same", "Same"), ("lower", "lower case"), ("upper", "UPPER CASE"),
                                              ("title", "Title"), ("remove", "Remove"), ("fixed", "New:"),
                                              ("extra", "Add extra:")]), 0, 0)
        f.addWidget(self._text("ext_text", "e.g. jpg"), 1, 0)
        f.setRowStretch(2, 1)
        return box

    def _card_order(self) -> QGroupBox:
        box, f = self._card("How it works")
        # (No word wrap: a label whose height depends on its width upsets the card grid's layout.)
        hint = QLabel("Rules change the name without its extension,\n"
                      "in this order: Name → Replace → Case →\n"
                      "Remove → Move → Add → Numbering → Extension.\n"
                      "Positions count from 1, negative from the end.\n"
                      "Space ticks / unticks the selected rows.", box, objectName="Dim")
        f.addWidget(hint, 0, 0)
        f.setRowStretch(1, 1)
        return box

    # ==================================================================
    # Rules <-> widgets
    # ==================================================================
    def read_rules(self) -> RenameRules:
        values = {}
        for attr, w in self.rule_widgets.items():
            if isinstance(w, QLineEdit):
                values[attr] = w.text()
            elif isinstance(w, QCheckBox):
                values[attr] = w.isChecked()
            elif isinstance(w, QSpinBox):
                values[attr] = w.value()
            elif isinstance(w, QComboBox):
                values[attr] = w.currentData()
        return RenameRules.from_dict(values)

    def write_rules(self, rules: RenameRules) -> None:
        data = rules.to_dict()
        for attr, w in self.rule_widgets.items():
            w.blockSignals(True)
            value = data.get(attr)
            if isinstance(w, QLineEdit):
                w.setText(str(value or ""))
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(value))
            elif isinstance(w, QSpinBox):
                w.setValue(int(value or 0))
            elif isinstance(w, QComboBox):
                w.setCurrentIndex(max(0, w.findData(value)))
            w.blockSignals(False)
        self.schedule_preview()

    def reset_rules(self) -> None:
        self.write_rules(RenameRules())

    # ==================================================================
    # Session
    # ==================================================================
    def get_state(self) -> dict:
        return {"utility": self.KIND, "folder": self.folder, "files": self.files,
                "rules": self.read_rules().to_dict(), "show": self.show_combo.currentData(),
                "mask": self.mask_edit.text(), "recursive": self.sub_cb.isChecked(),
                "checked": [i.path for i in self.items if i.checked][:5000] if self._unticked else []}

    def restore(self, state: dict) -> None:
        self.files = list(state.get("files") or [])
        self.folder = None if self.files else (state.get("folder") or home())
        self._initial = set(state.get("checked") or [])
        for w in (self.show_combo, self.mask_edit, self.sub_cb):
            w.blockSignals(True)
        self.show_combo.setCurrentIndex(max(0, self.show_combo.findData(state.get("show", "all"))))
        self.mask_edit.setText(state.get("mask", ""))
        self.sub_cb.setChecked(bool(state.get("recursive")))
        for w in (self.show_combo, self.mask_edit, self.sub_cb):
            w.blockSignals(False)
        folder_mode = self.folder is not None
        for w in (self.show_label, self.show_combo, self.mask_label, self.mask_edit, self.sub_cb):
            w.setVisible(folder_mode)
        self.write_rules(RenameRules.from_dict(state.get("rules")))

    # ==================================================================
    # Loading the items (worker thread)
    # ==================================================================
    def reload(self) -> None:
        """Read the folder (or the given files) again, keeping the ticks."""
        if self._restoring or self._running:
            return
        if self.items:
            self._unticked = {i.path for i in self.items if not i.checked}
        self._loading = True
        self._turn += 1
        turn = self._turn                          # (it may be read again before the answer is there: the last one counts)
        self.bar.say("Reading…")
        folder, files = self.folder, list(self.files)
        show = self.show_combo.currentData()
        recursive = self.sub_cb.isChecked()
        vfs = self.ctx.vfs

        def work():
            items: List[RenameItem] = []
            taken: Dict[str, Set[str]] = {}
            if folder is not None:
                fs = vfs.resolve(folder)
                todo = [folder]
                while todo:
                    current = todo.pop(0)
                    try:
                        entries = list(fs.list_dir(current))
                    except OSError:
                        continue
                    taken[current] = {e.name for e in entries}
                    entries.sort(key=lambda e: (not e.is_dir, natural_key(e.name)))
                    for e in entries:
                        if (show == "files" and e.is_dir) or (show == "folders" and not e.is_dir):
                            pass
                        else:
                            items.append(RenameItem(e.path, e.name, current, e.is_dir))
                        if recursive and e.is_dir and not e.is_link:
                            todo.append(e.path)
            else:
                for path in files:
                    fs = vfs.resolve(path)
                    parent = fs.parent(path) or ""
                    if parent not in taken:
                        try:
                            taken[parent] = {e.name for e in fs.list_dir(parent)}
                        except OSError:
                            taken[parent] = set()
                    name = fs.basename(path)
                    if name in taken[parent]:
                        try:
                            is_dir = fs.stat(path).is_dir
                        except OSError:
                            is_dir = False
                        items.append(RenameItem(path, name, parent, is_dir))
            return items, taken

        self.ctx.runner.submit(work, pool="io", token=self.while_open, on_done=lambda result: self._loaded(turn, result),
                               on_error=lambda exc: self.bar.say(f"Could not read: {exc}"))

    def _loaded(self, turn: int, result) -> None:
        if turn != self._turn:
            return
        items, taken = result
        self._loading = False
        if self._initial:                            # opened with a selection: only those are ticked
            for item in items:
                item.checked = item.path in self._initial
            self._initial = None
        else:
            for item in items:
                item.checked = item.path not in self._unticked
        self.items = items
        self._taken = taken
        self._apply_mask(preview=False)
        self.preview.show_column(WHERE, self.folder is None or self.sub_cb.isChecked())
        self._preview()

    def _apply_mask(self, preview: bool = True) -> None:
        """"Only" box: untick (and hide) items whose names don't match the patterns."""
        patterns = [translate(p.strip().lower()) for p in self.mask_edit.text().replace(",", ";").split(";") if p.strip()]
        fits = re.compile("|".join(patterns)).match
        self._visible = [i for i in self.items if fits(i.name.lower())] if patterns else self.items
        if preview:
            self._preview()

    # ==================================================================
    # Preview
    # ==================================================================
    def schedule_preview(self, *_) -> None:
        if not self._restoring:
            self._timer.start()

    def _preview(self, at_once: bool = False) -> None:
        """Work out the new names and show them: for a long list in a worker thread, unless they are needed ``at_once``."""
        self._timer.stop()
        if self._planning is not None:
            self._planning.cancel()
            self._planning = None
        rules, items, taken, arranged = self.read_rules(), self._visible, self._taken, self.preview.arranged

        def work() -> Tuple[List[PlanRow], Folder, str]:
            wrong = ""
            try:
                rows = plan(items, rules, exists=lambda parent, name: name in taken.get(parent, ()))
            except Exception as exc:             # noqa: BLE001 - a half-typed regex
                wrong = f"Replace: not a valid regular expression ({exc})"
                rows = [PlanRow(i, i.name, "same") for i in items]
            return rows, arranged([("", rows)]), wrong

        if at_once or len(items) <= AT_ONCE:
            self._show(work())
        else:
            self._planning = CancelToken()
            self.ctx.runner.submit(work, pool="misc", token=self._planning, on_done=self._show)

    def _show(self, planned: Tuple[List[PlanRow], Folder, str]) -> None:
        self._planning = None
        self.rows, top, self._rule_error = planned
        self.preview.show_plan(top)
        self._update_summary()
        self.updated()

    def _update_summary(self) -> None:
        total = len(self.rows)
        errors = sum(1 for r in self.rows if r.status == "error")
        if self._running:
            self.bar.say("Renaming…")
        elif self._rule_error or not total:
            self.bar.say(self._rule_error or ("Reading…" if self._loading else "Nothing to rename here"))
        else:
            self.bar.show_counts(self.preview.counts, more="those in red can't be renamed, and say why" if errors else "")
        where = self.folder if self.folder else f"{len(self.files):,} chosen items"
        self.header.set_subtitle(f"in {where}  ·  {total:,} items" if self.folder else where)

    # ==================================================================
    # Ticking
    # ==================================================================
    @staticmethod
    def _is_ticked(row: PlanRow) -> bool:
        return row.item.checked

    @staticmethod
    def _set_ticked(row: PlanRow, on: bool) -> None:
        row.item.checked = on

    def tick(self, how: str) -> None:
        selected = {id(row) for row in self.preview.selected()} if how == "selected" else ()
        for row in self.rows:
            row.item.checked = {"all": True, "none": False, "invert": not row.item.checked}.get(how, id(row) in selected)
        self._preview()

    def _menu(self, rows: List[PlanRow], pos) -> None:
        def tick(on: bool) -> None:
            for row in rows:
                row.item.checked = on
            self._preview()

        def own(menu) -> None:
            add(menu, "Tick", lambda: tick(True), enabled=not all(row.item.checked for row in rows))
            add(menu, "Untick", lambda: tick(False), enabled=any(row.item.checked for row in rows))
            if self.folder is None:
                add(menu, "Take off the list", lambda: self.take_off({row.item.path for row in rows}))
        self.show_menu(pos, [file_row(row.item.path, row.item.is_dir) for row in rows], own)

    def take_off(self, paths: Set[str]) -> None:
        """Of a list of files: these aren't in it any more. Nothing happens to them."""
        self.files = [path for path in self.files if path not in paths]
        self.items = [item for item in self.items if item.path not in paths]
        self._apply_mask()

    # ==================================================================
    # Renaming: by the copy engine, like everything that changes files. It is in Transfers while it runs (which
    # opens if that takes a while, or something fails), and History can undo it - so can the button here.
    # ==================================================================
    def apply(self) -> None:
        if self._timer.isActive() or self._planning is not None:
            self._preview(at_once=True)            # (a letter was typed a moment ago: what is in the rules now counts)
        rows = [row for row in self.rows if row.status == "rename"]
        if not rows or self._running:
            return
        vfs, engine = self.ctx.vfs, self.ctx.transfers
        pairs = [(row.item.path, vfs.resolve(row.item.path).join(row.item.parent, row.new)) for row in rows]
        folders = {row.item.path for row in rows if row.item.is_dir}
        places = sorted({row.item.parent for row in rows})
        t = engine.start_plan("rename", f"in {name_of(places[0]) or places[0]}" if len(places) == 1 else f"in {len(places)} folders",
                              places, lambda _t: rename_plan(engine, vfs, pairs, folders), verify=False)
        self._running = t.id
        self._show_undo()
        self._update_summary()

    def _transfers_changed(self, event: str, transfer) -> None:
        if event != "finished" or transfer.id != self._running:
            return
        self._running = ""
        done = {f.src: f.dst for f in transfer.files if f.state == MOVED}
        if done:
            self._last, self._undone = transfer.id, set()
        self._show_undo()
        self._follow(done)

    def renamed(self, old: str, new: str) -> None:
        self._follow({old: new})

    def _follow(self, moved: Dict[str, str]) -> None:
        """These have other names now: they stay in the list (when it is a list of files), ticked or not."""
        self.files = [moved.get(p, p) for p in self.files]
        self._unticked = {moved.get(i.path, i.path) for i in self.items if not i.checked}
        self.items = []                                        # (so reload() keeps the ticks mapped above)
        self.reload()

    def _record(self):
        """What History has of the last rename, if anything of it can still be undone."""
        return next((r for r in self.ctx.history.records() if r.about.get("transfer") == self._last), None) if self._last else None

    def _show_undo(self) -> None:
        record = self._record()
        pending = len(record.pending()) if record is not None and not self._running else 0
        self.undo_btn.setEnabled(pending > 0)
        self.undo_btn.setToolTip(f"Rename the {plural(pending, 'item')} back" if pending else "")

    def undo(self) -> None:
        record = self._record()
        if record is not None:
            self.ctx.commands.undo_history([record.id])

    def _history_changed(self) -> None:
        """Undone - here or in the History tab: the names are the old ones again."""
        record = self._record()
        if record is not None:
            back = {n for n, it in enumerate(record.items) if it.get("undone")} - self._undone
            if back:
                self._undone |= back
                self._follow({record.items[n]["dst"]: record.items[n]["src"] for n in back})
        self._show_undo()

    # ==================================================================
    # Tab protocol
    # ==================================================================
    @property
    def title(self) -> str:
        if self.folder:
            name = name_of(self.folder)
            return f"Rename: {name}"
        return f"Rename: {len(self.files)} items"

    @property
    def path(self) -> str:
        return self.folder or (folder_of(self.files[0]) if self.files else home())

    def watched_folders(self) -> List[str]:
        return [self.folder] if self.folder else []

    def on_folder_changed(self, folder: str) -> None:
        if not self._running and (folder == self.folder or (self.folder is None and folder in self._taken)):
            self.reload()

    def refresh(self, soft: bool = True) -> None:
        self.reload()

    def summary(self) -> str:
        return self.bar.summary.text()

    def focus_view(self) -> None:
        self.table.setFocus()

    def selected_entries(self):
        return []                                  # the table is not a file view (Delete there deletes nothing)

    def shutdown(self) -> None:
        self._timer.stop()
        if self._planning is not None:
            self._planning.cancel()
        super().shutdown()
