"""
PlaceBar - a slim bar above the files for places with commands of their own: the trash (Restore, Empty...), a
tag (Take it off, Rename...), an archive (Add files, Extract) - and a folder of which only Git's changes are shown.

    bar = PlaceBar(parent)
    bar.show_for("trash", "What you delete waits here", [PlaceButton("Restore", fn, needs_selection=True), ...])
    bar.selection_changed(bool(selected))
    bar.hide()

The folder tab (ui/tab.py) shows it; what is on it comes from ``place_for(tab)`` below: one function a place.
"""
from __future__ import annotations

import os
from typing import Callable, List, NamedTuple, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton

from ..core.formatting import plural
from ..vfs.archive import is_archive_path, split_uri
from ..vfs.tagged import is_tag_path, name_in
from ..vfs.trash import ROOT as TRASH
from .elided_label import ElidedLabel
from .git_marks import changes_place


class PlaceButton(NamedTuple):
    label: str
    run: Callable[[], None]
    needs_selection: bool = False
    tip: str = ""


class Place(NamedTuple):
    kind: str
    text: str
    buttons: List[PlaceButton]


def place_for(tab) -> Optional[Place]:
    """The bar for the folder ``tab`` shows, or None: an ordinary folder."""
    c = tab.ctx.commands
    if tab.path == TRASH:
        return Place("trash", "What you delete waits here until you restore it or empty the trash.", [
            PlaceButton("Restore", lambda: c.restore_from_trash(), True, "Put the selected items back where they were"),
            PlaceButton("Restore to…", lambda: c.restore_to(), True, "Put the selected items into a folder you choose"),
            PlaceButton("Empty the trash…", c.empty_trash, False, "Delete everything in it for good")])
    if is_archive_path(tab.path):
        ops, archive = tab.ctx.archive_ops, split_uri(tab.path)[0]
        name, closed = os.path.basename(archive), tab.ctx.vfs.archive.why_closed(tab.path)
        return Place(f"archive {bool(closed)}", f"Inside {name}. " + (closed + "." if closed else "Drop or paste files here to put them into it."),
                     ([] if closed else [PlaceButton("Add files…", lambda: ops.choose_and_add(tab.path), False, f"Put files into {name}, in the folder shown")]) +
                     [PlaceButton("Extract…", lambda: ops.extract_dialog(split_uri(tab.path)[0]), False, "Unpack all of it to a folder")])
    if tab.changes_only:
        return changes_place(tab)
    tag = name_in(tab.path) if is_tag_path(tab.path) else ""
    if tag:
        return Place(f"tag {tag}", f"{plural(tab.ctx.tags.count(tag), 'item')} tagged “{tag}”, wherever they are.", [
            PlaceButton("Take the tag off", lambda: c.set_tag(None, tag, False), True, f"The selected items are no longer “{tag}”"),
            PlaceButton("Rename tag…", lambda: c.rename_tag(tag)),
            PlaceButton("Colour…", lambda: c.choose_tag_colour(tag)),
            PlaceButton("Delete tag…", lambda: c.delete_tag(tag))])
    return None


class PlaceBar(QFrame):
    def __init__(self, parent=None) -> None:
        super().__init__(parent, objectName="PlaceBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(12, 4, 8, 4)
        self._row.setSpacing(6)
        self.label = ElidedLabel("", self, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        self._row.addWidget(self.label, 1)
        self._buttons: List[tuple] = []
        self.kind = ""
        self.hide()

    def show_place(self, place: Optional[Place]) -> None:
        kind = place.kind if place else ""
        if kind != self.kind:
            for button, _needs in self._buttons:
                self._row.removeWidget(button)
                button.deleteLater()
            self._buttons, self.kind = [], kind
            for b in place.buttons if place else ():
                button = QPushButton(b.label, self)
                button.setToolTip(b.tip)
                button.clicked.connect(lambda _=False, run=b.run: run())
                button.setEnabled(not b.needs_selection)
                self._row.addWidget(button)
                self._buttons.append((button, b.needs_selection))
        if place:
            self.label.setText(place.text)
        self.setVisible(place is not None)

    def selection_changed(self, some: bool) -> None:
        for button, needs in self._buttons:
            if needs:
                button.setEnabled(some)

    def button(self, label: str) -> Optional[QPushButton]:
        return next((b for b, _n in self._buttons if b.text() == label), None)
