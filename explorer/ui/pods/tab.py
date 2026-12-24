"""
Pods - every Pod there is, as cards; the one that is picked shows its links at the side.

    ┌ ▣ Pods  8 Pods · 106 links · 2 need a look ── [Find a Pod or a file] [New Pod…] [Look for Pods…] ┐
    │ Show [All 8] [Need a look 2] [Not connected 1]                        Sort by [Last changed ▾]   │
    │ ┌─────────┐ ┌─────────┐ │ ▣ Website launch                                                 ✕     │
    │ │ a card  │ │ a card  │ │ /home/me/Work/Website launch                                           │
    │ └─────────┘ └─────────┘ │ [Open] [Add files…] [Compress…] [More]                                 │
    │ ┌─────────┐ ┌ ─ ─ ─ ─ ┐ │ ...                                                                    │
    │ │ a card  │   New Pod…  │   Name            Its original is in      Size    Modified             │
    │ └─────────┘ └ ─ ─ ─ ─ ┘ │   ...                                                                  │
    └──────────────────────────────────────────────────────────────────────────────────────────────────┘

cards.py and contents.py show it; here is what they show: the Pods of core/pods.py, each read by services/pod_info.py in
a thread. They are read again when something changes in them or where their originals are, when a drive comes or goes, and
when you come back to the window after a while.

How big the originals are takes longer - linked folders are read through - so that is worked out one Pod after the other,
remembered, and done again only when the Pod changed or after a day (Settings -> Utilities -> Pods; F5 does it now).
"""
from __future__ import annotations

import os
import time
from functools import partial
from typing import Dict, List, Optional, Set

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QProgressBar, QPushButton,
                               QSplitter, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.fileinfo import FileEntry
from ...core.formatting import plural, reason
from ...core.paths import folder_key, folder_of, is_inside, name_of
from ...core.platform_info import IS_WINDOWS, home
from ...core.settings_schema import matches, words
from ...core.tasks import Cancelled, CancelToken
from ...services import pod_finder, pod_info
from ...services.away import Drives
from ...services.pod_info import CLOSED, FOUND, MISSING, PodInfo, PodItem
from .. import dialogs
from ..elided_label import ElidedLabel
from ..file_rows import FILE_KEYS, file_row
from ..menus import add
from ..segments import Segments
from ..utility.base import UtilityTab
from .cards import LEAST, MARGIN, Card, PodCards
from .contents import Contents

CALM_MS = 600                                    # after the last change in a folder, before what is in it is read again
AGAIN_AFTER = 20                                 # seconds away from the window: then they are all read again
WATCHED = 24                                     # folders with originals of the Pod on show that are watched
SHOW = {"all": lambda card: True, "look": lambda card: card.needs_a_look, "away": lambda card: card.not_connected}
ORDERS = (("changed", "Last changed"), ("name", "Name"), ("links", "Number of links"), ("size", "Size"), ("folder", "Where it is"))
KEYS = {"changed": lambda c: (-c.changed, c.name.lower()), "name": lambda c: (c.name.lower(), c.path),
        "links": lambda c: (-c.links, c.name.lower()), "size": lambda c: (-c.size, c.name.lower()),
        "folder": lambda c: (folder_of(c.path).lower(), c.name.lower())}


