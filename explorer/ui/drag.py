"""
Dragging files, the parts every place that takes them shares: the file views, the side columns, the
sidebar and the address bar.

    session = DropSession(ctx, event.mimeData())        in dragEnterEvent
    plan = session.aim(event, folder)                   in dragMoveEvent: sets the cursor, says what would happen
    session.drop(event, folder)                         in dropEvent: does exactly that

What a drop does is decided in one place (services/drop_rules.py), so the cursor, the highlight,
the hint and the drop always agree.

Also here: the picture that follows the mouse (``drag_picture``) and the hint at the bottom of a
view, "Move 3 items to “Photos”" (``DropHint``).

Only the left mouse button drags files. A drag with the right button is refused, ours and other
programs' alike: pressing it is asking for the menu, never for a move.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel

from ..services.drop_rules import DropRules, Plan
from .system_clipboard import INTERNAL_MIME, paths_from_mime

ACTIONS = {"copy": Qt.DropAction.CopyAction, "move": Qt.DropAction.MoveAction, "link": Qt.DropAction.LinkAction,
           "trash": Qt.DropAction.MoveAction, "tag": Qt.DropAction.LinkAction}
VERBS = {"copy": "Copy", "move": "Move", "link": "Link"}
KEYS = "  ·  "                                   # between what happens and the key that changes it


def has_files(mime) -> bool:
    return mime.hasFormat(INTERNAL_MIME) or mime.hasUrls()


def asked_for(modifiers) -> str:
    """Ctrl: copy. Shift: move. Neither: whatever is usual for the two places."""
    return "copy" if modifiers & Qt.KeyboardModifier.ControlModifier else \
        "move" if modifiers & Qt.KeyboardModifier.ShiftModifier else "auto"


class DropSession:
    """The files being dragged over one widget, from entering it to leaving or dropping."""

    def __init__(self, ctx, mime) -> None:
        self.ctx = ctx
        pods = ctx.pods
        self.rules = DropRules(ctx.vfs, paths_from_mime(mime), pods.is_pod if pods is not None else lambda _p: False,
                               usual=ctx.settings.get("behaviour.drop_action", "auto"))
        self.asked = "auto"                      # (kept, to aim again while a view scrolls under the mouse)

    @property
    def paths(self) -> List[str]:
        return self.rules.paths

    def _read(self, event) -> bool:
        """What the keys ask for. False: this drag may not do anything."""
        if event.buttons() & Qt.MouseButton.RightButton:
            return False
        self.asked = asked_for(event.modifiers())
        if not event.possibleActions() & Qt.DropAction.MoveAction:
            self.asked = "copy"                  # (the program it comes from only lets it be copied)
        return True

    def plan(self, folder: Optional[str]) -> Plan:
        return self.rules.plan(folder, self.asked)

    def _plan_for(self, event, folder: Optional[str]) -> Plan:
        """What letting go in ``folder`` does. If that is nothing, the event is told so."""
        plan = self.plan(folder) if self._read(event) else Plan(None)
        if plan.op is None:
            event.setDropAction(Qt.DropAction.IgnoreAction)
            event.ignore()
        return plan

    def aim(self, event, folder: Optional[str]) -> Plan:
        """Answer a drag event: the cursor shows what letting go here would do."""
        plan = self._plan_for(event, folder)
        if plan.op is not None:
            action = ACTIONS[plan.op]
            event.setDropAction(action if event.possibleActions() & action else Qt.DropAction.CopyAction)
            event.accept()
        return plan

    def drop(self, event, folder: Optional[str]) -> bool:
        """Carry it out. False if nothing happens here."""
        plan = self._plan_for(event, folder)
        if plan.op is None:
            if plan.why:
                self.ctx.commands.status(plan.why)
            return False
        # "Copied", whatever we do: a program told "moved" may delete its originals itself.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        # Once the drag is over. Inside this event the program the files come from (Explorer, a browser)
        # is still waiting for our answer: a question asked now would freeze it.
        paths, asked, ctx = self.paths, self.asked, self.ctx
        QTimer.singleShot(0, lambda: ctx.commands.drop_files(paths, folder, asked))
        return True

    # -- in words ---------------------------------------------------------------------------
    def describe(self, folder: Optional[str], plan: Plan) -> str:
        """"Move “a.txt” to “Photos” · Ctrl: copy"."""
        if plan.op is None or not folder:
            return plan.why
        names = self.ctx.vfs
        what = f"“{names.resolve(self.paths[0]).basename(self.paths[0])}”" if len(self.paths) == 1 \
            else f"{len(self.paths):,} items"
        if plan.op == "copy" and self.rules.all_in(folder):
            return f"Duplicate {what} here"
        if plan.op == "trash":
            return f"Move {what} to the trash"
        if plan.op == "tag":
            return f"Tag {what} “{names.resolve(folder).basename(folder)}”"
        where = names.resolve(folder).basename(folder)
        text = f"{VERBS[plan.op]} {what} {'into the Pod' if plan.op == 'link' else 'to'} “{where}”"
        if self.asked == "auto" and plan.op in ("move", "copy"):
            text += KEYS + ("Ctrl: copy" if plan.op == "move" else "Shift: move")
        return text


# ======================================================================
# What is seen
# ======================================================================
class DropHint(QLabel):
    """A line at the bottom of a view while files are dragged over it: what letting go would do."""

    def __init__(self, view) -> None:
        super().__init__(view)                   # (of the view, not its viewport: scrolling would move it)
        self.setObjectName("DropHint")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def say(self, text: str, allowed: bool, palette: dict) -> None:
        if not text:
            self.hide()
            return
        view = self.parentWidget()
        colour = palette.get("accent" if allowed else "fg_dim", "#3d8ee8")
        self.setStyleSheet(f"QLabel#DropHint {{ background: {palette.get('bg', '#202020')}; "
                           f"color: {palette.get('fg', '#ddd')}; border: 1px solid {colour}; padding: 4px 12px; }}")
        area = view.viewport().geometry()
        room = max(80, area.width() - 24) - 30
        self.ensurePolished()                    # (the theme's font, before measuring with it)
        fm = self.fontMetrics()
        if fm.horizontalAdvance(text) > room:    # tight: the keys go first, the folder's name stays
            text = text.partition(KEYS)[0]
        self.setText(fm.elidedText(text, Qt.TextElideMode.ElideMiddle, room))
        self.adjustSize()
        self.move(area.left() + (area.width() - self.width()) // 2, area.bottom() - self.height() - 10)
        self.show()
        self.raise_()


def drag_picture(ctx, widget, icon: Optional[QIcon], name: str, count: int) -> Tuple[QPixmap, QPoint]:
    """What follows the mouse: the item's icon and name, or how many there are. Below and to the right
    of the pointer, so that the folder being aimed at stays in sight."""
    pal = ctx.theme.palette
    side, gap, high = 20, 8, 32
    fm = widget.fontMetrics()
    text = fm.elidedText(name if count == 1 else f"{count:,} items", Qt.TextElideMode.ElideMiddle, 240)
    wide = gap + (side + gap if icon is not None else 0) + fm.horizontalAdvance(text) + gap + 4
    stack = 4 if count > 1 else 0                # (a second sheet showing behind the first)
    ratio = widget.devicePixelRatioF()
    picture = QPixmap(round((wide + stack + 1) * ratio), round((high + stack + 1) * ratio))
    picture.setDevicePixelRatio(ratio)
    picture.fill(Qt.GlobalColor.transparent)
    p = QPainter(picture)
    p.setOpacity(0.92)
    p.setPen(QPen(QColor(pal.get("accent", "#3d8ee8")), 1))
    p.setBrush(QColor(pal.get("bg", "#202020")))
    if stack:
        p.drawRect(QRectF(stack + 0.5, stack + 0.5, wide - 1, high - 1))
    p.drawRect(QRectF(0.5, 0.5, wide - 1, high - 1))
    p.setOpacity(1.0)
    x = gap
    if icon is not None and not icon.isNull():
        icon.paint(p, QRect(x, (high - side) // 2, side, side))
        x += side + gap
    p.setFont(widget.font())
    p.setPen(QColor(pal.get("fg", "#ddd")))
    p.drawText(QRect(x, 0, wide - x, high), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
    p.end()
    return picture, QPoint(-14, -12)
