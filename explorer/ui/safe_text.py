"""
Text from outside - file names, tags inside files, server messages - is shown
as TEXT, never as HTML.

Qt shows a label, a message box or a tooltip as HTML ("rich text") when the
text merely LOOKS like HTML. A file can be called

    <img src="file:%2Fdev%2Fzero">

(no slash in it, so any Linux folder can hold it). Shown as HTML, that is a
picture to load: Qt reads /dev/zero, which never ends, until the memory runs
out and the app is killed - just by pointing at the file. Names could also
bring links, fonts, colours, or show some other picture of this computer.

    install(app)          once, at start (app.py):
                            * every QLabel made in Python shows plain text, unless it is
                              told otherwise (setTextFormat(Qt.RichText) - the Info panel
                              does, with everything in it escaped);
                            * a tooltip that looks like HTML is shown as the plain text
                              it is - whichever widget it belongs to (item views, tab bars,
                              headers, menus, buttons...).
    plain_tip(text)       for code that calls QToolTip.showText itself
    plain_message(box)    a QMessageBox / QInputDialog showing plain text (dialogs.py)
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QLabel, QMenu, QMessageBox, QTabBar, QToolTip,
                               QWidget)

_installed = False
_TOOLTIP = QEvent.Type.ToolTip


def looks_like_html(text: str) -> bool:
    return bool(text) and GuiQt.mightBeRichText(text)


def plain_tip(text: str) -> str:
    """``text`` for a tooltip, shown exactly as it is even if it looks like HTML."""
    if not looks_like_html(text):
        return text
    return GuiQt.convertFromPlainText(text, GuiQt.WhiteSpaceMode.WhiteSpaceNormal)


def plain_message(dialog: QWidget) -> None:
    """Show a QMessageBox or QInputDialog's texts as plain text (its labels are Qt's own,
    made in C++: the QLabel default below doesn't reach them)."""
    if isinstance(dialog, QMessageBox):
        dialog.setTextFormat(Qt.TextFormat.PlainText)        # (its other texts follow this one)
    for label in dialog.findChildren(QLabel):
        label.setTextFormat(Qt.TextFormat.PlainText)


def _tooltip_of(widget: QWidget, pos) -> str:
    """The tooltip ``widget`` is about to show at ``pos``, worked out the way Qt does."""
    owner = widget.parentWidget()
    if isinstance(owner, QHeaderView) and widget is owner.viewport():
        section = owner.logicalIndexAt(pos)
        model = owner.model()
        if section < 0 or model is None:
            return ""
        value = model.headerData(section, owner.orientation(), Qt.ItemDataRole.ToolTipRole)
        return value if isinstance(value, str) else ""
    if isinstance(owner, QAbstractItemView) and widget is owner.viewport():
        index = owner.indexAt(pos)
        value = index.data(Qt.ItemDataRole.ToolTipRole) if index.isValid() else None
        return value if isinstance(value, str) else ""
    if isinstance(widget, QTabBar):
        tab = widget.tabAt(pos)
        if tab >= 0 and widget.tabToolTip(tab):
            return widget.tabToolTip(tab)
    elif isinstance(widget, QMenu):
        action = widget.actionAt(pos)
        if action is not None:
            return action.toolTip() if widget.toolTipsVisible() else ""
    return widget.toolTip()


class _TooltipGuard(QObject):
    """Sees every tooltip request first (an application event filter): one that looks like
    HTML is shown here as plain text, and Qt's own handling is skipped."""

    def eventFilter(self, obj, event) -> bool:                 # noqa: N802 (Qt's name)
        if event.type() != _TOOLTIP or not isinstance(obj, QWidget):
            return False
        try:
            text = _tooltip_of(obj, event.pos())
        except (RuntimeError, AttributeError):                  # (a widget on its way out)
            return False
        if not looks_like_html(text):
            return False                                        # Qt shows it as usual
        QToolTip.showText(event.globalPos(), plain_tip(text), obj)
        return True


def _listen_when_asked(app, guard: _TooltipGuard) -> bool:
    """The guard sees what happens only while Qt asks for a tooltip. That comes from one place: a timer of the
    application object itself, when the mouse has rested. (Listening all the time, it was called for every event of every
    widget, and while a thread computes each call waits for its turn: a wheel step took twice as long, and so did
    opening a window.) False: a method on the object itself isn't called, in this PySide."""
    asked, whole = [], type(app).event

    def event(e) -> bool:
        if e.type() != QEvent.Type.Timer:
            asked[:] = [True]
            return whole(app, e)
        app.installEventFilter(guard)
        try:
            return whole(app, e)
        finally:
            app.removeEventFilter(guard)
    app.event = event
    app.sendEvent(app, QEvent(QEvent.Type.User))
    return bool(asked)


def _plain_label_init(original):
    def __init__(self, *args, **kwargs):                       # noqa: N807
        original(self, *args, **kwargs)
        self.setTextFormat(Qt.TextFormat.PlainText)
    return __init__


def install(app) -> None:
    global _installed
    if _installed:
        return
    _installed = True
    QLabel.__init__ = _plain_label_init(QLabel.__init__)
    guard = app._tooltip_guard = _TooltipGuard(app)            # (kept alive by the app)
    if not _listen_when_asked(app, guard):
        app.installEventFilter(guard)
