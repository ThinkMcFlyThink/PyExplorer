"""
ExtractDialog - where to extract, how to treat files that already exist, and a
PREVIEW of the destination folder as it will look afterwards.

    ┌ Extract project.zip ─────────────────────────────────────────────────┐
    │ 6 files, 3 folders, 1.2 MB · ZIP                                       │
    │ To       [/home/me/Downloads                          ] [Browse…]      │
    │          [✓] Into a new folder  [project            ]                  │
    │ Existing files [Ask each time ▾]        Password [•••] (when needed)    │
    │ ┌ Downloads after extracting ──────────────────────────────────────┐   │
    │ │ ▾ 📁 project        new folder · 6 files                          │   │
    │ │     📁 docs         new folder                                    │   │
    │ │     📄 readme.txt   new                               6 B         │   │
    │ │   📁 Music                                       (already here)   │   │
    │ └───────────────────────────────────────────────────────────────────┘   │
    │ ● new  ● existing folder, gets new items  ● replaces  ● renamed  ● skip  │
    │ Adds 3 folders and 6 files (1.2 MB) · needs 1.2 MB, 212 GB free          │
    │                                             [Cancel]  [Extract]         │
    └──────────────────────────────────────────────────────────────────────┘

The preview is the plan that extract() will carry out (services/archives.py),
so what it shows is what happens. Long lists are cut short ("… 120 more"):
the preview gives an idea of the result, it doesn't list every file.
"""
from __future__ import annotations

import os
import shutil
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from ..core.fileinfo import FileEntry
from ..core.formatting import human_size
from ..core.sorting import natural_key
from ..services import archives

MAX_CHILDREN = 40          # rows shown per folder in the preview
MAX_DEPTH = 3              # folder levels shown
MAX_EXISTING = 300         # items already in the destination that are listed

POLICY_LABELS = [(archives.ASK, "Ask me each time"), (archives.REPLACE, "Replace them"),
                 (archives.SKIP, "Skip them (keep what is there)"), (archives.RENAME, "Keep both (rename the new ones)")]
# status -> (words, palette colour)
STATUS = {
    archives.NEW: ("new", "ok"),
    archives.MERGE: ("existing folder", "accent"),
    archives.REPLACE: ("already exists: will be replaced", "ansi_yellow"),
    archives.SKIP: ("already exists: skipped", "fg_dim"),
    archives.RENAME: ("already exists: new one saved as “{name}”", "ansi_magenta"),
    archives.ASK: ("already exists: you'll be asked", "ansi_yellow"),
}
LEGEND = [(archives.NEW, "new"), (archives.MERGE, "existing folder"), (archives.REPLACE, "replaced / asked"),
          (archives.RENAME, "renamed"), (archives.SKIP, "skipped")]


class _Node:
    __slots__ = ("name", "is_dir", "item", "children", "size", "files", "statuses")

    def __init__(self, name: str, is_dir: bool) -> None:
        self.name = name
        self.is_dir = is_dir
        self.item: Optional[archives.PlanItem] = None
        self.children: Dict[str, "_Node"] = {}
        self.size = 0
        self.files = 0
        self.statuses: Dict[str, int] = {}


def build_tree(plan: archives.Plan) -> _Node:
    """The plan's items as a tree of folders (with totals, for the folder rows)."""
    root = _Node("", True)
    for item in plan.items:
        parts = item.rel.split("/")
        node = root
        for depth, part in enumerate(parts):
            last = depth == len(parts) - 1
            child = node.children.get(part)
            if child is None:
                child = node.children[part] = _Node(part, item.member.is_dir if last else True)
            if not item.member.is_dir:
                node.size += item.member.size
                node.files += 1
                node.statuses[item.status] = node.statuses.get(item.status, 0) + 1
            node = child
        node.item = item
        if not item.member.is_dir:
            node.size = item.member.size
    return root


def _clashes(node: _Node) -> int:
    """Items in (or being) ``node`` that already exist on disk."""
    if node.item is not None and not node.is_dir:
        return 1 if node.item.exists else 0
    return sum(node.statuses.get(s, 0) for s in (archives.REPLACE, archives.SKIP, archives.RENAME, archives.ASK))


