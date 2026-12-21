"""
PropertiesDialog - what an item is, and who may do what with it (Alt+Return, or the right-click menu).

    General        name, kind, place, size (folders are added up in the background), dates, checksum
    Permissions    Linux, macOS, SFTP servers: the owner, the group and the bits (PosixPage)
                   Windows: the attributes, the owner and the rules (WindowsPage)

Both pages work for several items at once: what differs between them shows as "some", and only what you touch is
changed. Nothing happens before Apply; what was changed is in the History, where it can be put back. The work is
done by services/permissions.py.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import cloud
from ..core.events import Topics
from ..core.formatting import human_size, human_time, plural
from ..core.paths import outermost
from ..core.platform_info import IS_WINDOWS
from ..core.tasks import CancelToken
from ..services import permissions as perm
from . import dialogs
from .columns import manage_columns
from .elided_label import ElidedLabel, PathLabel, WrapLabel

READ_AT_MOST = 2000                      # of a big selection, as many are looked at to fill the boxes


class PropertiesDialog(QDialog):
    def __init__(self, parent, ctx, entries, page: str = "") -> None:
        super().__init__(parent.window() if parent is not None else None)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.ctx = ctx
        self.token = CancelToken()
        title = entries[0].name if len(entries) == 1 else f"{len(entries)} items"
        self.setWindowTitle(f"Properties — {title}")
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        icon = QLabel(self)
        icon.setPixmap(ctx.icons.for_entry(entries[0]).pixmap(40, 40))
        name = ElidedLabel(title, self)
        font = name.font()
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.1)
        name.setFont(font)
        head.addWidget(icon)
        head.addSpacing(8)
        head.addWidget(name, 1)
        layout.addLayout(head)
        self.tabs = QTabWidget(self)
        layout.addWidget(self.tabs, 1)
        self.general = GeneralPage(ctx, entries, self.token, self)
        self.tabs.addTab(self.general, "General")
        self.access: Optional[_AccessPage] = access_page(ctx, entries, self.token, self)
        if self.access is not None:
            self.tabs.addTab(self.access, "Permissions")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close | QDialogButtonBox.StandardButton.Apply, self)
        self.apply_btn = self.buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_btn.setEnabled(False)
        self.apply_btn.setVisible(self.access is not None)
        self.buttons.rejected.connect(self.close)
        if self.access is not None:
            self.apply_btn.clicked.connect(self.access.apply)
            self.access.changed.connect(self.apply_btn.setEnabled)
        layout.addWidget(self.buttons)
        self.resize(560, max(460, self.sizeHint().height()))
        if page == "permissions" and self.access is not None:
            self.tabs.setCurrentWidget(self.access)

    def closeEvent(self, event) -> None:
        self.token.cancel()
        super().closeEvent(event)


# ======================================================================
class GeneralPage(QWidget):
    """Folder sizes and checksums are worked out in the background."""

    def __init__(self, ctx, entries, token: CancelToken, parent=None) -> None:
        super().__init__(parent)
        self.ctx, self.token = ctx, token
        layout = QVBoxLayout(self)
        self.grid = QGridLayout()
        self.grid.setColumnStretch(1, 1)
        self.grid.setHorizontalSpacing(12)
        layout.addLayout(self.grid)
        self.rows = 0
        self.hash_label: Optional[WrapLabel] = None
        self.cloud_only = False
        if len(entries) == 1:
            self._one(entries[0], layout)
        else:
            self._row("Items", f"{len(entries):,}")
            self.size_label = self._row("Total size", "calculating…")
        layout.addStretch(1)
        self._add_up(entries)

    def _one(self, e, layout) -> None:
        self._row("Name", e.name)
        self._row("Type", e.type_label + (" (link)" if e.is_link else ""))
        extra = e.extra or {}
        if "deleted" in extra:                                # (in the trash)
            self._row("Was in", extra.get("origin") or "not known", PathLabel)
            self._row("Deleted", human_time(extra["deleted"]))
        else:
            self._row("Location", e.parent or "", PathLabel)
        if e.is_link and extra.get("link_target"):
            self._row("Link to", extra["link_target"], PathLabel)
        names = self.ctx.tags.of(e.path) if self.ctx.tags is not None else ()
        if names:
            self._row("Tags", ", ".join(names))
        self.size_label = self._row("Size", "calculating…" if e.is_dir else f"{human_size(e.size)} ({e.size:,} bytes)")
        self._row("Modified", human_time(e.mtime))
        root = self.ctx.cloud.find(e.path)
        state = cloud.effective_state(e.cloud, root is not None, root.reports_local if root else False)
        if state != cloud.NONE:
            self._row("Cloud", f"{root.label if root else 'Cloud'} — {cloud.LABELS[state].lower()}")
        self.cloud_only = state == cloud.ONLINE
        path = self.ctx.vfs.resolve(e.path).real_path(e.path)
        if not path:
            return
        try:
            st = os.stat(path)
            self._row("Accessed", human_time(st.st_atime))
            self._row("Created" if IS_WINDOWS else "Changed", human_time(st.st_ctime))
        except OSError:
            return
        if not e.is_dir:
            self.hash_label = WrapLabel("", self)
            self.hash_label.setMinimumHeight(self.hash_label.fontMetrics().lineSpacing() * 2)     # (its place, from the start)
            self._row("SHA-256", "", self.hash_label)
            button = QPushButton("Calculate checksum", self)
            button.clicked.connect(lambda: self._checksum(path))
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)

    def _row(self, label: str, value: str, widget=ElidedLabel):
        shown = widget if isinstance(widget, QWidget) else widget(value, self)
        self.grid.addWidget(QLabel(label + ":", self, objectName="Dim"), self.rows, 0, Qt.AlignmentFlag.AlignTop)
        self.grid.addWidget(shown, self.rows, 1)
        self.rows += 1
        return shown

    def _add_up(self, entries) -> None:
        from ..services.walker import folder_size
        counted = set(outermost(e.path for e in entries))         # (a file in a selected folder: counted once)
        entries = [e for e in entries if e.path in counted]
        dirs = [e for e in entries if e.is_dir]
        file_bytes = sum(e.size for e in entries if not e.is_dir)
        if not dirs:
            if len(entries) > 1:
                self.size_label.setText(f"{human_size(file_bytes)} ({file_bytes:,} bytes)")
            return
        post = self.ctx.dispatcher.post
        last = [0.0]

        def progress(total, files, folders) -> None:          # worker thread
            if time.monotonic() - last[0] > 0.2:
                last[0] = time.monotonic()
                post(self._show_size, total + file_bytes, files, folders, False)

        def work():
            totals = [0, 0, 0]
            for d in dirs:
                b, f, fo = folder_size(self.ctx.vfs.resolve(d.path), d.path, self.token, progress)
                totals = [totals[0] + b, totals[1] + f, totals[2] + fo]
            return totals

        self.ctx.runner.submit(work, pool="misc", token=self.token,
                               on_done=lambda t: self._show_size(t[0] + file_bytes, t[1], t[2], True))

    def _show_size(self, total: int, files: int, folders: int, final: bool) -> None:
        if not self.token.cancelled:
            suffix = "" if final else " …"
            self.size_label.setText(f"{human_size(total)} ({total:,} bytes) — {files:,} files, {folders:,} folders{suffix}")

    def _checksum(self, path: str) -> None:
        from ..services.hashing import sha256_file
        if self.cloud_only and not dialogs.confirm(
                self, "Download file?", "This file is only in the cloud. Calculating its checksum will "
                "download it to this device first.", "Download && calculate"):
            return
        self.hash_label.setText("calculating…")
        # Hashing is CPU work: run it in a separate PROCESS so the UI never stutters.
        self.ctx.runner.submit(sha256_file, path, pool="process", token=self.token,
                               on_done=self.hash_label.setText, on_error=lambda e: self.hash_label.setText(str(e)))


# ======================================================================
def access_page(ctx, entries, token, parent) -> "Optional[_AccessPage]":
    """The Permissions page for these items, or None where there is nothing to show (a drive, an archive, FTP)."""
    if any(e.extra and e.extra.get("kind") for e in entries):
        return None
    paths = [e.path for e in entries]
    try:
        systems = {id(ctx.vfs.resolve(p)): ctx.vfs.resolve(p) for p in paths}
    except OSError:
        return None
    if len(systems) != 1:
        return None
    fs = next(iter(systems.values()))
    if fs.is_local and IS_WINDOWS:
        return WindowsPage(ctx, fs, entries, token, parent)
    return PosixPage(ctx, fs, entries, token, parent) if fs.has_access else None


class _AccessPage(QWidget):
    changed = Signal(bool)                       # something to apply?

    def __init__(self, ctx, fs, entries, token: CancelToken, parent=None) -> None:
        super().__init__(parent)
        self.ctx, self.fs, self.entries, self.token = ctx, fs, entries, token
        self.paths = [e.path for e in entries]
        self.folders = [e.path for e in entries if e.is_dir]
        self.layout_ = QVBoxLayout(self)
        self.layout_.setSpacing(8)
        self._filling = False
        self.build()
        self.inside = QCheckBox("Also for everything in the folder" if len(self.folders) == 1 else
                                "Also for everything in the folders", self)
        self.inside.setToolTip(self.INSIDE_TIP)
        self.inside.setVisible(bool(self.folders))
        self.inside.toggled.connect(lambda *_: self.touched())
        self.layout_.addWidget(self.inside)
        self.note = WrapLabel("", self, objectName="Dim")
        self.layout_.addWidget(self.note)
        self.layout_.addStretch(1)
        self.setEnabled(False)
        self.read()

    INSIDE_TIP = ""

    def build(self) -> None:
        raise NotImplementedError

    def read(self) -> None:
        raise NotImplementedError

    def has_changes(self) -> bool:
        raise NotImplementedError

    def apply(self) -> None:
        raise NotImplementedError

    def touched(self) -> None:
        if not self._filling:
            self.changed.emit(self.isEnabled() and self.has_changes())

    def failed(self, exc: BaseException) -> None:
        self.setEnabled(False)
        self.note.setEnabled(True)
        self.note.setText(f"The permissions can't be read: {getattr(exc, 'strerror', None) or exc}")

    def busy(self, on: bool) -> None:
        self.setEnabled(not on)
        self.changed.emit(False)

    def finished(self, count: int, errors: List[str]) -> None:
        """Everything shows itself anew: the folder, the Info panel, this page."""
        parents = {self.fs.parent(p) for p in self.paths}
        self.ctx.bus.publish(Topics.FS_CHANGED, paths=sorted(p for p in parents if p))
        if errors:
            dialogs.show_errors(self, "Some permissions could not be changed", errors)
        elif count:
            self.ctx.commands.status(f"Changed the permissions of {plural(count, 'item')}")
        self.read()


class PosixPage(_AccessPage):
    INSIDE_TIP = ("Folders in it get the same. Files in it do too, but “run” is only given to files that can be\n"
                  "run already (programs, scripts), and links are left alone.")
    ROWS = (("Owner", 6), ("Group", 3), ("Everybody else", 0))

    def build(self) -> None:
        local = self.fs.is_local
        names = QGridLayout()
        names.setColumnStretch(1, 1)
        names.setHorizontalSpacing(12)
        self.owner, self.group = self._names(perm.users() if local else []), self._names(perm.groups() if local else [])
        for row, (label, box) in enumerate((("Owner", self.owner), ("Group", self.group))):
            names.addWidget(QLabel(label, self), row, 0)
            names.addWidget(box, row, 1)
        self.layout_.addLayout(names)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        run = "Open" if len(self.folders) == len(self.paths) else "Run" if not self.folders else "Run, open"
        for column, (title, tip) in enumerate((
                ("Read", "See what is in it"), ("Write", "Change it. For a folder: add, rename and delete things in it"),
                (run, "For a file: start it as a program. For a folder: go into it")), start=1):
            head = QLabel(title, self, objectName="UtilitySection")
            head.setToolTip(tip)
            grid.addWidget(head, 0, column, Qt.AlignmentFlag.AlignHCenter)
        self.boxes: Dict[int, QCheckBox] = {}
        for row, (who, shift) in enumerate(self.ROWS, start=1):
            grid.addWidget(QLabel(who, self), row, 0)
            for column, bit in enumerate((4, 2, 1), start=1):
                self.boxes[bit << shift] = self._box("")
                grid.addWidget(self.boxes[bit << shift], row, column, Qt.AlignmentFlag.AlignHCenter)
        grid.setColumnStretch(4, 1)
        self.layout_.addLayout(grid)
        for bit, label, tip, for_folders in (
                (0o4000, "Runs as its owner", "Whoever starts this program has its owner's rights while it runs (setuid)", False),
                (0o2000, "Runs as its group" if not self.folders else "New items get the folder's group",
                 "setgid: for a program, its group's rights while it runs; for a folder, what is made in it belongs to its group", None),
                (0o1000, "Only owners may delete or rename what is in it", "The “sticky” bit, as on the system's /tmp", True)):
            box = self._box(label)
            box.setToolTip(tip)
            box.setVisible(for_folders is None or for_folders == bool(self.folders) or
                           0 < len(self.folders) < len(self.paths))
            self.boxes[bit] = box
            self.layout_.addWidget(box)
        line = QHBoxLayout()
        line.addWidget(QLabel("As a number", self))
        self.number = QLineEdit(self)
        self.number.setMaxLength(4)
        self.number.setFixedWidth(self.number.fontMetrics().horizontalAdvance("0000") + 28)
        self.number.setToolTip("Type one to set the boxes: 644, 755, 600…")
        self.number.textEdited.connect(self._number_typed)
        line.addWidget(self.number)
        self.letters = ElidedLabel("", self, objectName="Dim")
        line.addWidget(self.letters, 1)
        self.layout_.addLayout(line)
        self.rules = WrapLabel("", self)
        self.rules.hide()
        self.layout_.addWidget(self.rules)
        self.was: Dict[int, Qt.CheckState] = {}
        self.was_names: Tuple[str, str] = ("", "")

    def _box(self, label: str) -> QCheckBox:
        box = QCheckBox(label, self)
        box.stateChanged.connect(lambda *_: self._box_changed())
        return box

    def _names(self, known: List[tuple]) -> QComboBox:
        box = QComboBox(self)
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box.addItems([name for name, _number in known])
        box.editTextChanged.connect(lambda *_: self.touched())
        return box

    # -- showing ---------------------------------------------------------------------------
    def read(self) -> None:
        paths, fs = self.paths[:READ_AT_MOST], self.fs
        self.ctx.runner.submit(lambda: [perm.read(fs, p) for p in paths], pool="misc", token=self.token,
                               on_done=self.show_access, on_error=self.failed)

    def show_access(self, found: List[perm.Access]) -> None:
        if not found:
            return
        self._filling = True
        self.found = found
        for bit, box in self.boxes.items():
            having = sum(1 for a in found if a.mode & bit)
            state = Qt.CheckState.Checked if having == len(found) else Qt.CheckState.PartiallyChecked if having else \
                Qt.CheckState.Unchecked
            box.setTristate(state == Qt.CheckState.PartiallyChecked)
            box.setCheckState(state)
            self.was[bit] = state
        owners, group_names = {a.owner for a in found}, {a.group for a in found}
        self.was_names = (owners.pop() if len(owners) == 1 else "", group_names.pop() if len(group_names) == 1 else "")
        for box, name in zip((self.owner, self.group), self.was_names):
            box.setEditText(name)
            box.lineEdit().setPlaceholderText("" if name else "different ones")
        self.inside.setChecked(False)
        rules = list(dict.fromkeys(r for a in found for r in a.rules))
        self.rules.setText("Further rules (ACL): " + "; ".join(rules) if rules else "")
        self.rules.setVisible(bool(rules))
        theirs = [a for a in found if not a.yours]
        self.note.setText(f"{'It belongs' if len(found) == 1 else 'Some of them belong'} to {theirs[0].owner}: changing that "
                          "needs the administrator's password." if theirs and self.fs.is_local else
                          "These are the permissions of what the link leads to." if len(found) == 1 and found[0].is_link else "")
        self._filling = False
        self.setEnabled(True)
        self._show_number()
        self.touched()

    def _wanted(self) -> Tuple[int, int, bool]:
        """(bits on, bits off, all boxes clear-cut?)"""
        on = sum(bit for bit, box in self.boxes.items() if box.checkState() == Qt.CheckState.Checked)
        mixed = [bit for bit, box in self.boxes.items() if box.checkState() == Qt.CheckState.PartiallyChecked]
        return on, 0o7777 & ~on & ~sum(mixed), not mixed

    def _show_number(self) -> None:
        on, _off, clear = self._wanted()
        self.number.setText(f"{on:03o}" if clear else "")
        self.letters.setText(perm.Access(on, is_dir=bool(self.folders)).text if clear else "different in some of them")

    def _box_changed(self) -> None:
        if self._filling:
            return
        self._show_number()
        self.touched()

    def _number_typed(self, text: str) -> None:
        if len(text) < 3 or any(c not in "01234567" for c in text):
            return
        self._filling = True
        for bit, box in self.boxes.items():
            box.setTristate(False)
            box.setChecked(bool(int(text, 8) & bit))
        self._filling = False
        on = self._wanted()[0]
        self.letters.setText(perm.Access(on, is_dir=bool(self.folders)).text)
        self.touched()

    # -- changing --------------------------------------------------------------------------
    def change(self) -> perm.Change:
        """What differs from what was there. ValueError: nobody is called that."""
        on = off = 0
        for bit, box in self.boxes.items():
            state = box.checkState()
            if state == Qt.CheckState.PartiallyChecked or (state == self.was.get(bit) and not self.inside.isChecked()):
                continue
            if state == Qt.CheckState.Checked:
                on |= bit
            elif state != self.was.get(bit) or not bit & perm.SPECIAL:
                off |= bit
        uid = gid = -1
        owner, group = self.owner.currentText().strip(), self.group.currentText().strip()
        if owner and (owner != self.was_names[0]):
            uid = perm.user_id(owner)
        if group and (group != self.was_names[1]):
            gid = perm.group_id(group)
        return perm.Change(on, off, uid, gid, self.inside.isChecked())

    def has_changes(self) -> bool:
        try:
            return not self.change().empty
        except ValueError:
            return True                                        # (Apply says what is wrong)

    def apply(self) -> None:
        try:
            change = self.change()
        except ValueError as exc:
            dialogs.show_errors(self, "Permissions", [str(exc)])
            return
        if change.empty:
            return
        ctx, fs, paths = self.ctx, self.fs, self.paths
        job = ctx.jobs.start(f"Changing the permissions of {plural(len(paths), 'item')}")
        self.busy(True)

        def work() -> perm.Result:
            try:
                return perm.carry_out(fs, paths, change, job.token, lambda n, name: ctx.jobs.update(job, None, f"{name} ({n:,})"))
            finally:
                ctx.jobs.finish(job)

        def done(result: perm.Result) -> None:
            if result.before:
                ctx.history.record("access", [{"src": p, "dst": p, "dir": d, "access": [mode, uid, gid]}
                                              for p, d, mode, uid, gid in result.before])
            if result.refused and fs.is_local and perm.can_ask_admin() and dialogs.confirm(
                    self, "Administrator", "Not all of it is yours to change. Change it with the administrator's rights?\n\n"
                    "The system will ask for the password.", "Continue"):
                self._as_admin(paths, change)
                return
            self.finished(len(result.before), result.errors)
        ctx.runner.submit(work, pool="ops", on_done=done, on_error=lambda exc: self.finished(0, [str(exc)]))

    def _as_admin(self, paths: List[str], change: perm.Change) -> None:
        self.ctx.runner.submit(lambda: perm.run_as_admin(perm.as_admin(paths, change)), pool="ops",
                               on_done=lambda _r: self.finished(len(paths), []), on_error=lambda exc: self.finished(0, [str(exc)]))


# ======================================================================
class WindowsPage(_AccessPage):
    INSIDE_TIP = "The attributes and the owner. (Rules are handed on to what is in a folder by Windows itself.)"
    ATTRIBUTES = ((perm.READ_ONLY, "Read-only"), (perm.HIDDEN, "Hidden"), (perm.ARCHIVE, "To be backed up (archive)"),
                  (perm.SYSTEM, "System file"), (perm.NOT_INDEXED, "Not in Windows' search index"))
    USUAL = ("Users", "Administrators", "Everyone", "Authenticated Users")

    def build(self) -> None:
        row = QGridLayout()
        self.boxes: Dict[int, QCheckBox] = {}
        for n, (bit, label) in enumerate(self.ATTRIBUTES):
            box = self.boxes[bit] = QCheckBox(label, self)
            box.stateChanged.connect(lambda *_: self.touched())
            row.addWidget(box, n // 2, n % 2)
        self.layout_.addLayout(row)
        line = QHBoxLayout()
        line.addWidget(QLabel("Owner", self))
        self.owner = QLineEdit(self)
        self.owner.textEdited.connect(lambda *_: self.touched())
        line.addWidget(self.owner, 1)
        self.layout_.addLayout(line)
        self.table = QTreeWidget(self)
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setHeaderLabels(["Who", "May", "From"])
        manage_columns(self.table, self.ctx, "permissions", fixed=1, widths={0: 210, 1: 150}, stretch=2)
        self.table.currentItemChanged.connect(lambda *_: self._show_current())
        self.layout_.addWidget(self.table, 1)
        edit = QHBoxLayout()
        self.who = QComboBox(self)
        self.who.setEditable(True)
        self.who.addItems(self.USUAL)
        self.who.setEditText("")
        self.who.lineEdit().setPlaceholderText("User or group")
        self.kind = QComboBox(self)
        self.kind.addItem("may", "allow")
        self.kind.addItem("may not", "deny")
        self.level = QComboBox(self)
        for key, words, _letters in perm.LEVELS:
            self.level.addItem(words, key)
        self.set_btn = QPushButton("Set", self)
        self.set_btn.setToolTip("Add this rule, or change the one this user or group has")
        self.set_btn.clicked.connect(self._set_rule)
        self.remove_btn = QPushButton("Remove", self)
        self.remove_btn.clicked.connect(self._remove_rule)
        for w, stretch in ((self.who, 3), (self.kind, 0), (self.level, 2), (self.set_btn, 0), (self.remove_btn, 0)):
            edit.addWidget(w, stretch)
        self.layout_.addLayout(edit)
        self.inherit = QCheckBox("Take over the rules of the folder it is in", self)
        self.inherit.stateChanged.connect(lambda *_: self.touched())
        self.layout_.addWidget(self.inherit)
        self.pending: List[Tuple[str, str, str]] = []
        self.was: Dict[int, Qt.CheckState] = {}
        self.found: List[perm.WindowsAccess] = []

    def read(self) -> None:
        paths = self.paths[:READ_AT_MOST]
        self.ctx.runner.submit(lambda: [perm.windows_read(p) for p in paths], pool="misc", token=self.token,
                               on_done=self.show_access, on_error=self.failed)

    def show_access(self, found: List[perm.WindowsAccess]) -> None:
        if not found:
            return
        self._filling = True
        self.found, self.pending = found, []
        for bit, box in self.boxes.items():
            having = sum(1 for a in found if a.attributes & bit)
            state = Qt.CheckState.Checked if having == len(found) else Qt.CheckState.PartiallyChecked if having else \
                Qt.CheckState.Unchecked
            box.setTristate(state == Qt.CheckState.PartiallyChecked)
            box.setCheckState(state)
            self.was[bit] = state
        owners = {a.owner_name for a in found}
        self.owner.setText(owners.pop() if len(owners) == 1 else "")
        self.owner.setPlaceholderText("different ones")
        self.was_owner = self.owner.text()
        one = len(found) == 1
        for w in (self.table, self.who, self.kind, self.level, self.set_btn, self.remove_btn, self.inherit):
            w.setVisible(one)
        self.inherit.setChecked(found[0].inherits)
        self.inside.setChecked(False)
        self.note.setText("" if one else "Select one item to see and change its rules.")
        self._fill()
        self._filling = False
        self.setEnabled(True)
        self.touched()

    def _rules(self) -> List[perm.Rule]:
        """As they are, with the changes waiting for Apply."""
        rules = list(self.found[0].rules) if self.found else []
        for action, sid, level in self.pending:
            rules = [r for r in rules if r.inherited or r.sid != sid or (action == "deny" and r.allow) or
                     (action == "allow" and not r.allow)]
            if action != "remove":
                rules.append(perm.Rule(sid, action == "allow", level, name=self._names.get(sid, sid)))
        return rules

    _names: Dict[str, str] = {}

    def _fill(self) -> None:
        self.table.clear()
        for r in self._rules():
            item = QTreeWidgetItem([r.name or r.sid, ("" if r.allow else "Not: ") + r.words,
                                    "the folder it is in" if r.inherited else "here" + (", for what is in it" if r.only_inside else "")])
            item.setData(0, Qt.ItemDataRole.UserRole, r)
            item.setToolTip(0, r.sid)
            self.table.addTopLevelItem(item)
        self._show_current()

    def _show_current(self) -> None:
        item = self.table.currentItem()
        rule = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        self.remove_btn.setEnabled(rule is not None and not rule.inherited)
        self.remove_btn.setToolTip("It comes from the folder this is in: change it there" if rule is not None and rule.inherited else "")
        if rule is not None:
            self.who.setEditText(rule.name or rule.sid)
            self.kind.setCurrentIndex(0 if rule.allow else 1)
            if rule.level != perm.OTHER:
                self.level.setCurrentIndex(self.level.findData(rule.level))

    def _set_rule(self) -> None:
        name = self.who.currentText().strip()
        if not name:
            return
        known = next((r.sid for r in self._rules() if r.name == name or r.sid == name), "")
        try:
            sid = known or perm.security.sid_of(name)
        except (ValueError, OSError) as exc:
            dialogs.show_errors(self, "Permissions", [str(exc)])
            return
        self._names = {**self._names, sid: name}
        self.pending.append((self.kind.currentData(), sid, self.level.currentData()))
        self._fill()
        self.touched()

    def _remove_rule(self) -> None:
        item = self.table.currentItem()
        rule = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if rule is not None and not rule.inherited:
            self.pending.append(("remove", rule.sid, ""))
            self._fill()
            self.touched()

    def change(self) -> perm.WindowsChange:
        on = off = 0
        for bit, box in self.boxes.items():
            state = box.checkState()
            if state == Qt.CheckState.PartiallyChecked or (state == self.was.get(bit) and not self.inside.isChecked()):
                continue
            if state == Qt.CheckState.Checked:
                on |= bit
            elif state != self.was.get(bit):
                off |= bit
        owner = self.owner.text().strip()
        one = len(self.found) == 1
        inherit = self.inherit.isChecked() if one and self.inherit.isChecked() != self.found[0].inherits else None
        return perm.WindowsChange(on, off, tuple(self.pending) if one else (), inherit,
                                  owner if owner and owner != self.was_owner else "", self.inside.isChecked())

    def has_changes(self) -> bool:
        return bool(self.found) and not self.change().empty

    def apply(self) -> None:
        change = self.change()
        if change.empty:
            return
        if change.owner:
            try:
                change = change._replace(owner=perm.security.sid_of(change.owner))
            except (ValueError, OSError) as exc:
                dialogs.show_errors(self, "Permissions", [str(exc)])
                return
        paths, folders = self.paths, self.folders
        self.busy(True)

        def work() -> None:
            if change.on or change.off:
                for path in paths:
                    perm.set_attributes(path, change.on, change.off)
                    if change.inside and path in folders:
                        for inner in perm.attributes_inside(path, self.token):
                            perm.set_attributes(inner, change.on, change.off)
            perm.run_windows(perm.windows_commands(paths, change, folders))

        def failed(exc) -> None:
            if getattr(exc, "refused", False) and dialogs.confirm(
                    self, "Administrator", "Windows doesn't let you change this. Change it as the administrator?", "Continue"):
                self.ctx.runner.submit(lambda: perm.run_windows(perm.windows_commands(paths, change, folders), admin=True), pool="ops",
                                       on_done=lambda _r: self.finished(len(paths), []),
                                       on_error=lambda exc: self.finished(0, [str(exc)]))
                return
            self.finished(0, [str(exc)])
        self.ctx.runner.submit(work, pool="ops", on_done=lambda _r: self.finished(len(paths), []), on_error=failed)
