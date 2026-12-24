"""
What is in one Pod: the panel at the side of the cards.

    ▣ Website launch                                          ✕
      /home/me/Work/Website launch
      [Open] [Add files…] [Compress…] […]
    Links                Size of the originals     They are in
    4 folders, 6 files   386 MB                    3 folders
    ┌ ⚠ 2 originals are missing ─────────────────────────────┐   (or: its drive isn't connected, the folder is gone...)
    │   They were moved, renamed or deleted.                  │
    │   [Look for them…] [Remove these 2 links]               │
    └─────────────────────────────────────────────────────────┘
      Name              Its original is in     Size     Modified
    ✗ Brand guide.pdf   /home/me/Downloads              Missing
    ▣ Fonts             /home/me/Work/Website  3.1 MB   2026-10-28

Files dropped anywhere on it are linked into the Pod. What the buttons do is in tab.py.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from ...core.formatting import human_size, human_time, plural
from ...services.pod_info import AWAY, CLOSED, FOUND, MISSING, OWN, STATES, PodItem
from ..columns import manage_columns
from ..drag import DropHint, DropSession, has_files
from ..elided_label import ElidedLabel, PathLabel
from ..flow import Flow
from ..menus import add
from ..table_rows import LongList, RowTable, chosen_rows, rows_on_show, select_rows, selected_rows
from ..themes import ensure_contrast, mix, per_palette
from ..views.cells import RIGHT_MIDDLE, path_columns
from .cards import Card, missing_text, size_text

NAME, WHERE, SIZE, WHEN = range(4)


@per_palette
def trouble_colours(pal: Dict[str, str]) -> Dict[str, tuple]:
    """state -> (the fill of its row, what is written on it), of the links that lead nowhere now."""
    bg, fg, out = pal.get("bg", "#1e1e1e"), pal.get("fg", "#dddddd"), {}
    for states, key in (((MISSING, CLOSED), "error"), ((AWAY,), "ansi_yellow")):
        colour = pal.get(key) or fg
        fill = mix(bg, colour, 0.16)
        for state in states:
            out[state] = (fill, ensure_contrast(colour, fill, 4.5, fg))
    return out


class ItemModel(LongList):
    COLUMNS = ["Name", "Its original is in", "Size", "Modified"]
    RIGHT = (SIZE,)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)
        self.items: List[PodItem] = []
        self.sizes: Dict[str, int] = {}                      # of the folders, once they are worked out

    def set_items(self, items: List[PodItem]) -> None:
        """Those with something the matter first, then folders, then files."""
        self.items = sorted(items, key=lambda i: (STATES.index(i.state) if i.state in (MISSING, CLOSED, AWAY) else len(STATES),
                                                  not i.entry.is_dir, i.entry.name.lower()))
        self.arrange(another=True)

    def size(self) -> int:
        return len(self.items)

    def size_of(self, item: PodItem) -> Optional[int]:
        if item.state not in (FOUND, OWN):
            return None
        return self.sizes.get(item.original or item.entry.path) if item.entry.is_dir else item.entry.size

    def key(self, number: int, column: int):
        item = self.items[number]
        if column == SIZE:
            return self.size_of(item)
        if column == WHEN:
            return item.entry.mtime if item.state in (FOUND, OWN) else float(-STATES.index(AWAY) + STATES.index(item.state) - 1)
        return item.entry.name if column == NAME else self._where(item)

    def item_at(self, row: int) -> Optional[PodItem]:
        number = self.number(row)
        return self.items[number] if number >= 0 else None

    @staticmethod
    def _where(item: PodItem) -> str:
        return "In the Pod itself" if item.state == OWN else item.folder or "Elsewhere on this drive"

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        item, column = self.item_at(index.row()), index.column()
        if item is None:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            if column == NAME:
                return item.entry.name.replace("\n", "⏎")
            if column == WHERE:
                return self._where(item)
            if column == SIZE:
                size = self.size_of(item)
                return "" if size is None else human_size(size)
            return {MISSING: "Missing", CLOSED: "Can't be read", AWAY: "Not connected"}.get(item.state) or human_time(item.entry.mtime)
        if role == Qt.ItemDataRole.DecorationRole and column == NAME:
            icons = self.ctx.icons
            return icons.symbol("close", force=True, tint="error") if item.state in (MISSING, CLOSED) else icons.for_entry(item.entry)
        if role == Qt.ItemDataRole.ForegroundRole:
            colours = trouble_colours(self.ctx.theme.palette).get(item.state)
            return QColor(colours[1]) if colours else QColor(self.ctx.theme.palette.get("fg_dim", "#888888")) if column != NAME else None
        if role == Qt.ItemDataRole.TextAlignmentRole and column == SIZE:
            return RIGHT_MIDDLE
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(filter(None, (item.original or item.entry.path, {
                MISSING: "It isn't there any more", AWAY: f"{item.note} is not connected", CLOSED: item.note}.get(item.state))))
        return None


class _Rows(RowTable):
    """(A list with a stylesheet draws no BackgroundRole.)"""

    def paintEvent(self, event) -> None:                     # noqa: N802
        model, colours = self.model(), trouble_colours(self.model().ctx.theme.palette)
        painter = QPainter(self.viewport())
        for row in rows_on_show(self):
            item = model.item_at(row)
            if item is not None and item.state in colours:
                painter.fillRect(0, self.rowViewportPosition(row), self.viewport().width(), self.rowHeight(row),
                                 QColor(colours[item.state][0]))
        painter.end()
        super().paintEvent(event)


class Trouble(QFrame):
    """What is the matter, and what can be done about it."""

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent, objectName="PodTrouble")
        self.ctx = ctx
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.kind = ""
        rows = QVBoxLayout(self)
        rows.setContentsMargins(12, 9, 12, 10)
        rows.setSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.mark = QLabel(self)
        self.mark.setFixedSize(18, 18)
        line.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.what = ElidedLabel("", self, mode=Qt.TextElideMode.ElideRight)
        self.why = ElidedLabel("", self, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        texts.addWidget(self.what)
        texts.addWidget(self.why)
        line.addLayout(texts, 1)
        rows.addLayout(line)
        self.first, self.second = QPushButton(self), QPushButton(self)
        self._does: List[Callable] = [lambda: None, lambda: None]
        self.first.clicked.connect(lambda: self._does[0]())
        self.second.clicked.connect(lambda: self._does[1]())
        self.buttons = QWidget(self)
        row = QHBoxLayout(self.buttons)
        row.setContentsMargins(28, 0, 0, 0)
        flow = Flow(self.buttons)
        flow.fill([self.first, self.second])
        row.addWidget(flow, 1)
        rows.addWidget(self.buttons)
        self.hide()

    def say(self, kind: str, what: str, why: str, *does) -> None:
        """``kind``: "error" or "away". ``does``: (button, what it does), at most two."""
        self.kind = kind
        self.what.setText(what)
        self.why.setText(why)
        for button, n in ((self.first, 0), (self.second, 1)):
            button.setVisible(n < len(does))
            if n < len(does):
                button.setText(does[n][0])
                self._does[n] = does[n][1]
        self.buttons.setVisible(bool(does))
        self.restyle()
        self.show()

    def restyle(self) -> None:
        font = QFont(QApplication.font())
        font.setBold(True)
        self.what.setFont(font)
        if self.kind:
            tint = "error" if self.kind == "error" else "ansi_yellow"
            self.mark.setPixmap(self.ctx.icons.symbol("warning" if self.kind == "error" else "plug", force=True, tint=tint).pixmap(18, 18))
            if self.property("kind") != self.kind:
                self.setProperty("kind", self.kind)
                self.style().unpolish(self)
                self.style().polish(self)


class Contents(QWidget):
    LEAST = 380

    def __init__(self, ctx, tab, parent=None) -> None:
        super().__init__(parent)
        self.ctx, self.tab = ctx, tab
        self.card: Optional[Card] = None
        self._shown: tuple = ()                              # what the list shows: (its path, each item's facts)
        self._drop: Optional[DropSession] = None
        self.setMinimumWidth(self.LEAST)
        self.setAcceptDrops(True)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.top = QFrame(self, objectName="PodTop")
        rows = QVBoxLayout(self.top)
        rows.setContentsMargins(16, 14, 10, 14)
        rows.setSpacing(12)
        line = QHBoxLayout()
        line.setSpacing(12)
        self.icon = QLabel(self.top)
        self.icon.setFixedSize(40, 40)
        line.addWidget(self.icon)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.name = ElidedLabel("", self.top, mode=Qt.TextElideMode.ElideRight)
        self.where = PathLabel("", self.top, objectName="Dim")
        texts.addWidget(self.name)
        texts.addWidget(self.where)
        line.addLayout(texts, 1)
        self.close_btn = QToolButton(self.top, autoRaise=True)
        self.close_btn.setIcon(ctx.icons.symbol("close", force=True))
        self.close_btn.setToolTip("Close (Esc)")
        self.close_btn.clicked.connect(tab.close_contents)
        line.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        rows.addLayout(line)

        self.open_btn = QPushButton("Open", self.top)
        self.open_btn.setDefault(True)
        self.open_btn.setToolTip("Open the Pod in the main window")
        self.open_btn.clicked.connect(lambda: tab.open_pods([self.card.path]))
        self.add_btn = QPushButton("Add files…", self.top)
        self.add_btn.setToolTip("Link more files into this Pod. They stay where they are")
        self.add_btn.clicked.connect(lambda: tab.add_files(self.card.path))
        self.compress_btn = QPushButton("Compress…", self.top)
        self.compress_btn.setToolTip("Pack the originals into one archive, to send or keep")
        self.compress_btn.clicked.connect(lambda: ctx.commands.compress_selected([self.card.path]))
        self.more_btn = QPushButton("More", self.top)
        self.more_menu = QMenu(self.more_btn)
        self.more_menu.aboutToShow.connect(self._fill_more)
        self.more_btn.setMenu(self.more_menu)
        buttons = Flow(self.top, 6)
        buttons.fill([self.open_btn, self.add_btn, self.compress_btn, self.more_btn])
        rows.addWidget(buttons)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(1)
        self.facts: Dict[str, ElidedLabel] = {}
        self._titles: List[ElidedLabel] = []
        for n, (key, title) in enumerate((("links", "Links"), ("size", "Size of the originals"), ("places", "They are in"),
                                          ("made", "Made"), ("changed", "Last changed"))):
            label = ElidedLabel(title, self.top, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
            value = self.facts[key] = ElidedLabel("", self.top, mode=Qt.TextElideMode.ElideRight)
            at = n // 3 * 3
            grid.addWidget(label, at, n % 3)
            grid.addWidget(value, at + 1, n % 3)
            self._titles.append(label)
        grid.setRowMinimumHeight(2, 8)
        for n, share in enumerate((4, 3, 3)):                # "12 folders, 40 files, 3 missing" is the longest
            grid.setColumnStretch(n, share)
        rows.addLayout(grid)
        self.trouble = Trouble(ctx, self.top)
        rows.addWidget(self.trouble)
        column.addWidget(self.top)

        self.model = ItemModel(ctx, self)
        self.table = _Rows(self)
        self.table.setFrameShape(QFrame.Shape.NoFrame)
        self.table.setModel(self.model)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.doubleClicked.connect(lambda index: self._activate([self.model.item_at(index.row())]))
        wide = self.table.fontMetrics().horizontalAdvance    # (a date is as long as its format says)
        manage_columns(self.table, ctx, "pods", fixed=1, stretch=WHERE, widths={
            NAME: 180, WHERE: 200, SIZE: wide("888.8 MB") + 18, WHEN: max(wide(human_time(86400 * 300)), wide("Not connected")) + 18})
        path_columns(self.table, (WHERE,))
        column.addWidget(self.table, 1)
        self._hint = DropHint(self.table)
        self.restyle()

    # -- what it shows -------------------------------------------------------------------------
    def show_card(self, card: Card) -> None:
        self.card = card
        self.name.setText(card.name)
        self.where.setText(card.path)
        self.icon.setPixmap(self.ctx.icons.folder_for(card.path).pixmap(40, 40))
        info, here = card.info, card.is_here
        items = info.items if info is not None and here else []
        self._say_facts(card)
        self._say_trouble(card)
        for button in (self.open_btn, self.add_btn, self.compress_btn):
            button.setEnabled(here)
        self.model.sizes = self.tab.folder_sizes
        shown = (card.path, [(i.entry.name, i.state, i.original, i.entry.size, i.entry.mtime) for i in items])
        if shown != self._shown:
            same_pod = bool(self._shown) and self._shown[0] == card.path
            self._shown = shown
            names = {i.entry.name for i in self.selected_items()} if same_pod else set()
            at = self.table.verticalScrollBar().value() if same_pod else 0
            self.model.set_items(items)
            if names:
                select_rows(self.table, [row for row in range(self.model.rowCount()) if self.model.item_at(row).entry.name in names])
            self.table.verticalScrollBar().setValue(at)
        else:
            self.table.viewport().update()

    def _say_facts(self, card: Card) -> None:
        info, seen, facts = card.info, card.seen, self.facts
        if info is None or not card.is_here:
            facts["links"].setText(plural(card.links, "link") if "links" in seen else "–")
            facts["places"].setText("–")
        else:
            folders = sum(1 for i in info.found if i.entry.is_dir)
            files = len(info.found) - folders
            parts = [plural(folders, "folder")] * bool(folders) + [plural(files, "file")] * bool(files)
            parts += [f"{len(some):,} {what}" for some, what in ((info.missing, "missing"), (info.away, "not connected"),
                                                                 (info.closed, "can't be read"), (info.own, "of its own")) if some]
            facts["links"].setText(", ".join(parts) or "None yet")
            places = info.places
            facts["places"].setText(places[0] if len(places) == 1 else plural(len(places), "folder") if places else "–")
            facts["places"].setToolTip("\n".join(places[:20]) + ("\n…" if len(places) > 20 else ""))
        facts["size"].setText(size_text(seen) or ("Working it out…" if self.tab.is_sizing(card) else "–"))
        made = info.made if info is not None and card.is_here else seen.get("made", 0)
        facts["made"].setText(human_time(made) if made else "–")
        facts["changed"].setText(human_time(card.changed) if card.changed else "–")

    def _say_trouble(self, card: Card) -> None:
        info, tab, say = card.info, self.tab, self.trouble.say
        if info is None:
            self.trouble.hide()
        elif info.state == MISSING:
            say("error", "This folder is gone", "It was moved, renamed or deleted.", ("Look for it…", lambda: tab.look_for_pod(card)),
                ("Forget it", lambda: tab.forget([card.path])))
        elif info.state == CLOSED:
            say("error", "This Pod can't be read", info.note, ("Try again", tab.check_again))
        elif info.state == AWAY:
            links = f"It had {plural(card.links, 'link')} when it was last seen, {human_time(card.seen['at'])}." if card.seen.get("at") else \
                "What is in this Pod can't be seen until it is."
            say("away", f"{info.note} is not connected", links)
        elif info.missing:
            count = len(info.missing)
            say("error", missing_text(count), f"{'It was' if count == 1 else 'They were'} moved, renamed or deleted.",
                ("Look for it…" if count == 1 else "Look for them…", lambda: tab.look_for(card, info.missing)),
                ("Remove this link" if count == 1 else f"Remove these {count:,} links", lambda: tab.remove(info.missing)))
        elif info.closed:
            say("error", f"{plural(len(info.closed), 'original')} can't be read", info.closed[0].note, ("Try again", tab.check_again))
        elif info.away:
            drives, one = " and ".join(info.drives[:2]), len(info.drives) == 1
            say("away", f"{drives} {'is' if one else 'are'} not connected",
                f"{plural(len(info.away), 'original')} {'is' if len(info.away) == 1 else 'are'} on {'it' if one else 'them'}. "
                f"{'The link works' if len(info.away) == 1 else 'The links work'} again when {'it is' if one else 'they are'} connected.")
        else:
            self.trouble.hide()

    def restyle(self) -> None:
        big, bold = QFont(QApplication.font()), QFont(QApplication.font())
        big.setBold(True)
        big.setPointSizeF(big.pointSizeF() * 1.25)
        bold.setBold(True)
        self.name.setFont(big)
        for value in self.facts.values():
            value.setFont(bold)
        self.close_btn.setIcon(self.ctx.icons.symbol("close", force=True))
        self.trouble.restyle()
        if self.card is not None:
            self.icon.setPixmap(self.ctx.icons.folder_for(self.card.path).pixmap(40, 40))

    # -- the list ------------------------------------------------------------------------------
    def selected_items(self) -> List[PodItem]:
        return [self.model.item_at(index.row()) for index in selected_rows(self.table)]

    def _activate(self, items: List[PodItem]) -> None:
        lost = [i for i in items if i.state == MISSING]
        if lost:
            self.tab.look_for(self.card, lost)
            return
        away = next((i for i in items if i.state == AWAY), None)
        if away is not None:
            self.ctx.commands.status(f"{away.note} is not connected", "error")
        elif items:
            self.tab.on_view_activate([i.entry for i in items], False)

    def _menu(self, pos: QPoint) -> None:
        items = [self.model.item_at(index.row()) for index in chosen_rows(self.table, pos)]
        lost = [i for i in items if i.state == MISSING]

        def own(menu) -> None:
            if lost:
                add(menu, "Look for it…" if len(lost) == 1 else f"Look for these {len(lost):,}…", lambda: self.tab.look_for(self.card, lost),
                    self.ctx.icons.symbol("search", force=True))
        at = self.table.viewport().mapToGlobal(pos)
        if items:
            self.tab.show_menu(at, [i.entry for i in items], own if lost else None)
        else:
            self.tab.show_pod_menu(at, [self.card])

    def _fill_more(self) -> None:
        self.more_menu.clear()
        if self.card is not None:
            self.tab.fill_menu(self.more_menu, [self.card])

    def keyPressEvent(self, event) -> None:                  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.selected_items():
            self._activate(self.selected_items())
        else:
            super().keyPressEvent(event)

    # -- files dropped on it ---------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:                 # noqa: N802
        if self.card is None or not has_files(event.mimeData()):
            event.ignore()
            return
        self._drop = DropSession(self.ctx, event.mimeData())
        self.dragMoveEvent(event)
        event.accept()

    def dragMoveEvent(self, event) -> None:                  # noqa: N802
        if self._drop is None or self.card is None:
            event.ignore()
            return
        if not self.card.is_here:
            event.ignore()
            return
        plan = self._drop.aim(event, self.card.path)
        self._hint.say(self._drop.describe(self.card.path, plan), plan.op is not None, self.ctx.theme.palette)

    def dragLeaveEvent(self, event) -> None:                 # noqa: N802
        self._drop = None
        self._hint.hide()
        event.accept()

    def dropEvent(self, event) -> None:                      # noqa: N802
        session, self._drop = self._drop, None
        self._hint.hide()
        if session is not None and self.card is not None and self.card.is_here:
            session.drop(event, self.card.path)
