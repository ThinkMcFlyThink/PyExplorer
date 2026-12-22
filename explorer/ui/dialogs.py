"""
Dialogs: text prompt, confirm, error list, file conflict and the network
connection editor. (Properties: ui/properties.py. Settings, keyboard shortcuts
and saved logins are pages of the Settings tab: ui/settings/.)

Each is a plain function or class you can call from anywhere with a parent
widget. Modal ones return the answer (or None if cancelled).
"""
from __future__ import annotations

import os
from typing import List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..core.formatting import human_size, human_time
from .elided_label import breakable
from .safe_text import plain_message


def _window(parent) -> Optional[QWidget]:
    return parent.window() if parent is not None else None


# ---------------------------------------------------------------------------
def ask_string(parent, title: str, prompt: str, initial: str = "", select_stem: bool = False,
               password: bool = False) -> Optional[str]:
    dlg = QInputDialog(_window(parent))
    dlg.setWindowTitle(title)
    dlg.setLabelText(breakable(prompt))
    dlg.setTextValue(initial)
    dlg.setTextEchoMode(QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal)
    plain_message(dlg)                              # (the prompt may hold a file name)
    dlg.resize(420, dlg.sizeHint().height())
    if select_stem:
        edit = dlg.findChild(QLineEdit)
        dot = initial.rfind(".")
        if edit is not None and dot > 0:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: edit.setSelection(0, dot))
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.textValue()


def _fill_in(dlg: QDialog, title: str, message: str, width: int, rows: Sequence[Tuple[str, object]],
             first: Optional[QWidget] = None) -> bool:
    """A few things to fill in - (label, field) each - under a sentence. ``first``: where the cursor is."""
    dlg.setWindowTitle(title)
    form = QFormLayout()
    for label, field in rows:
        form.addRow(label, field)
    said = QLabel(breakable(message))
    said.setTextFormat(Qt.TextFormat.PlainText)     # (it may hold a file name)
    said.setWordWrap(True)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    layout = QVBoxLayout(dlg)
    layout.addWidget(said)
    layout.addLayout(form)
    layout.addWidget(buttons)
    if first is not None:
        first.setFocus()
    dlg.resize(width, dlg.sizeHint().height())
    return dlg.exec() == QDialog.DialogCode.Accepted


def ask_name_and_folder(parent, title: str, message: str, name: str, folder: str) -> Optional[Tuple[str, str]]:
    """For something new: what it is called and where it goes. Returns (name, folder) or None."""
    dlg = QDialog(_window(parent))
    name_edit, folder_edit, browse = QLineEdit(name), QLineEdit(folder), QPushButton("Browse…", autoDefault=False)
    browse.clicked.connect(lambda: folder_edit.setText(
        QFileDialog.getExistingDirectory(dlg, title, folder_edit.text()) or folder_edit.text()))
    where = QHBoxLayout()
    where.addWidget(folder_edit, 1)
    where.addWidget(browse)
    name_edit.selectAll()
    if not _fill_in(dlg, title, message, 480, [("Name", name_edit), ("In", where)]):
        return None
    name, folder = name_edit.text().strip(), folder_edit.text().strip()
    return (name, os.path.expanduser(folder)) if name and folder else None


def ask_login(parent, title: str, message: str, user: str = "", remember_where: str = "",
              remember: bool = True) -> Optional[Tuple[str, str, bool]]:
    """Username + password prompt. Returns (user, password, remember) or None."""
    user_edit = QLineEdit(user)
    pass_edit = QLineEdit()
    pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
    remember_box = QCheckBox("Remember this login")
    remember_box.setChecked(remember)
    rows = [("User", user_edit), ("Password", pass_edit), ("", remember_box)]
    if remember_where:
        where = QLabel(f"Saved in {remember_where}.", objectName="Dim")
        where.setWordWrap(True)
        rows.append(("", where))
    if not _fill_in(QDialog(_window(parent)), title, message, 420, rows, pass_edit if user else user_edit):
        return None
    return user_edit.text().strip(), pass_edit.text(), remember_box.isChecked()


