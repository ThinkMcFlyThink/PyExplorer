"""
Badges - the small marks an item can carry, gathered in one place:

    pin      pinned to the top of its folder (core/pins.py)
    cloud    a OneDrive / Dropbox... file: cloud only (faded), on this device, or always kept (dot)
    link     a link to a file or folder somewhere else (a symlink - every item in a Pod is one)
    git      what Git says about it: modified, new, ignored, in conflict (services/git.py)
    tag      a dot for each of its tags (core/tags.py)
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

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QIcon, QPainter

from ..core import cloud
from .icons import paint_dot


@dataclass
class Badge:
    kind: str
    tip: str
    icon: QIcon
    faded: bool = False             # cloud only: the file isn't on this device
    dot: bool = False               # always kept on this device
    narrow: bool = False            # takes less room than the others (a tag's dot)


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
    mark = model.git_mark(entry)
    if mark:
        from .git_marks import tip
        out.append(Badge("git", "Git: " + tip(ctx, entry, mark), icons.git(mark)))
    tags = getattr(ctx, "tags", None)
    for name in tags.of(entry.path) if tags is not None else ():
        out.append(Badge("tag", f"Tag: {name}", icons.tag(tags.colour(name)), narrow=True))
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
        wide = round(size * 0.72) if badge.narrow else size
        if x + wide > rect.right():
            break
        box = QRect(x - (size - wide) // 2, y, size, size)
        if badge.faded:
            painter.setOpacity(0.55)
            badge.icon.paint(painter, box, Qt.AlignmentFlag.AlignCenter, QIcon.Mode.Disabled)
            painter.setOpacity(1.0)
        else:
            badge.icon.paint(painter, box)
        if badge.dot:
            paint_dot(painter, box, size, palette.get("bg", "#ffffff"), palette.get("ok", "#3fb950"))
        x += wide + (1 if badge.narrow else gap)
    painter.restore()
