"""The Tags page's list: every tag with its colour and how many items have it. Double-click renames one, a click on
its colour changes that, dragging changes the order (in menus and the sidebar)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from ...core.events import Topics
from ...core.formatting import plural

NAME = Qt.ItemDataRole.UserRole


class TagsPage(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(QLabel("YOUR TAGS", self, objectName="SettingGroup"))
        self.list = QListWidget(self, objectName="SettingsList")
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.itemDoubleClicked.connect(lambda _i: self._rename())
        self.list.currentItemChanged.connect(lambda *_: self._update())
        self.list.model().rowsMoved.connect(lambda *_: self._moved())
        layout.addWidget(self.list)
        row = QHBoxLayout()
        commands = ctx.commands
        self.buttons = {}
        for key, label, run in (("new", "New tag…", lambda: commands.new_tag()), ("rename", "Rename…", self._rename),
                                ("colour", "Colour…", lambda: commands.choose_tag_colour(self._name())),
                                ("show", "Show its files", lambda: commands.open_tag(self._name())),
                                ("delete", "Delete…", lambda: commands.delete_tag(self._name()))):
            b = self.buttons[key] = QPushButton(label, self)
            b.clicked.connect(lambda _=False, run=run: run())
            row.addWidget(b)
        row.addStretch(1)
        self.find_btn = QPushButton("Find tagged files…", self)
        self.find_btn.setToolTip("Look through a folder for files that other programs (Dolphin, Finder) gave tags")
        self.find_btn.clicked.connect(lambda: commands.find_tags_in())
        row.addWidget(self.find_btn)
        layout.addLayout(row)
        unsub = ctx.bus.subscribe(Topics.TAGS_CHANGED, lambda **_: self.refresh())
        self.destroyed.connect(lambda *_: unsub())
        self._filling = False
        self.refresh()

    def _name(self) -> str:
        item = self.list.currentItem()
        return item.data(NAME) if item is not None else ""

    def refresh(self) -> None:
        if self._filling:
            return
        now, self._filling = self._name(), True
        tags = self.ctx.tags
        self.list.clear()
        for tag in tags.all():
            count = tags.count(tag.name)
            item = QListWidgetItem(self.ctx.icons.tag(tag.colour), f"{tag.name}   ({plural(count, 'item')})" if count else tag.name)
            item.setData(NAME, tag.name)
            self.list.addItem(item)
            if tag.name == now:
                self.list.setCurrentItem(item)
        height = self.list.sizeHintForRow(0) if self.list.count() else 24
        self.list.setFixedHeight(max(3, min(12, self.list.count())) * height + 12)
        self._filling = False
        self._update()

    def _update(self) -> None:
        for key in ("rename", "colour", "show", "delete"):
            self.buttons[key].setEnabled(bool(self._name()))

    def _rename(self) -> None:
        if self._name():
            self.ctx.commands.rename_tag(self._name())

    def _moved(self) -> None:
        self.ctx.tags.arrange([self.list.item(i).data(NAME) for i in range(self.list.count())])

    def on_theme(self) -> None:
        self.refresh()

    def filter(self, query: str) -> bool:
        return not query or query.lower() in "tags colours rename delete " + " ".join(t.name.lower() for t in self.ctx.tags.all())