def confirm(parent, title: str, message: str, ok_text: str = "OK", danger: bool = False) -> bool:
    box = QMessageBox(_window(parent))
    plain_message(box)                              # (messages hold file names: text, never HTML)
    box.setWindowTitle(title)
    box.setText(breakable(message))
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    ok = box.addButton(ok_text, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(ok)
    box.exec()
    return box.clickedButton() is ok


def info(parent, title: str, message: str) -> None:
    box = QMessageBox(QMessageBox.Icon.Information, title, "", QMessageBox.StandardButton.Ok, _window(parent))
    plain_message(box)
    box.setText(breakable(message))
    box.exec()


def show_errors(parent, title: str, errors: List[str]) -> None:
    box = QMessageBox(_window(parent))
    plain_message(box)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(title)
    box.setInformativeText(breakable("\n".join(errors[:8])) + (f"\n… and {len(errors) - 8} more" if len(errors) > 8 else ""))
    if len(errors) > 8:
        box.setDetailedText("\n".join(errors[:2000]))
    box.exec()


def ask_conflict(parent, src, dst) -> Tuple[str, bool]:
    """'X already exists' -> (choice, apply_to_all). choice from transfer_engine.Conflict."""
    from ..services.transfer_engine import Conflict
    box = QMessageBox(_window(parent))
    plain_message(box)
    box.setWindowTitle("File already exists")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(breakable(f"“{dst.name}” already exists in this folder."))

    def describe(e) -> str:
        return ("" if e.is_dir else human_size(e.size) + ", ") + "modified " + human_time(e.mtime)
    box.setInformativeText(f"Existing:  {describe(dst)}\nNew:  {describe(src)}")
    apply_all = QCheckBox("Do this for all conflicts")
    box.setCheckBox(apply_all)
    replace = box.addButton("Replace", QMessageBox.ButtonRole.AcceptRole)
    keep = box.addButton("Keep both", QMessageBox.ButtonRole.AcceptRole)
    skip = box.addButton("Skip", QMessageBox.ButtonRole.RejectRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(keep)
    box.exec()
    clicked = box.clickedButton()
    choice = {id(replace): Conflict.OVERWRITE, id(keep): Conflict.RENAME, id(skip): Conflict.SKIP,
              id(cancel): Conflict.CANCEL}.get(id(clicked), Conflict.CANCEL)
    return choice, apply_all.isChecked()


# ---------------------------------------------------------------------------
class ConnectionDialog(QDialog):
    """Create or edit a saved SFTP/FTP/FTPS connection."""

    def __init__(self, parent, conn: Optional[dict] = None, remember_where: str = "") -> None:
        super().__init__(_window(parent))
        self.setWindowTitle("Network location")
        self.conn = dict(conn or {})
        c = self.conn
        form = QFormLayout()
        self.name = QLineEdit(c.get("name", ""))
        self.protocol = QComboBox()
        self.protocol.addItems(["smb", "sftp", "ftp", "ftps"])
        self.protocol.setCurrentText(c.get("protocol", "smb"))
        self.protocol.currentTextChanged.connect(self._protocol_changed)
        self.host = QLineEdit(c.get("host", ""))
        self.port = QSpinBox(minimum=1, maximum=65535, value=int(c.get("port", 445)))
        self.user = QLineEdit(c.get("user", ""))
        self.password = QLineEdit(c.get("password", ""))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.start = QLineEdit(c.get("initial_path", "/"))
        self.remember = QCheckBox("Remember password" + (f" (saved in {remember_where})" if remember_where else ""))
        self.remember.setChecked(bool(c.get("remember_password", True)))
        for label, widget in (("Name", self.name), ("Protocol", self.protocol), ("Host", self.host),
                              ("Port", self.port), ("User", self.user), ("Password", self.password),
                              ("Start folder", self.start)):
            form.addRow(label, widget)
        form.addRow("", self.remember)
        self.hint = QLabel("", objectName="Dim")
        self.hint.setWordWrap(True)
        form.addRow("", self.hint)
        self._protocol_changed(self.protocol.currentText(), set_port=False)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Save && connect")
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.result_data: Optional[dict] = None
        self.resize(460, self.sizeHint().height())

    PROTOCOL_INFO = {
        "smb": (445, "Windows / Samba shares: TrueNAS, Synology, QNAP, Windows PCs. Leave Start folder as / to "
                     "see all shares, or enter one, e.g. /media. User: your NAS user (DOMAIN\\user also works)."),
        "sftp": (22, "Files over SSH. Your SSH keys / ssh-agent are used automatically."),
        "ftp": (21, "Plain FTP (not encrypted)."),
        "ftps": (21, "FTP over TLS (encrypted)."),
    }

    def _protocol_changed(self, protocol: str, set_port: bool = True) -> None:
        default_port, hint = self.PROTOCOL_INFO.get(protocol, (0, ""))
        if set_port and self.port.value() in (21, 22, 445):
            self.port.setValue(default_port)
        self.hint.setText(hint)

    def _ok(self) -> None:
        if not self.host.text().strip():
            self.host.setFocus()
            return
        data = {"name": self.name.text().strip() or self.host.text().strip(),
                "protocol": self.protocol.currentText(), "host": self.host.text().strip(),
                "port": self.port.value(), "user": self.user.text().strip(), "password": self.password.text(),
                "initial_path": self.start.text().strip() or "/", "remember_password": self.remember.isChecked()}
        if self.conn.get("id"):
            data["id"] = self.conn["id"]
        self.result_data = data
        self.accept()

    def run(self) -> Optional[dict]:
        return self.result_data if self.exec() == QDialog.DialogCode.Accepted else None