class PodsTab(UtilityTab):
    KIND, TITLE, SHAPE = "pods", "Pods", "pod"
    WINDOW_SIZE = (1180, 760)
    WINDOW_KEYS = UtilityTab.WINDOW_KEYS + FILE_KEYS

    def build(self, body: QVBoxLayout) -> None:
        self._cards: Dict[str, Card] = {}                    # by folder_key
        self._asked: Dict[str, int] = {}                     # how often each was read: only the last answer counts
        self._to_save: Dict[str, dict] = {}
        self._read_at = 0.0
        self._touched: Set[str] = set()                      # folders in which something was changed
        self.folder_sizes: Dict[str, int] = {}               # of the linked folders, worked out in this session
        self._size_again: Set[str] = set()                   # Pods whose size is out of date, whatever is remembered
        self._sizing: Optional[Card] = None
        self._size_token = CancelToken()
        self._looking: Optional[CancelToken] = None
        self._which = "all"
        self._timer = partial(QTimer, self, singleShot=True)
        self._arrange_timer = self._timer(interval=30, timeout=self._arrange)
        self._save_timer = self._timer(interval=800, timeout=self._save)
        self._touched_timer = self._timer(interval=CALM_MS, timeout=self._look_at_touched)
        self._width_timer = self._timer(interval=400, timeout=self._remember_width)

        icons, buttons = self.ctx.icons, self.header.buttons
        self.search = QLineEdit(self, clearButtonEnabled=True)
        self.search.setPlaceholderText("Find a Pod or a file")
        self.search.addAction(icons.symbol("search", force=True), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setFixedWidth(230)
        self.search.textChanged.connect(lambda _text: self._arrange())
        self.search.installEventFilter(self)
        self.new_btn = QPushButton("New Pod…", self.header)
        self.new_btn.setToolTip("A Pod is a folder of links: what you put in it stays where it is")
        self.new_btn.clicked.connect(lambda: self.new_pod())
        self.look_btn = QPushButton("Look for Pods", self.header)
        self.look_btn.setToolTip("Find Pods that aren't here: made on another computer, or moved by another program")
        menu = QMenu(self.look_btn)
        add(menu, "In your home folder", lambda: self.look_for_pods([home()]), icons.symbol("home", force=True))
        add(menu, "On the whole computer", lambda: self.look_for_pods(self._whole_computer()), icons.symbol("computer", force=True))
        add(menu, "In a folder…", self._look_in_a_folder, icons.symbol("folder", force=True))
        self.look_btn.setMenu(menu)
        for w in (self.search, self.new_btn, self.look_btn):
            buttons.addWidget(w)

        panel = QFrame(self, objectName="UtilityPanel")
        line = QHBoxLayout(panel)
        line.setContentsMargins(MARGIN, 8, MARGIN, 8)
        line.addWidget(QLabel("Show", panel, objectName="UtilitySection"))
        self.filters = Segments([("all", "All"), ("look", "Need a look"), ("away", "Not connected")], panel)
        self.filters.set_current("all")
        self.filters.chosen.connect(self._show_which)
        line.addWidget(self.filters, 1)
        line.addWidget(QLabel("Sort by", panel, objectName="UtilitySection"))
        self.order = QComboBox(panel)
        for key, label in ORDERS:
            self.order.addItem(label, key)
        self.order.setCurrentIndex(max(0, self.order.findData(self.ctx.settings.get("pods.sort", "changed"))))
        self.order.activated.connect(lambda _n: (self.ctx.settings.set("pods.sort", self.order.currentData()), self._arrange()))
        line.addWidget(self.order)
        body.addWidget(panel)

        self.progress_row = QWidget(self)
        line = QHBoxLayout(self.progress_row)
        line.setContentsMargins(12, 6, 12, 6)
        bar = QProgressBar(self.progress_row, minimum=0, maximum=0, textVisible=False)
        bar.setFixedWidth(160)
        self.progress_label = ElidedLabel("", self.progress_row, objectName="Dim")
        stop = QPushButton("Stop", self.progress_row)
        stop.clicked.connect(self._stop_looking)
        line.addWidget(bar)
        line.addWidget(self.progress_label, 1)
        line.addWidget(stop)
        self.progress_row.hide()
        body.addWidget(self.progress_row)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.cards = PodCards(self.ctx, self.splitter)
        self.cards.previews = bool(self.ctx.settings.get("pods.previews", True))
        self.cards.fit()
        self.cards.setMinimumWidth(LEAST + 2 * MARGIN + 1)
        self.cards.waits = lambda: self.contents.isHidden()
        self.contents = Contents(self.ctx, self, self.splitter)
        self.contents.hide()
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.splitterMoved.connect(lambda *_: self._width_timer.start())
        body.addWidget(self.splitter, 1)

        self.cards.picked.connect(self._picked)
        self.cards.opened.connect(self.open_pods)
        self.cards.new_wanted.connect(lambda: self.new_pod())
        self.cards.dropped.connect(self.new_pod)
        self.cards.pressed_button.connect(self._card_button)
        self.cards.menu_wanted.connect(self._cards_menu)
        listen = self.ctx.bus.subscribe
        self._unsubs += [listen(Topics.PODS_CHANGED, lambda path="", **_: self._pods_changed(path)),
                         listen(Topics.DEVICES_CHANGED, lambda **_: self.check_again(sizes=False)),
                         listen(Topics.FOLDER_COLORS_CHANGED, lambda **_: self._draw_again()),
                         listen(Topics.FORMAT_CHANGED, lambda **_: self._draw_again()),
                         listen(Topics.SETTINGS_CHANGED, self._on_setting)]
        self._pods_changed()

    # -- what the app asks -----------------------------------------------------------------------
    def get_state(self) -> dict:
        return {"utility": self.KIND, "show": self.contents.card.path if self.is_open() else ""}

    def restore(self, state: dict) -> None:
        path = state.get("show")
        card = self._cards.get(folder_key(path)) if path else None
        if card is not None:
            self.search.clear()
            self._show_which("all")
            self.cards.select([card.path])
            self.show_contents(card)

    @property
    def path(self) -> str:
        return self.contents.card.path if self.is_open() else super().path

    def selected_entries(self) -> List[FileEntry]:
        """What the keys work on: files of the Pod on show if you are in its list, else the Pods themselves."""
        focus = self.focusWidget()
        if self.is_open() and focus is not None and self.contents.isAncestorOf(focus):
            return [item.entry for item in self.contents.selected_items()]
        return [self._row_of(card) for card in self.cards.selected_cards()]

    def select_all(self) -> None:
        focus = self.focusWidget()
        (self.contents.table if focus is not None and self.contents.isAncestorOf(focus) else self.cards).selectAll()

    def focus_view(self) -> None:
        self.cards.setFocus()

    def watched_folders(self) -> List[str]:
        here = [card.path for card in self._cards.values() if card.info is not None and card.is_here]
        shown = self.contents.card if self.is_open() else None
        if shown is not None and shown.info is not None:
            here += shown.info.places[:WATCHED]
        return here

    def on_folder_changed(self, folder: str) -> None:
        self._touched.add(folder)
        self._touched_timer.start()

    def refresh(self, soft: bool = True) -> None:
        """F5: everything is read again, how big it is, too."""
        self.check_again()

    def summary(self) -> str:
        return self.status_note

    def shutdown(self) -> None:
        self._size_token.cancel()
        self._stop_looking()
        self._save()
        super().shutdown()

    def _on_theme(self) -> None:
        super()._on_theme()
        self.contents.restyle()
        self.cards.fit()
        self._draw_again()

    def _on_setting(self, key: str = "", **_) -> None:
        if key == "pods.previews":
            self.cards.previews = bool(self.ctx.settings.get(key, True))
            self.cards.fit()
            self._draw_again()
        elif key == "pods.sizes":
            self._size_token.cancel()
            self._sizing = None
            self._next_size()
            self._draw_again()

    def _draw_again(self) -> None:
        self.cards.viewport().update()
        if self.is_open():
            self.contents.show_card(self.contents.card)

    # -- keys --------------------------------------------------------------------------------------
    def event(self, event) -> bool:
        """Esc closes the panel first, then the window; pasting is into the Pod on show. (Both are keys of the windows,
        which would take them otherwise.)"""
        if event.type() == QEvent.Type.ShortcutOverride and self.is_open() and \
                (event.key() == Qt.Key.Key_Escape or event.matches(QKeySequence.StandardKey.Paste)):
            event.accept()
            return True
        if event.type() == QEvent.Type.WindowActivate and self._read_at and time.monotonic() - self._read_at > AGAIN_AFTER:
            self.check_again(sizes=False)
        return super().event(event)

    def keyPressEvent(self, event) -> None:                  # noqa: N802
        if self.is_open() and event.key() == Qt.Key.Key_Escape:
            self.close_contents()
        elif self.is_open() and event.matches(QKeySequence.StandardKey.Paste) and self.contents.card.is_here:
            self.ctx.commands.paste(self.contents.card.path)
        else:
            super().keyPressEvent(event)

    def eventFilter(self, obj, event) -> bool:               # noqa: N802
        if obj is self.search and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Down:
            self.cards.setFocus()                            # from the box down into the cards
            return True
        return super().eventFilter(obj, event)

    # -- which Pods there are ------------------------------------------------------------------------
    def _pods_changed(self, path: str = "") -> None:
        """One was made, found, renamed or deleted."""
        pods = self.ctx.pods
        now = {folder_key(p): p for p in pods.all()}
        shown = folder_key(self.contents.card.path) if self.is_open() else ""
        new = [key for key in now if key not in self._cards]
        for key in [key for key in self._cards if key not in now]:
            del self._cards[key]
        for key in new:
            self._cards[key] = Card(now[key], pods.seen(now[key]))
        for key, p in now.items():
            if self._cards[key].path != p:                   # (its name as it is really written)
                self._cards[key].path, self._cards[key].name = p, name_of(p)
        self._read([self._cards[key] for key in new])
        self._arrange()
        if shown and shown not in now:
            follow = self._cards.get(folder_key(path)) if path and len(new) == 1 else None      # (it has another name now)
            if follow is not None and follow.path in [c.path for c in self.cards.cards.cards]:
                self.cards.select([follow.path])
                self.show_contents(follow)
            else:
                self.close_contents()

    def check_again(self, sizes: bool = True) -> None:
        if sizes:
            self.folder_sizes = {}
            self._size_token.cancel()
            self._sizing = None
            self._size_again = set(self._cards)
        self._read(list(self._cards.values()))

    def _read(self, cards: List[Card]) -> None:
        self._read_at = time.monotonic()
        drives, token = Drives() if cards else None, self.while_open

        def look(path: str) -> tuple:
            right = os.path.realpath(path) if IS_WINDOWS else path        # (as the disk writes it: core/pods.py, spelled)
            return pod_info.read_pod(path, drives, token), right
        for card in cards:
            key = folder_key(card.path)
            stamp = self._asked[key] = self._asked.get(key, 0) + 1
            self.ctx.runner.submit(look, card.path, pool="pods", token=token, on_done=partial(self._was_read, key, stamp),
                                   on_error=partial(self._not_read, key, stamp))

    def _was_read(self, key: str, stamp: int, answer: tuple) -> None:
        info, right = answer
        card = self._cards.get(key)
        if card is None or self._asked.get(key) != stamp:
            return
        card.info = info
        if info.state == FOUND:
            card.seen = self._to_save[card.path] = pod_info.facts(info, card.seen)
            self._save_timer.start()
        if right != card.path:
            self.ctx.pods.spelled(card.path, right)
            card.path = next((p for p in self.ctx.pods.all() if folder_key(p) == key), card.path)
            card.name = name_of(card.path)
        self._arrange_timer.start()
        self._next_size()

    def _not_read(self, key: str, stamp: int, exc: BaseException) -> None:
        if not isinstance(exc, Cancelled) and key in self._cards:
            self._was_read(key, stamp, (PodInfo(self._cards[key].path, CLOSED, reason(exc)), self._cards[key].path))

    def _save(self) -> None:
        self._save_timer.stop()
        to_save, self._to_save = self._to_save, {}
        if to_save and self.ctx.pods is not None:
            self.ctx.pods.saw(to_save)

    def _look_at_touched(self) -> None:
        touched, self._touched = {folder_key(folder) for folder in self._touched}, set()
        again = []
        for key, card in self._cards.items():
            places = card.info.places if card.info is not None else []
            if key in touched or folder_key(folder_of(card.path)) in touched or any(folder_key(p) in touched for p in places):
                again.append(card)
            linked = [i.original for i in card.info.found if i.entry.is_dir and i.original] if card.info is not None else []
            changed = [f for f in linked if any(is_inside(t, folder_key(f)) for t in touched)]
            for folder in changed:                           # (something in a linked folder: it has another size now)
                self.folder_sizes.pop(folder, None)
            if changed:
                self._size_again.add(key)
        self._read(again)
        self._next_size()

    # -- which of them are shown, and in what order ---------------------------------------------------
    def _show_which(self, which: str) -> None:
        self._which = which
        self.filters.set_current(which)
        self._arrange()

    def _arrange(self) -> None:
        self._arrange_timer.stop()
        text, all_cards = self.search.text().strip(), list(self._cards.values())
        for card in all_cards:
            card.about = ""
        cards = [card for card in all_cards if SHOW[self._which](card) and (not text or self._matches(card, text))]
        cards.sort(key=KEYS[self.order.currentData() or "changed"])
        nothing = f"No Pod has “{text}” in its name, and none of the files in them" if text else \
            {"look": "Every link leads to its original", "away": "All the drives are connected"}.get(self._which, "")
        self.cards.show_cards(cards, with_new=not text and self._which == "all", empty_text=nothing)
        if self.is_open():
            self.contents.show_card(self.contents.card)
        self._say()

    def _matches(self, card: Card, text: str) -> bool:
        """By its name, or by what is in it - then the card says what that is - or by the folder it is in."""
        if matches(text, card.name):
            return True
        items = card.info.items if card.info is not None else []
        wanted = []
        if words(text):                                      # by their names - or, if none has it, by where the originals are
            wanted = [i.entry.name for i in items if matches(text, i.entry.name, name_of(i.original))] or \
                [i.entry.name for i in items if matches(text, i.entry.name, i.original)]
        if wanted:
            card.about = "Has " + wanted[0] + (f" and {len(wanted) - 1:,} more" if len(wanted) > 1 else "")
        return bool(wanted) or matches(text, card.path)

    def _say(self) -> None:
        cards = list(self._cards.values())
        look, away = sum(c.needs_a_look for c in cards), sum(c.not_connected for c in cards)
        for key, label, count in (("all", "All", len(cards)), ("look", "Need a look", look), ("away", "Not connected", away)):
            self.filters.set_label(key, f"{label}  {count:,}" if count else label)
        parts = [plural(len(cards), "Pod"), plural(sum(c.links for c in cards), "link")]
        if look:
            parts.append(f"{look:,} {'needs' if look == 1 else 'need'} a look")
        self.status_note = " · ".join(parts) if cards else "No Pods yet"
        self.header.set_subtitle(self.status_note if cards else "A Pod is a folder of links: what you put in it stays where it is")
        self.updated()

    # -- the panel at the side -------------------------------------------------------------------------
    def is_open(self) -> bool:
        return not self.contents.isHidden() and self.contents.card is not None

    def _picked(self) -> None:
        selected, current = self.cards.selected_paths(), self.cards.current_path()
        if not selected:
            self._hide_contents()
            return
        self.show_contents(self._cards[folder_key(current if current in selected else selected[-1])])

    def show_contents(self, card: Card) -> None:
        opening = self.contents.isHidden()
        self.contents.show_card(card)
        if opening:
            self.contents.show()
            self._make_room()
        self._next_size()
        self.updated()

    def _make_room(self) -> None:
        total, wide = self.splitter.width(), int(self.ctx.settings.get("pods.panel_width", 0) or 0)
        wide = wide or max(self.contents.LEAST, round(total * 0.46))
        self.splitter.setSizes([max(1, total - wide), wide])
        QTimer.singleShot(0, self._scroll_to_current)

    def _scroll_to_current(self) -> None:
        """(The cards were moved to make room for the panel.)"""
        if self.is_open():
            self.cards.scrollTo(self.cards.currentIndex())

    def showEvent(self, event) -> None:                      # noqa: N802
        """(Opened with a Pod on show, it didn't know yet how wide it would be.)"""
        super().showEvent(event)
        if self.is_open():
            QTimer.singleShot(0, self._make_room)

    def close_contents(self) -> None:
        """✕, Esc."""
        self.cards.clearSelection()
        self._hide_contents()

    def _hide_contents(self) -> None:
        if not self.contents.isHidden():
            had_focus = self.contents.isAncestorOf(self.focusWidget()) if self.focusWidget() is not None else False
            self.contents.hide()
            if had_focus:
                self.cards.setFocus()
            self.updated()

    def _remember_width(self) -> None:
        if self.is_open():
            self.ctx.settings.set("pods.panel_width", self.contents.width())

    # -- how big the originals are ----------------------------------------------------------------------
    def _wants_size(self, card: Card) -> bool:
        if card.info is None or not card.is_here or self.ctx.settings.get("pods.sizes", "local") == "never":
            return False
        if folder_key(card.path) in self._size_again or pod_info.size_is_old(card.seen, card.info):
            return True
        if not self.is_open() or self.contents.card is not card:
            return False                                     # (the panel lists its folders one by one)
        return any(f not in self.folder_sizes and not self._skips(f) for f in self._folders_in(card))

    @staticmethod
    def _folders_in(card: Card) -> List[str]:
        return [i.original or i.entry.path for i in card.info.found + card.info.own if i.entry.is_dir]

    def _skips(self, folder: str) -> bool:
        return self.ctx.settings.get("pods.sizes", "local") == "local" and self.ctx.commands.is_network_location(folder)

    def is_sizing(self, card: Card) -> bool:
        """Is that being worked out, or about to be?"""
        return self._sizing is card or self._wants_size(card)

    def _next_size(self) -> None:
        if self._sizing is not None:
            return
        waiting = [card for card in self._cards.values() if self._wants_size(card)]
        if not waiting:
            return
        card = self.contents.card if self.is_open() and self.contents.card in waiting else waiting[0]
        self._sizing, self._size_token = card, CancelToken()
        self._size_again.discard(folder_key(card.path))
        info, token, known = card.info, self._size_token, self.folder_sizes
        skip = {f for f in self._folders_in(card) if self._skips(f)}

        def work() -> tuple:
            sizes = pod_info.folder_sizes(info, token, known, skip.__contains__)
            return pod_info.total_size(info, sizes)

        def done(size: tuple) -> None:
            self._sizing = None
            if folder_key(card.path) in self._cards:
                card.seen = self._to_save[card.path] = pod_info.facts(info, card.seen, size)
                self._save_timer.start()
                self.cards.repaint_card(card.path)
                if self.order.currentData() == "size":
                    self._arrange_timer.start()
                if self.is_open() and self.contents.card is card:
                    self.contents.show_card(card)
            self._next_size()

        def failed(exc: BaseException) -> None:
            if not isinstance(exc, Cancelled):
                done((card.size, False))
        self.ctx.runner.submit(work, pool="misc", token=token, on_done=done, on_error=failed)

    # -- what the buttons do -------------------------------------------------------------------------------
    @staticmethod
    def _row_of(card: Card) -> FileEntry:
        return file_row(card.path, True, 0, card.changed)

    def open_pods(self, paths: List[str]) -> None:
        cards = [self._cards[folder_key(p)] for p in paths if folder_key(p) in self._cards]
        away = [c for c in cards if not c.is_here]
        for card in away:
            self.show_contents(card)                         # (which says why, and what can be done)
        self.on_view_activate([self._row_of(c) for c in cards if c.is_here], False)

    def new_pod(self, paths: Optional[List[str]] = None) -> None:
        """An empty one, or one with links to files that were dropped here."""
        path = self.ctx.commands.pod_of(list(paths or []), show=False)
        card = self._cards.get(folder_key(path)) if path else None
        if card is not None:
            self.restore({"show": card.path})

    def add_files(self, pod: str, folder: bool = False) -> None:
        card = self._cards.get(folder_key(pod))
        start = card.info.places[0] if card is not None and card.info is not None and card.info.places else home()
        title = f"Link into “{name_of(pod)}”"
        if folder:
            chosen = [QFileDialog.getExistingDirectory(self, title, start)]
        else:
            chosen = QFileDialog.getOpenFileNames(self, title, start)[0]
        chosen = [os.path.normpath(p) for p in chosen if p]
        if chosen:
            self.ctx.commands.add_to_pod(pod, chosen)

    def forget(self, paths: List[str]) -> None:
        """Off the list. The folders stay."""
        for path in paths:
            self.ctx.pods.forget(path)
        what = f"“{name_of(paths[0])}” is" if len(paths) == 1 else f"{len(paths):,} Pods are"
        self.ctx.commands.status(f"{what} not listed any more. (Nothing was deleted.)")

    def remove(self, items: List[PodItem]) -> None:
        self.ctx.commands.delete([item.entry.path for item in items])

    def _card_button(self, path: str) -> None:
        card = self._cards[folder_key(path)]
        if card.info is None:
            return
        if card.info.state == MISSING:
            self.forget([path])
        elif card.info.missing:
            self.look_for(card, card.info.missing)

    def look_for(self, card: Card, items: List[PodItem]) -> None:
        """Where the originals of these links went, and links to there."""
        from ...services.pod_links import relink
        from .lost import LostDialog
        items = [item for item in items if item.original]
        found = LostDialog(self, self.ctx, list(dict.fromkeys(item.original for item in items))).run() if items else {}
        links = [(item.entry.path, found[item.original]) for item in items if item.original in found]
        if not links:
            return

        def work() -> List[str]:
            errors = []
            for link, target in links:
                try:
                    relink(link, target)
                except OSError as exc:
                    errors.append(f"{name_of(link)}: {reason(exc)}")
            return errors

        def done(errors: List[str]) -> None:
            self.ctx.bus.publish(Topics.FS_CHANGED, paths=[card.path])
            self._read([card])
            mended = len(links) - len(errors)
            if mended:
                self.ctx.commands.status(f"{plural(mended, 'link')} {'leads' if mended == 1 else 'lead'} to "
                                         f"{'its original' if mended == 1 else 'their originals'} again")
            if errors:
                dialogs.show_errors(self, "Some links couldn't be mended", errors)
        self.ctx.runner.submit(work, pool="ops", token=self.while_open, on_done=done, on_error=lambda exc: done([reason(exc)] * len(links)))

    def look_for_pod(self, card: Card) -> None:
        """The whole folder is gone: it was moved, or has another name."""
        from .lost import LostDialog
        now = LostDialog(self, self.ctx, [card.path], pods=True).run().get(card.path)
        if now:
            self.ctx.commands.follow("rename", [{"src": card.path, "dst": now}])

    # -- menus -------------------------------------------------------------------------------------------------
    def _cards_menu(self, at) -> None:
        cards = self.cards.selected_cards()
        under = self.cards.indexAt(self.cards.viewport().mapFromGlobal(at))
        card = self.cards.cards.card(under)
        if card is not None:
            self.cards.menu_on = card.path
            self.cards.repaint_card(card.path)
            self.show_pod_menu(at, cards if card in cards else [card])
            self.cards.menu_on = ""
            self.cards.repaint_card(card.path)
        else:
            def own(menu) -> None:
                add(menu, "New Pod…", lambda: self.new_pod(), self.ctx.icons.symbol("pod", force=True))
                add(menu, "Check them all again", self.check_again, self.ctx.icons.symbol("refresh", force=True), "view.refresh", self.ctx)
            self.show_menu(at, [], own)

    def show_pod_menu(self, at, cards: List[Card]) -> None:
        """The menu of the whole app for these folders - of those that are there."""
        here = [card for card in cards if card.is_here]
        self.show_menu(at, [self._row_of(card) for card in here], lambda menu: self.fill_menu(menu, cards, whole=not here))

    def fill_menu(self, menu, cards: List[Card], whole: bool = True) -> None:
        """What can be done with these Pods. ``whole``: also what the app's own menu has for every folder."""
        icon = partial(self.ctx.icons.symbol, force=True)
        one = cards[0] if len(cards) == 1 else None
        if one is not None and one.is_here:
            if not whole:
                add(menu, "Add files…", lambda: self.add_files(one.path), icon("plus"))
            add(menu, "Add a folder…", lambda: self.add_files(one.path, folder=True), icon("folder-new"))
            if one.info is not None and one.info.missing:
                add(menu, "Look for the missing originals…", lambda: self.look_for(one, one.info.missing), icon("search"))
        elif one is not None and one.info is not None and one.info.state == MISSING:
            add(menu, "Look for it…", lambda: self.look_for_pod(one), icon("search"))
        add(menu, "Check again", lambda: self._check(cards), icon("refresh"))
        if whole and one is not None and one.is_here:
            add(menu, "Show in its folder", lambda: self.navigate(folder_of(one.path), select=[one.path]), icon("folder"))
        menu.addSeparator()
        add(menu, "Take off this list", lambda: self.forget([card.path for card in cards]), icon("close"))
        if whole and one is not None and one.is_here:
            add(menu, "Delete Pod…", lambda: self.ctx.commands.delete([one.path]), icon("delete"))

    def _check(self, cards: List[Card]) -> None:
        for card in cards:
            self._size_again.add(folder_key(card.path))
            for folder in self._folders_in(card) if card.info is not None else []:
                self.folder_sizes.pop(folder, None)
        self._read(cards)

    # -- Pods that aren't listed ---------------------------------------------------------------------------------
    def _whole_computer(self) -> List[str]:
        """(Drives in /run/media are left out of the index of "/", with the rest of /run.)"""
        apart = [d.path for d in self.ctx.devices.devices if d.mounted and d.path.startswith("/run/media/")] if self.ctx.devices else []
        return self.ctx.search.indexes.computer_roots() + apart

    def _look_in_a_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Look for Pods in", home())
        if folder:
            self.look_for_pods([os.path.normpath(folder)])

    def look_for_pods(self, places: List[str]) -> None:
        self._stop_looking()
        token = self._looking = CancelToken()
        self.progress_label.setText("Looking for Pods…")
        self.progress_row.show()
        self.look_btn.setEnabled(False)
        post, last = self.ctx.dispatcher.post, [0.0]

        def progress(folder: str, count: int) -> None:
            if time.monotonic() - last[0] > 0.1:
                last[0] = time.monotonic()
                post(self._say_looking, token, folder, count)
        self.ctx.runner.submit(lambda: pod_finder.find_pods(places, self.ctx.search.indexes, token, progress), pool="search", token=token,
                               on_done=lambda found: self._found_pods(places, found), on_error=lambda exc: self._found_pods(places, [], exc))

    def _say_looking(self, token: CancelToken, folder: str, count: int) -> None:
        if token is self._looking:
            self.progress_label.set_path("Looking for Pods in ", folder, f"  ·  {plural(count, 'folder')}")

    def _stop_looking(self) -> None:
        if self._looking is not None:
            self._looking.cancel()
            self._looking = None
            self.progress_row.hide()
            self.look_btn.setEnabled(True)

    def _found_pods(self, places: List[str], found: List[str], exc: Optional[BaseException] = None) -> None:
        self._stop_looking()
        new = [path for path in found if not self.ctx.pods.is_pod(path)]
        where = "on this computer" if len(places) > 1 or places[0] == os.path.dirname(places[0]) else f"in {places[0]}"
        if exc is not None:
            self.ctx.commands.status(f"Pods couldn't be looked for: {reason(exc)}", "error")
        elif not new:
            dialogs.info(self, "Look for Pods", f"There are no other Pods {where}." if found or self._cards else f"There are no Pods {where}.")
        else:
            listed = "\n".join(new[:12]) + (f"\n… and {len(new) - 12:,} more" if len(new) > 12 else "")
            if dialogs.confirm(self, "Look for Pods", f"{plural(len(new), 'Pod')} {where} {'is' if len(new) == 1 else 'are'} not listed here "
                               f"yet:\n\n{listed}", "Add it" if len(new) == 1 else "Add them"):
                self.ctx.pods.add_all(new)