class ExtractDialog(QDialog):
    accepted_plan = Signal(object, str)          # (archives.Plan, password)

    def __init__(self, ctx, path: str, roots: Optional[List[str]], base: str, dest: str, parent=None) -> None:
        super().__init__(parent or ctx.main)
        self.ctx = ctx
        self.path = path
        self.roots = roots
        self.base = base
        self.index: Optional[archives.Index] = None
        self.plan: Optional[archives.Plan] = None
        self._generation = 0
        self._existing: List[FileEntry] = []
        self.setWindowTitle(f"Extract {os.path.basename(path)}")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(720, 640)

        layout = QVBoxLayout(self)
        self.about = QLabel("Reading the archive…", self, objectName="Dim")
        layout.addWidget(self.about)
        form = QGridLayout()
        form.setHorizontalSpacing(8)
        form.addWidget(QLabel("To", self), 0, 0)
        self.dest_edit = QLineEdit(dest, self)
        self.dest_edit.textChanged.connect(self._schedule)
        form.addWidget(self.dest_edit, 0, 1)
        browse = QPushButton("Browse…", self)
        browse.clicked.connect(self._browse)
        form.addWidget(browse, 0, 2)
        sub = QHBoxLayout()
        self.into_check = QCheckBox("Into a new folder", self)
        self.into_check.toggled.connect(self._schedule)
        self.into_name = QLineEdit(archives.stem(os.path.basename(path)), self)
        self.into_name.textChanged.connect(self._schedule)
        self.into_check.toggled.connect(self.into_name.setEnabled)
        sub.addWidget(self.into_check)
        sub.addWidget(self.into_name, 1)
        form.addLayout(sub, 1, 1)
        form.addWidget(QLabel("Files that exist", self), 2, 0)
        self.policy = QComboBox(self)
        for value, label in POLICY_LABELS:
            self.policy.addItem(label, value)
        default = ctx.settings.get("archives.conflicts", archives.ASK)
        self.policy.setCurrentIndex(max(0, self.policy.findData(default)))
        self.policy.currentIndexChanged.connect(self._schedule)
        form.addWidget(self.policy, 2, 1)
        self.password_label = QLabel("Password", self)
        self.password = QLineEdit(self)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("needed for the encrypted files")
        form.addWidget(self.password_label, 3, 0)
        form.addWidget(self.password, 3, 1)
        self.password_label.hide()
        self.password.hide()
        layout.addLayout(form)

        self.preview_title = QLabel("", self)
        bold = QFont(self.preview_title.font())
        bold.setBold(True)
        self.preview_title.setFont(bold)
        layout.addWidget(self.preview_title)
        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Name", "Size", "What happens"])
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self.tree.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.tree.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(0, 300)
        self.tree.setColumnWidth(1, 80)
        layout.addWidget(self.tree, 1)
        self.legend = QLabel(self)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.legend)
        self.summary = QLabel("", self)
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.extract_btn = buttons.addButton("Extract", QDialogButtonBox.ButtonRole.AcceptRole)
        self.extract_btn.setDefault(True)
        self.extract_btn.setEnabled(False)
        buttons.accepted.connect(self._go)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._timer = QTimer(self, singleShot=True, interval=180, timeout=self._compute)
        self._draw_legend()
        ctx.runner.submit(lambda: archives.read_index(path), pool="misc", on_done=self._on_index,
                          on_error=self._on_index_error)

    # -- inputs -------------------------------------------------------------------------
    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Extract to", self.dest_edit.text())
        if folder:
            self.dest_edit.setText(folder)

    def destination(self) -> str:
        """Where the items go (the chosen folder, plus the new folder if that box is ticked)."""
        dest = os.path.expanduser(self.dest_edit.text().strip())
        name = self.into_name.text().strip().strip("/\\")
        if self.into_check.isChecked() and name:
            dest = os.path.join(dest, name)
        return dest

    def _schedule(self, *_) -> None:
        self._generation += 1
        self.extract_btn.setEnabled(False)
        if self.index is not None:
            self._timer.start()

    # -- reading ------------------------------------------------------------------------
    def _on_index(self, index: archives.Index) -> None:
        self.index = index
        from .archive_ops import ArchiveOps
        if self.roots is None:
            self.about.setText(ArchiveOps.describe(index))
            tops = index.list(self.base)
            self.into_check.setChecked(len(tops) != 1)          # several items: keep them together
        else:
            where = f" from {self.base}" if self.base else ""
            self.about.setText(f"{len(self.roots):,} selected item{'s' if len(self.roots) != 1 else ''}{where}")
            self.into_check.setChecked(False)
        self.into_name.setEnabled(self.into_check.isChecked())
        if index.encrypted:
            self.password_label.show()
            self.password.show()
        self._schedule()

    def _on_index_error(self, exc) -> None:
        self.about.setText(f"Can't read this archive: {exc}")
        self.about.setStyleSheet(f"color: {self.ctx.theme.palette.get('error', '#d33')};")

    def _compute(self) -> None:
        generation = self._generation
        dest_root = os.path.expanduser(self.dest_edit.text().strip())
        final = self.destination()
        policy = self.policy.currentData()
        index, roots, base = self.index, self.roots, self.base

        def work():
            plan = archives.plan_extract(index, final, roots, base, policy)
            existing = []
            if os.path.isdir(dest_root):
                with os.scandir(dest_root) as it:
                    for n, d in enumerate(it):
                        if n >= MAX_EXISTING * 4:
                            break
                        try:
                            is_dir = d.is_dir()
                        except OSError:
                            is_dir = False
                        existing.append(FileEntry(d.name, d.path, dest_root, is_dir))
            free = None
            probe = dest_root
            while probe and not os.path.isdir(probe):
                probe = os.path.dirname(probe) if os.path.dirname(probe) != probe else ""
            if probe:
                try:
                    free = shutil.disk_usage(probe).free
                except OSError:
                    pass
            return plan, existing, free

        self.ctx.runner.submit(work, pool="misc",
                               on_done=lambda result: self._show(generation, dest_root, final, *result),
                               on_error=lambda exc: self.summary.setText(str(exc)))

    # -- the preview ------------------------------------------------------------------------
    def _show(self, generation: int, dest_root: str, final: str, plan: archives.Plan,
              existing: List[FileEntry], free: Optional[int]) -> None:
        if generation != self._generation:
            return                                    # the options changed meanwhile: a newer one comes
        self.plan = plan
        pal = self.ctx.theme.palette
        tree = self.tree
        tree.clear()
        name = os.path.basename(dest_root.rstrip("/\\")) or dest_root
        self.preview_title.setText(f"“{name}” after extracting" if os.path.isdir(dest_root)
                                   else f"“{name}” (a new folder) after extracting")
        root = build_tree(plan)
        if os.path.normpath(final) != os.path.normpath(dest_root):
            wrapper = _Node(os.path.basename(final), True)
            wrapper.children = root.children
            wrapper.size, wrapper.files, wrapper.statuses = root.size, root.files, root.statuses
            wrapper.item = archives.PlanItem(archives.Member(wrapper.name, True), wrapper.name,
                                             archives.MERGE if os.path.isdir(final) else archives.NEW)
            top = _Node("", True)
            top.children = {wrapper.name: wrapper}
            root = top
        planned = set(root.children)
        rows = [(n, None) for n in root.children.values()]
        rows += [(None, e) for e in existing if e.name not in planned][:MAX_EXISTING]
        rows.sort(key=lambda r: (not (r[0].is_dir if r[0] is not None else r[1].is_dir),
                                 natural_key(r[0].name if r[0] is not None else r[1].name)))
        for node, entry in rows:
            if node is not None:
                self._add_node(tree.invisibleRootItem(), node, 1, pal)
            else:
                item = QTreeWidgetItem(tree, [entry.name, "", "already here"])
                item.setIcon(0, self.ctx.icons.folder_for(entry.path) if entry.is_dir else self.ctx.icons.file(entry))
                dim = QBrush(QColor(pal.get("fg_dim", "#888")))
                for col in range(3):
                    item.setForeground(col, dim)
        hidden = len([e for e in existing if e.name not in planned]) - MAX_EXISTING
        if hidden > 0:
            more = QTreeWidgetItem(tree, [f"… {hidden:,} more already here", "", ""])
            more.setForeground(0, QBrush(QColor(pal.get("fg_dim", "#888"))))
        self._summarize(plan, free, os.path.isdir(dest_root))
        self.extract_btn.setEnabled(bool(plan.items))

    def _add_node(self, parent: QTreeWidgetItem, node: _Node, depth: int, pal: dict) -> None:
        item = QTreeWidgetItem(parent)
        status = node.item.status if node.item is not None else archives.MERGE
        shown_name = node.name
        if node.item is not None and status == archives.RENAME:
            shown_name = node.item.rel.rsplit("/", 1)[-1]
        item.setText(0, shown_name)
        path = os.path.join(self.plan.dest, *node.item.rel.split("/")) if node.item is not None else node.name
        if node.is_dir:
            item.setIcon(0, self.ctx.icons.folder())
            files = f"{node.files:,} file{'s' if node.files != 1 else ''}"
            clashes = sum(node.statuses.get(s, 0) for s in (archives.REPLACE, archives.SKIP, archives.RENAME,
                                                             archives.ASK))
            if status == archives.NEW:
                text = f"new folder · {files}" if node.files else "new folder"
            else:
                text = f"existing folder · {files} go in" if node.files else "existing folder"
            if clashes:
                text += f" ({clashes:,} already there)"
            item.setText(2, text)
            item.setText(1, human_size(node.size) if node.size else "")
        else:
            item.setIcon(0, self.ctx.icons.file(FileEntry(shown_name, path, "", False)))
            item.setText(1, human_size(node.size))
            words = STATUS[status][0].format(name=shown_name)
            item.setText(2, words if status != archives.NEW else "new")
        colour = QBrush(QColor(pal.get(STATUS[status][1], "#888")))
        item.setForeground(2, colour)
        if status in (archives.NEW, archives.RENAME):
            item.setForeground(0, colour)
        if status == archives.SKIP:
            font = QFont(item.font(0))
            font.setStrikeOut(True)
            item.setFont(0, font)
        if not node.is_dir or not node.children:
            return
        if depth >= MAX_DEPTH:
            inside = QTreeWidgetItem(item, [f"… {len(node.children):,} items inside", "", ""])
            inside.setForeground(0, QBrush(QColor(pal.get("fg_dim", "#888"))))
            return
        children = sorted(node.children.values(), key=lambda n: (not n.is_dir, natural_key(n.name)))
        shown = [c for i, c in enumerate(children) if i < MAX_CHILDREN or _clashes(c)][:MAX_CHILDREN * 2]
        for child in shown:
            self._add_node(item, child, depth + 1, pal)
        if len(children) > len(shown):
            more = QTreeWidgetItem(item, [f"… {len(children) - len(shown):,} more", "", ""])
            more.setForeground(0, QBrush(QColor(pal.get("fg_dim", "#888"))))
        item.setExpanded(depth < 2 or _clashes(node) > 0)       # conflicts are never folded away

    def _draw_legend(self) -> None:
        pal = self.ctx.theme.palette
        parts = [f"<span style='color:{pal.get(STATUS[s][1], '#888')}'>●</span>&nbsp;{label}" for s, label in LEGEND]
        self.legend.setText("&nbsp;&nbsp;&nbsp;".join(parts))

    def _summarize(self, plan: archives.Plan, free: Optional[int], dest_exists: bool) -> None:
        pal = self.ctx.theme.palette
        folders = plan.count(archives.NEW, dirs=True)
        files = sum(1 for i in plan.items if not i.member.is_dir and i.status != archives.SKIP)
        text = f"Adds {folders:,} folder{'s' if folders != 1 else ''} and {files:,} file{'s' if files != 1 else ''}"
        text += f" ({human_size(plan.bytes_to_write)})"
        if plan.conflicts:
            one = plan.conflicts == 1
            what = {archives.ASK: "you'll be asked" + (" about it" if one else " about each"),
                    archives.REPLACE: "it will be replaced" if one else "they will be replaced",
                    archives.SKIP: "it is skipped" if one else "they are skipped",
                    archives.RENAME: "the new one gets another name" if one else "the new ones get other names"
                    }[plan.policy]
            text += (f" · <span style='color:{pal.get('ansi_yellow', '#c90')}'>{plan.conflicts:,} "
                     f"already exist{'s' if plan.conflicts == 1 else ''}: {what}</span>")
        if not dest_exists:
            text += " · the folder will be created"
        if free is not None:
            need = plan.bytes_to_write
            colour = pal.get("error", "#d33") if need > free else pal.get("fg_dim", "#888")
            text += f" · <span style='color:{colour}'>needs {human_size(need)}, {human_size(free)} free</span>"
        self.summary.setText(text)

    def _go(self) -> None:
        if self.plan is None or os.path.normpath(self.plan.dest) != os.path.normpath(self.destination()):
            return
        self.ctx.settings.set("archives.conflicts", self.policy.currentData())
        self.accepted_plan.emit(self.plan, self.password.text())
        self.accept()
