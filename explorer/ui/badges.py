"""
Badges - the small marks an item can carry, gathered in one place:

    pin      pinned to the top of its folder (core/pins.py)
    cloud    a OneDrive / Dropbox... file: cloud only (faded), on this device, or always kept (dot)
    link     a link to a file or folder somewhere else (a symlink - every item in a Pod is one)
(A Pod - a folder of links, core/pods.py - has an icon of its own instead.)

Where they are drawn:
* in views without columns (Icons, List, Columns), and when the Badges column is
  hidden: on the item's icon, each in its own corner (ui/icons.py does the drawing);
* in Details and Tree with the Badges column shown: side by side in that column,
  and the icons stay clean. FileDelegate (ui/views/base.py) calls paint() for it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter

from ..core import cloud

COLUMN = "badges"


@dataclass
class Badge:
    kind: str
    tip: str
    icon: QIcon
    faded: bool = False             # cloud only: the file isn't on this device
    dot: bool = False               # always kept on this device


def badges_for(ctx, model, entry) -> List[Badge]:
    """Every badge ``entry`` has, in a fixed order."""
    out: List[Badge] = []
    icons = ctx.icons
    pins = getattr(ctx, "pins", None)
    if pins is not None and pins.contains(entry):
        out.append(Badge("pin", "Pinned to the top (right-click → Unpin)",
                         icons.symbol("pin", force=True, tint="accent")))
    state, root = model.cloud_info(entry)
    if state != cloud.NONE:
        provider = root.provider if root else "Cloud"
        out.append(Badge("cloud", f"{provider} — {cloud.LABELS[state].lower()}", icons.cloud_app(root),
                         faded=state == cloud.ONLINE, dot=state == cloud.PINNED))
    if entry.is_link:
        target = (entry.extra or {}).get("link_target", "")
        out.append(Badge("link", "A link" + (f" to {target}" if target else " to an item kept elsewhere"),
                         icons.symbol("link", force=True, tint="fg_dim")))
    return out


def tooltip(badges: List[Badge]) -> str:
    return "\n".join(b.tip for b in badges)


def paint(painter: QPainter, rect: QRect, badges: List[Badge], palette: dict) -> None:
    """The badges side by side in ``rect`` (a cell of the Badges column)."""
    if not badges:
        return
    size = max(12, min(16, rect.height() - 6))
    gap = 3
    x = rect.left() + 4
    y = rect.top() + (rect.height() - size) // 2
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    for badge in badges:
        if x + size > rect.right():
            break
        box = QRect(x, y, size, size)
        if badge.faded:
            painter.setOpacity(0.55)
            badge.icon.paint(painter, box, Qt.AlignmentFlag.AlignCenter, QIcon.Mode.Disabled)
            painter.setOpacity(1.0)
        else:
            badge.icon.paint(painter, box)
        if badge.dot:
            d = max(4.0, size * 0.36)
            dot = QRectF(box.right() - d * 0.6, box.top() - d * 0.2, d, d)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette.get("bg", "#ffffff")))
            painter.drawEllipse(dot.adjusted(-1, -1, 1, 1))
            painter.setBrush(QColor(palette.get("ok", "#3fb950")))
            painter.drawEllipse(dot)
        x += size + gap
    painter.restore()
