"""
Add or edit a Windows network drive (services/network_drives.py): its letter, the shared folder
it stands for, and how to log in. The window stays open until Windows has connected it: what
went wrong is said in it, with everything still filled in.

    NetworkDriveDialog(parent, letters, submit, drive).run() -> the NetDrive made, or None

``submit(drive, password, save_login, done, failed)`` does the work in the background and calls
``done(drive)`` or ``failed(exc)`` here.
"""
from __future__ import annotations

from typing import Callable, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget)

from ..services.network_drives import NetDrive, clean_remote
from .elided_label import breakable


class NetworkDriveDialog(QDialog):
    def __init__(self, parent, letters: List[str], submit: Callable, drive: Optional[NetDrive] = None) -> None:
        super().__init__(parent.window() if parent is not None else None)
        self.drive, self._submit = drive, submit
        self.result_drive: Optional[NetDrive] = None
        self._busy = False
        self.setWindowTitle(f"Edit network drive {drive.letter}" if drive else "Map network drive")
        self.form = QFormLayout()
        self.letter = QComboBox(self)
        self.letter.addItems(letters)
        self.form.addRow("Drive letter", self.letter)
        self.remote = QLineEdit(drive.remote if drive else "", self)
        self.remote.setPlaceholderText(r"\\server\folder")
        self.remote.textChanged.connect(lambda _t: self._say(""))
        browse = QPushButton("Browse…", self, autoDefault=False)
        browse.clicked.connect(self._browse)
        line = QHBoxLayout()
        line.addWidget(self.remote, 1)
        line.addWidget(browse)
        self.form.addRow("Shared folder", line)
        self.reconnect = QCheckBox("Connect it again every time I sign in to Windows", self)
        self.reconnect.setChecked(drive.reconnect if drive else True)
        self.form.addRow("", self.reconnect)
        self.other_login = QCheckBox("Log in with another user name", self)
        self.form.addRow("", self.other_login)
        self.login = QWidget(self)
        login = QFormLayout(self.login)
        login.setContentsMargins(0, 0, 0, 0)
        self.user = QLineEdit(drive.user if drive else "", self.login)
        self.user.setPlaceholderText("user, or DOMAIN\\user")
        self.password = QLineEdit(self.login)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.save_login = QCheckBox("Remember this login (in Windows Credential Manager)", self.login)
        self.save_login.setChecked(True)
        login.addRow("User", self.user)
        login.addRow("Password", self.password)
        login.addRow("", self.save_login)
        if drive and drive.user:
            self.password.setPlaceholderText("leave empty to use the one Windows has saved")
        self.form.addRow("", self.login)
        self.other_login.toggled.connect(self._show_login)
        self.other_login.setChecked(bool(drive and drive.user))
        self.login.setVisible(self.other_login.isChecked())
        self.message = QLabel("", self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.hide()
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Save && connect" if drive else "Connect")
        self.buttons.accepted.connect(self._go)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        self.remote.setFocus()
        self.resize(500, self.sizeHint().height())

    def _show_login(self, on: bool) -> None:
        self.login.setVisible(on)
        if on:
            (self.password if self.user.text() else self.user).setFocus()
        self.adjustSize()
        self.resize(max(500, self.width()), self.height())

    def _browse(self) -> None:
        """Windows' own folder window, which can look through servers."""
        start = self.remote.text().strip() or "\\\\"
        path = QFileDialog.getExistingDirectory(self, "Shared folder", start)
        if path:
            self.remote.setText(path.replace("/", "\\"))

    def _say(self, text: str) -> None:
        self.message.setText(breakable(text))
        self.message.setVisible(bool(text))

    def _go(self) -> None:
        if self._busy:
            return
        try:
            remote = clean_remote(self.remote.text())
        except ValueError as exc:
            self._say(str(exc))
            self.remote.setFocus()
            return
        user = self.user.text().strip() if self.other_login.isChecked() else ""
        if self.other_login.isChecked() and not user:
            self._say("Enter the user name to log in with")
            self.user.setFocus()
            return
        if user and not self.password.text() and (self.drive is None or user != self.drive.user):
            self._say(f"Enter the password for {user}")        # (else Windows would log in as someone else)
            self.password.setFocus()
            return
        drive = NetDrive(self.letter.currentText(), remote, user, self.reconnect.isChecked())
        password = self.password.text() if user else ""
        self._set_busy(True)
        self._say(f"Connecting to {remote}…")
        self._submit(drive, password, self.save_login.isChecked(), self._done, self._failed)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.ok.setEnabled(not busy)
        for widget in (self.letter, self.remote, self.reconnect, self.other_login, self.login):
            widget.setEnabled(not busy)

    def _alive(self) -> bool:
        from shiboken6 import isValid
        return isValid(self)

    def _done(self, drive: NetDrive) -> None:
        if self._alive():
            self.result_drive = drive
            self.accept()

    def _failed(self, exc: BaseException) -> None:
        if not self._alive():
            return
        self._set_busy(False)
        self._say(str(exc))
        if getattr(exc, "login", False):                     # a login is what is missing: ask for it here
            if not self.other_login.isChecked():
                self.other_login.setChecked(True)
            else:
                self.password.setFocus()
                self.password.selectAll()

    def run(self) -> Optional[NetDrive]:
        self.exec()
        return self.result_drive
