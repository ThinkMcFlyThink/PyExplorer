"""
IconProvider - every icon in the app comes from here.

* Folders are drawn by us as vectors (``FolderIconEngine``), so they can be
  any colour (folder colouring) and stay crisp at every zoom level.
* Files use your system's icons (Windows/macOS file icons, or the Linux
  icon theme via the file's MIME type). Where none exists we draw a page
  with a coloured band and the extension (``FileIconEngine``).
* Drives, network locations and "Computer" use Qt's standard icons.
* Toolbar, menu and button icons are PyExplorer's own line icons
  (``symbol()``, drawn by ui/symbols.py), so they look the same on every OS
  and follow the theme's colours.

All icons are cached, so asking for the icon of 100,000 files is cheap.
"""
from __future__ import annotations

import os
from typing import Dict, Optional

from PySide6.QtCore import QFileInfo, QMimeDatabase, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QIcon, QIconEngine, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QFileIconProvider, QStyle

from ..core import cloud
from ..core.fileinfo import FileEntry
from ..core.platform_info import IS_LINUX
from . import symbols
from .icon_cache import IconCache, pixels_cost
from .theme import shade
from .themes import contrast

CATEGORY_COLORS = {
    "image": "#4caf50", "video": "#ab47bc", "audio": "#ff9800", "archive": "#a1785c",
    "code": "#42a5f5", "document": "#e5534b", "text": "#90a4ae", "executable": "#26a69a",
    "other": "#78909c",
}
# Files whose icon is specific to the FILE (not its type): ask the OS each time.
PER_FILE_ICON_EXTS = {"exe", "lnk", "ico", "app", "desktop", "url", "appimage"}


def _mode_key(mode) -> int:
    return int(mode.value) if hasattr(mode, "value") else int(mode)


class _CachedEngine(QIconEngine):
    """Base for our icons: each picture is made once per size and mode, then reused. A subclass
    draws it (``draw``) or makes it in another way (``picture``). What the engine is made with goes
    to ``super().__init__`` as well, so that Qt can have a copy."""
    KEEP = 0                                    # pictures kept at most (0: all of them)

    def __init__(self, *made_with) -> None:
        super().__init__()
        self._made_with = made_with
        self._cache: Dict[tuple, QPixmap] = {}

    def clone(self):
        return type(self)(*self._made_with)

    def look(self, mode, state) -> tuple:
        """What makes one picture differ from another of the same size."""
        return (_mode_key(mode),)

    def picture(self, size: QSize, mode, state) -> QPixmap:
        pm = QPixmap(size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.draw(p, QRect(0, 0, size.width(), size.height()), mode, state)
        p.end()
        return pm

    def draw(self, p: QPainter, rect: QRect, mode, state) -> None:
        raise NotImplementedError

    def paint(self, painter: QPainter, rect: QRect, mode, state) -> None:
        """QIcon.paint() -> the cached pixmap, at the screen's pixel density.

        Item views draw every icon with QIcon.paint(), not QIcon.pixmap(), so this
        is called for every visible icon on every repaint. Drawing the vectors here
        each time (paths, gradients, text) was the most expensive part of painting
        the Icons view; a cached pixmap is one cheap blit."""
        device = painter.device()
        dpr = device.devicePixelRatioF() if device is not None else 1.0
        w, h = rect.width(), rect.height()
        if w > 0 and h > 0:
            painter.drawPixmap(rect, self.pixmap(QSize(max(1, round(w * dpr)), max(1, round(h * dpr))), mode, state))

    def pixmap(self, size: QSize, mode, state) -> QPixmap:
        key = (size.width(), size.height(), *self.look(mode, state))
        pm = self._cache.get(key)
        if pm is None:
            if self.KEEP and len(self._cache) > self.KEEP:
                self._cache.clear()
            pm = self._cache[key] = self.picture(size, mode, state)
        return pm

    def actualSize(self, size: QSize, mode, state) -> QSize:
        return size


class _PaintedEngine(_CachedEngine):
    """An icon that is a drawing of ours."""

    def paint_icon(self, p: QPainter, r: QRectF, dim: bool) -> None:
        raise NotImplementedError

    def draw(self, p: QPainter, rect: QRect, mode, state) -> None:
        self.paint_icon(p, QRectF(rect), mode == QIcon.Mode.Disabled)


class _BadgeEngine(_CachedEngine):
    """Another icon (``base``) with something small in one of its corners."""

    def __init__(self, base: QIcon, *made_with) -> None:
        super().__init__(base, *made_with)
        self.base = base

    def badge(self, p: QPainter, rect: QRect, side: int, mode) -> None:
        """``side``: how big the icon is."""
        raise NotImplementedError

    def draw(self, p: QPainter, rect: QRect, mode, state) -> None:
        self.base.paint(p, rect, Qt.AlignmentFlag.AlignCenter, mode, state)
        self.badge(p, rect, min(rect.width(), rect.height()), mode)

    @staticmethod
    def tint(colour: str, mode) -> QColor:
        return QColor(shade(colour, 0.7) if mode == QIcon.Mode.Disabled else colour)


class FolderIconEngine(_PaintedEngine):
    def __init__(self, color: str) -> None:
        super().__init__(color)
        self.color = color

    def paint_icon(self, p: QPainter, r: QRectF, dim: bool) -> None:
        s = min(r.width(), r.height())
        x0 = r.x() + (r.width() - s) / 2
        y0 = r.y() + (r.height() - s) / 2
        base = QColor(shade(self.color, 0.6) if dim else self.color)

        def pt(fx, fy):
            return QPointF(x0 + s * fx, y0 + s * fy)
        radius = max(1.0, s * 0.05)
        # back plate with the tab
        back = QPainterPath()
        back.moveTo(pt(0.06, 0.24))
        back.quadTo(pt(0.06, 0.16), pt(0.14, 0.16))
        back.lineTo(pt(0.38, 0.16))
        back.lineTo(pt(0.46, 0.25))
        back.lineTo(pt(0.86, 0.25))
        back.quadTo(pt(0.94, 0.25), pt(0.94, 0.33))
        back.lineTo(pt(0.94, 0.80))
        back.lineTo(pt(0.06, 0.80))
        back.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(base.darker(135))
        p.drawPath(back)
        # front, with a soft vertical gradient
        front = QRectF(pt(0.06, 0.33), pt(0.94, 0.84))
        grad = QLinearGradient(front.topLeft(), front.bottomLeft())
        grad.setColorAt(0, base.lighter(112))
        grad.setColorAt(1, base)
        p.setBrush(grad)
        p.drawRoundedRect(front, radius, radius)
        if s >= 24:   # highlight line
            p.setPen(QPen(base.lighter(135), max(1.0, s / 64)))
            p.drawLine(pt(0.09, 0.355), pt(0.91, 0.355))


class FileIconEngine(_PaintedEngine):
    def __init__(self, band: str, label: str, page: str) -> None:
        super().__init__(band, label, page)
        self.band, self.label, self.page = band, label, page

    def paint_icon(self, p: QPainter, r: QRectF, dim: bool) -> None:
        s = min(r.width(), r.height())
        x0 = r.x() + (r.width() - s) / 2
        y0 = r.y() + (r.height() - s) / 2

        def pt(fx, fy):
            return QPointF(x0 + s * fx, y0 + s * fy)
        page = QColor(self.page)
        edge = page.darker(150)
        body = QPainterPath()
        body.moveTo(pt(0.2, 0.06))
        body.lineTo(pt(0.6, 0.06))
        body.lineTo(pt(0.82, 0.28))
        body.lineTo(pt(0.82, 0.94))
        body.lineTo(pt(0.2, 0.94))
        body.closeSubpath()
        p.setPen(QPen(edge, max(1.0, s / 48)))
        p.setBrush(page)
        p.drawPath(body)
        fold = QPainterPath()
        fold.moveTo(pt(0.6, 0.06))
        fold.lineTo(pt(0.6, 0.28))
        fold.lineTo(pt(0.82, 0.28))
        fold.closeSubpath()
        p.setBrush(edge)
        p.drawPath(fold)
        band = QColor(self.band)
        if dim:
            band = band.darker(130)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(band)
        p.drawRect(QRectF(pt(0.2, 0.58), pt(0.82, 0.80)))
        if s >= 32 and self.label:
            font = QFont(QApplication.font())
            font.setBold(True)
            font.setPixelSize(max(6, int(s * 0.14)))
            p.setFont(font)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(pt(0.2, 0.58), pt(0.82, 0.80)), Qt.AlignmentFlag.AlignCenter, self.label[:4].upper())


class SymbolIconEngine(_CachedEngine):
    """A line icon from ui/symbols.py, drawn in the current theme's colours -
    the desktop's icon set follows the DESKTOP theme, which may be light while
    PyExplorer is dark, and differs from one OS to the next. Colours are read
    at paint time, so a theme switch recolours every icon without rebuilding.

        normal      the palette colour ``tint`` ("fg", or "accent" for utility tabs)
        checked     the accent colour (toolbar toggles that are on)
        selected    the selection's text colour (highlighted menu rows)
        disabled    the dim text colour, faded

    With Settings -> Appearance -> Icons set to the desktop's icon theme, the
    desktop's icon (``native``) is used instead wherever the theme has one.
    """

    KEEP = 64

    def __init__(self, ctx, shape: str, native: QIcon, tint: str = "fg", force: bool = False) -> None:
        super().__init__(ctx, shape, native, tint, force)
        self.ctx = ctx
        self.shape = shape
        self.native = native
        self.tint = tint
        self.force = force                      # always ours (utility tab badges, the tab strip's "+")

    def _use_native(self) -> bool:
        return (not self.force and not self.native.isNull()
                and self.ctx.settings.get("appearance.icon_style", "line") == "system")

    def _color(self, mode, state) -> QColor:
        pal = self.ctx.theme.palette
        if mode == QIcon.Mode.Disabled:
            color = QColor(pal.get("fg_dim", "#888888"))
            color.setAlphaF(0.45)
            return color
        if mode == QIcon.Mode.Selected:
            return QColor(pal.get("select_fg", "#ffffff"))
        if state == QIcon.State.On:
            return QColor(pal.get("accent", "#3d8ee8"))
        return QColor(pal.get(self.tint, "#888888"))

    def look(self, mode, state) -> tuple:
        return (self._color(mode, state).rgba(),)

    def draw(self, p: QPainter, rect: QRect, mode, state) -> None:
        symbols.draw(p, QRectF(rect), self.shape, self._color(mode, state))

    def pixmap(self, size: QSize, mode, state) -> QPixmap:
        if self._use_native():
            return self.native.pixmap(size, mode, state)
        return super().pixmap(size, mode, state)

    def paint(self, painter: QPainter, rect: QRect, mode, state) -> None:
        if self._use_native():
            self.native.paint(painter, rect, Qt.AlignmentFlag.AlignCenter, mode, state)
        else:
            super().paint(painter, rect, mode, state)


def single_colour(image: QImage) -> Optional[str]:
    """The colour of a one-colour ("symbolic") icon, as "#rrggbb", or None if the
    picture has several colours (a normal, colourful icon) or is empty.

    Looks at the solid pixels only (edges of a one-colour icon are the same
    colour, just more transparent), sampling about 1,600 of them at any size."""
    img = image.convertToFormat(QImage.Format.Format_RGBA8888)      # bytes R, G, B, A on every platform
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return None
    data = img.constBits()
    data = data.tobytes() if hasattr(data, "tobytes") else bytes(data)
    stride = img.bytesPerLine()
    step = max(1, int((w * h / 1600) ** 0.5))
    rs, gs, bs = [], [], []
    for y in range(0, h, step):
        row = y * stride
        for x in range(0, w, step):
            i = row + 4 * x
            if data[i + 3] >= 128:
                rs.append(data[i])
                gs.append(data[i + 1])
                bs.append(data[i + 2])
    n = len(rs)
    if n < 4:
        return None
    means = [sum(c) / n for c in (rs, gs, bs)]
    # One colour: (nearly) every solid pixel is within a small distance of the average.
    far = sum(1 for r, g, b in zip(rs, gs, bs)
              if abs(r - means[0]) + abs(g - means[1]) + abs(b - means[2]) > 60)
    if far > n * 0.08:
        return None
    return "#{:02x}{:02x}{:02x}".format(*(round(v) for v in means))


class _DesktopIconEngine(_CachedEngine):
    """Base for icons of the desktop (``base``) that we keep or change."""

    def __init__(self, *made_with) -> None:
        super().__init__(*made_with)
        self.base: QIcon = made_with[-1]

    def look(self, mode, state) -> tuple:
        return (_mode_key(mode), _mode_key(state))

    def actualSize(self, size: QSize, mode, state) -> QSize:
        return self.base.actualSize(size, mode, state)

    def availableSizes(self, mode=QIcon.Mode.Normal, state=QIcon.State.Off):
        return self.base.availableSizes(mode, state)


class KeptIconEngine(_DesktopIconEngine):
    """An icon from the operating system, each picture asked for once and then kept.

    Qt doesn't keep the icons of files that have one of their own (programs, shortcuts,
    .ico files - on Windows it reads them out of the file every time it is asked), and
    PyExplorer asks on every repaint: a folder of programs, or every file in OneDrive (the
    Badges column shows OneDrive's own icon), was read again on every frame - a drag box
    over them lagged."""
    KEEP = 16

    def picture(self, size: QSize, mode, state) -> QPixmap:
        return self.base.pixmap(size, mode, state)


class ReadableIconEngine(_DesktopIconEngine):
    """A desktop icon (icon theme, Windows, macOS), kept visible on the theme's colours.

    The desktop's icons follow the DESKTOP's light or dark mode, not PyExplorer's
    theme. One-colour ("symbolic") icons - KDE's Breeze, GNOME's symbolic set, the
    Segoe Fluent glyphs Qt uses on Windows 11 - are drawn in a colour meant for the
    desktop's background: dark grey on a light desktop, which is black on black in
    a dark theme. On Windows, Qt draws its glyphs (drive, computer, trash...) in
    the palette's text colour but caches them by size only, so after switching
    from a light theme to a dark one they stay black. Such an icon is redrawn in
    the theme's text colour when it would be hard to see (as KDE itself does with
    its symbolic icons). Colourful icons and one-colour icons that already stand
    out are shown exactly as they are.
    """

    MIN_CONTRAST = 2.5          # WCAG asks 3:1 for icons; a little below so only real problems change
    KEEP = 32

    def __init__(self, ctx, base: QIcon) -> None:
        super().__init__(ctx, base)
        self.ctx = ctx
        self._ink: Optional[QColor] = None                # what the picture asked for now is drawn in
        self._verdict: Dict[tuple, Optional[str]] = {}    # (w, h) -> the icon's single colour, or None

    def _recolour_to(self, size: QSize, mode) -> Optional[QColor]:
        """The colour to draw the icon in, or None to leave it as it is."""
        key = (size.width(), size.height())
        if key not in self._verdict:
            normal = self.base.pixmap(size, QIcon.Mode.Normal, QIcon.State.Off)
            self._verdict[key] = single_colour(normal.toImage()) if not normal.isNull() else None
        colour = self._verdict[key]
        if colour is None:
            return None
        pal = self.ctx.theme.palette
        if mode == QIcon.Mode.Selected:
            backgrounds, ink = (pal.get("select", "#3d8ee8"),), pal.get("select_fg", "#ffffff")
        else:
            backgrounds = (pal.get("bg", "#ffffff"), pal.get("surface", "#ffffff"))
            ink = pal.get("fg", "#000000")
        if min(contrast(colour, b) for b in backgrounds) >= self.MIN_CONTRAST:
            return None
        if mode == QIcon.Mode.Disabled:
            dim = QColor(pal.get("fg_dim", "#888888"))
            dim.setAlphaF(0.45)
            return dim
        return QColor(ink)

    def look(self, mode, state) -> tuple:
        return (*super().look(mode, state), self._ink.rgba())

    def picture(self, size: QSize, mode, state) -> QPixmap:
        pm = QPixmap(self.base.pixmap(size, QIcon.Mode.Normal, state))
        p = QPainter(pm)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)   # keep the shape
        p.fillRect(pm.rect(), self._ink)
        p.end()
        return pm

    def pixmap(self, size: QSize, mode, state) -> QPixmap:
        self._ink = self._recolour_to(size, mode)
        return self.base.pixmap(size, mode, state) if self._ink is None else super().pixmap(size, mode, state)


class CloudBadgeEngine(_PaintedEngine):
    """A plain cloud shape: the badge used when the sync app's own icon is not available."""

    def paint_icon(self, p: QPainter, r: QRectF, dim: bool) -> None:
        s = min(r.width(), r.height())
        x0, y0 = r.x() + (r.width() - s) / 2, r.y() + (r.height() - s) / 2
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)        # overlapping shapes merge (no holes)
        path.addEllipse(QRectF(x0 + s * 0.06, y0 + s * 0.42, s * 0.36, s * 0.36))
        path.addEllipse(QRectF(x0 + s * 0.26, y0 + s * 0.20, s * 0.46, s * 0.46))
        path.addEllipse(QRectF(x0 + s * 0.56, y0 + s * 0.38, s * 0.38, s * 0.38))
        path.addRoundedRect(QRectF(x0 + s * 0.22, y0 + s * 0.52, s * 0.56, s * 0.26), s * 0.05, s * 0.05)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#8c95a6") if dim else QColor("#3d8fe0"))
        p.drawPath(path.simplified())


class CloudStateEngine(_CachedEngine):
    """A file/folder icon with a cloud-state badge in its bottom-left corner.

        ONLINE (cloud only): file icon faded, badge greyed out
        LOCAL  (downloaded): badge in full colour
        PINNED (always kept): full colour + a small dot
    """

    def __init__(self, base: QIcon, badge: QIcon, state: int, ring: str, dot: str) -> None:
        super().__init__(base, badge, state, ring, dot)
        self.base, self.badge, self.state, self.ring, self.dot = base, badge, state, ring, dot

    def draw(self, p: QPainter, rect: QRect, mode, state) -> None:
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        online = self.state == cloud.ONLINE
        if online:
            p.setOpacity(0.55)
        self.base.paint(p, rect, Qt.AlignmentFlag.AlignCenter, mode, state)
        p.setOpacity(1.0)
        s = min(rect.width(), rect.height())
        b = int(max(9, min(36, s * 0.36)))           # badge size: readable, never dominant
        badge_rect = QRect(rect.left(), rect.bottom() - b + 1, b, b)
        # a soft ring in the background colour keeps the badge readable on any icon
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.ring))
        p.drawEllipse(QRectF(badge_rect).adjusted(-1, -1, 1, 1))
        inner = badge_rect.adjusted(1, 1, -1, -1)
        badge_mode = QIcon.Mode.Disabled if online else QIcon.Mode.Normal
        if online:
            p.setOpacity(0.85)
        self.badge.paint(p, inner, Qt.AlignmentFlag.AlignCenter, badge_mode)
        p.setOpacity(1.0)
        if self.state == cloud.PINNED:
            paint_dot(p, badge_rect, b, self.ring, self.dot)


def paint_dot(p: QPainter, badge: QRect, side: float, ring: str, dot: str) -> None:
    """The small dot on a cloud badge (``side`` wide): "always kept on this device"."""
    d = max(4.0, side * 0.36)
    box = QRectF(badge.right() - d * 0.6, badge.top() - d * 0.2, d, d)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(ring))
    p.drawEllipse(box.adjusted(-1, -1, 1, 1))
    p.setBrush(QColor(dot))
    p.drawEllipse(box)


class NetworkBadgeEngine(_BadgeEngine):
    """An icon with a small globe in its bottom-right corner: "this is on another
    computer". Tabs on network shares use it (see BrowserTab.icon)."""

    def __init__(self, base: QIcon, fill: str, ring: str, mark: str) -> None:
        super().__init__(base, fill, ring, mark)
        self.fill, self.ring, self.mark = fill, ring, mark

    def badge(self, p: QPainter, rect: QRect, side: int, mode) -> None:
        b = max(9.0, min(40.0, side * 0.6))               # readable at 16 px, never dominant
        box = QRectF(rect.right() + 1 - b, rect.bottom() + 1 - b, b, b)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.ring))                     # a ring in the background colour keeps it apart
        p.drawEllipse(box.adjusted(-1, -1, 1, 1))
        p.setBrush(self.tint(self.fill, mode))
        p.drawEllipse(box)
        # the globe: an outline, a meridian and the equator
        p.setPen(QPen(QColor(self.mark), max(1.0, b / 10)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        c = box.center()
        r = b * 0.31
        p.drawEllipse(c, r, r)
        p.drawEllipse(c, r * 0.42, r)
        p.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))


# The pin, on the 16 x 16 grid (as ui/symbols.py "pin"): a head, a collar, the point.
PIN_HEAD = [(5.5, 1.75), (10.5, 1.75), (9.6, 3.2), (9.6, 6.6), (12, 9.3), (4, 9.3), (6.4, 6.6), (6.4, 3.2)]
PIN_POINT = ((8, 9.3), (8, 14.5))


class PinBadgeEngine(_BadgeEngine):
    """An icon with a pin in its top-right corner: "pinned to the top of its folder" (core/pins.py).
    The pin is filled in the accent colour, with a thin ring of the background around it so it
    stands out on any icon."""

    def __init__(self, base: QIcon, fill: str, ring: str) -> None:
        super().__init__(base, fill, ring)
        self.fill, self.ring = fill, ring

    def badge(self, p: QPainter, rect: QRect, side: int, mode) -> None:
        b = max(10.0, min(28.0, side * 0.45))            # readable at 16 px, modest on big icons
        x0, y0, k = rect.right() + 1 - b, rect.top(), b / 16.0

        def pt(x, y):
            return QPointF(x0 + x * k, y0 + y * k)
        head = QPainterPath(pt(*PIN_HEAD[0]))
        for xy in PIN_HEAD[1:]:
            head.lineTo(pt(*xy))
        head.closeSubpath()
        fill = self.tint(self.fill, mode)
        halo = QPen(QColor(self.ring), max(2.0, b * 0.2))
        halo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        halo.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(halo)                                    # the ring that keeps it apart from the icon
        p.setBrush(QColor(self.ring))
        p.drawPath(head)
        p.drawLine(pt(*PIN_POINT[0]), pt(*PIN_POINT[1]))
        point = QPen(fill, max(1.0, b * 0.1))
        point.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(point)
        p.drawLine(pt(*PIN_POINT[0]), pt(*PIN_POINT[1]))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPath(head)


class PodBadgeEngine(_BadgeEngine):
    """A folder with a pod in its corner - a capsule in the accent colour with three peas:
    a Pod, a folder of links (core/pods.py)."""

    def __init__(self, base: QIcon, fill: str, ring: str) -> None:
        super().__init__(base, fill, ring)
        self.fill, self.ring = fill, ring

    def badge(self, p: QPainter, rect: QRect, side: int, mode) -> None:
        w = max(10.0, min(34.0, side * 0.62))
        h = w * 0.52
        pod = QRectF(rect.right() + 1 - w, rect.bottom() + 1 - h - side * 0.04, w, h)
        p.setPen(QPen(QColor(self.ring), max(1.5, h * 0.18)))
        p.setBrush(self.tint(self.fill, mode))
        p.drawRoundedRect(pod, h / 2, h / 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.ring))
        r = h * 0.17
        for f in (0.27, 0.5, 0.73):
            p.drawEllipse(QPointF(pod.left() + pod.width() * f, pod.center().y()), r, r)


class TagIconEngine(_PaintedEngine):
    """A tag: a dot in its colour."""

    def __init__(self, colour: str) -> None:
        super().__init__(colour)
        self.colour = colour

    def paint_icon(self, p: QPainter, r: QRectF, dim: bool) -> None:
        d = min(r.width(), r.height()) * 0.62
        box = QRectF(r.center().x() - d / 2, r.center().y() - d / 2, d, d)
        p.setPen(QPen(QColor(shade(self.colour, 0.75)), max(1.0, d * 0.08)))
        p.setBrush(QColor(shade(self.colour, 0.7) if dim else self.colour))
        p.drawEllipse(box)


class TagDotsEngine(_BadgeEngine):
    """An icon with the dots of its tags down its left edge, from the top: at most three."""

    def __init__(self, base: QIcon, colours: tuple, ring: str) -> None:
        super().__init__(base, colours, ring)
        self.colours, self.ring = colours, ring

    def badge(self, p: QPainter, rect: QRect, side: int, mode) -> None:
        d = max(4.0, min(13.0, side * 0.24))
        p.setPen(Qt.PenStyle.NoPen)
        for n, colour in enumerate(self.colours):
            dot = QRectF(rect.left(), rect.top() + n * d * 1.05, d, d)
            p.setBrush(QColor(self.ring))
            p.drawEllipse(dot.adjusted(-1, -1, 1, 1))
            p.setBrush(self.tint(colour, mode))
            p.drawEllipse(dot)


# Git's marks (services/git.py): the palette's colour for each.
GIT_COLOURS = {"modified": "ansi_yellow", "new": "ok", "conflict": "error", "ignored": "fg_dim"}


def paint_git_mark(p: QPainter, box: QRectF, mark: str, ink: QColor, paper: QColor) -> None:
    """A disc with a sign in it: modified a dot, new a plus, conflict an exclamation mark. Ignored files are no
    news, and there can be many: only a thin ring with a stroke through it."""
    r, c = box.width() / 2, box.center()
    if mark == "ignored":
        p.setPen(QPen(ink, max(1.0, r * 0.2)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        r *= 0.78
        p.drawEllipse(c, r, r)
        p.drawLine(QPointF(c.x() - r * 0.7, c.y() + r * 0.7), QPointF(c.x() + r * 0.7, c.y() - r * 0.7))
        return
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ink)
    p.drawEllipse(c, r, r)
    if mark == "modified":
        p.setBrush(paper)
        p.drawEllipse(c, r * 0.36, r * 0.36)
        return
    pen = QPen(paper, max(1.2, r * 0.32))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    if mark == "new":
        p.drawLine(QPointF(c.x() - r * 0.5, c.y()), QPointF(c.x() + r * 0.5, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - r * 0.5), QPointF(c.x(), c.y() + r * 0.5))
    else:
        p.drawLine(QPointF(c.x(), c.y() - r * 0.52), QPointF(c.x(), c.y() + r * 0.1))
        p.drawPoint(QPointF(c.x(), c.y() + r * 0.55))


class GitIconEngine(_PaintedEngine):
    """Git's mark by itself, for the Badges column."""

    def __init__(self, mark: str, ink: str, paper: str) -> None:
        super().__init__(mark, ink, paper)
        self.mark, self.ink, self.paper = mark, ink, paper

    def paint_icon(self, p: QPainter, r: QRectF, dim: bool) -> None:
        d = min(r.width(), r.height()) * 0.84
        paint_git_mark(p, QRectF(r.center().x() - d / 2, r.center().y() - d / 2, d, d), self.mark,
                       QColor(shade(self.ink, 0.7) if dim else self.ink), QColor(self.paper))


class GitBadgeEngine(_BadgeEngine):
    """An icon with Git's mark in its bottom-left corner - or beside the cloud that is there already."""

    def __init__(self, base: QIcon, mark: str, ink: str, paper: str, beside: bool) -> None:
        super().__init__(base, mark, ink, paper, beside)
        self.mark, self.ink, self.paper, self.beside = mark, ink, paper, beside

    def badge(self, p: QPainter, rect: QRect, side: int, mode) -> None:
        b = max(8.0, min(22.0, side * 0.38))
        inset = side * 0.09 if side >= 40 else 0                 # (a big page is narrower than its square)
        box = QRectF(rect.left() + (b * 1.05 if self.beside else inset), rect.bottom() + 1 - b, b, b)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.paper))
        p.drawEllipse(box.adjusted(-1, -1, 1, 1))
        paint_git_mark(p, box, self.mark, self.tint(self.ink, mode), QColor(self.paper))


class SymbolBadgeEngine(_BadgeEngine):
    """An icon with a small line symbol on a tile in its bottom-right corner: the arrow of a link
    (like a shortcut's arrow on Windows) - e.g. every item in a Pod."""

    def __init__(self, base: QIcon, shape: str, ink: str, tile: str) -> None:
        super().__init__(base, shape, ink, tile)
        self.shape, self.ink, self.tile = shape, ink, tile

    def badge(self, p: QPainter, rect: QRect, side: int, mode) -> None:
        b = max(8.0, min(24.0, side * 0.42))
        tile = QRectF(rect.right() + 1 - b, rect.bottom() + 1 - b, b, b)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.tile))
        p.drawRoundedRect(tile, b * 0.2, b * 0.2)
        symbols.draw(p, tile.adjusted(b * 0.08, b * 0.08, -b * 0.08, -b * 0.08), self.shape, QColor(self.ink))


class IconProvider:
    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self._os = QFileIconProvider()
        self._mime = QMimeDatabase()
        self._folders: Dict[str, QIcon] = {}
        self._files: Dict[str, QIcon] = {}
        self._special: Dict[str, QIcon] = {}
        # Badged icons: a few per file TYPE, but one per FILE for thumbnails (each keeps its own
        # copy of the picture at the size shown) - so bounded by bytes, not by count.
        self._badged = IconCache(48 * 1024 * 1024)
        self._apps: Dict[str, QIcon] = {}
        self._per_file = IconCache(16 * 1024 * 1024, min_cost=16 * 1024)   # programs' own icons... (file())

    def os_icon(self, path: str) -> QIcon:
        """The operating system's icon for the file at ``path``, its pictures kept (KeptIconEngine)."""
        icon = self._os.icon(QFileInfo(path))
        return icon if icon.isNull() else QIcon(KeptIconEngine(icon))

    def clear(self) -> None:
        """Forget cached icons (after a theme change)."""
        self._folders.clear()
        self._files.clear()
        self._special.clear()
        self._badged.clear()

    def readable(self, icon: QIcon) -> QIcon:
        """A desktop icon, kept visible on the theme's colours (see ReadableIconEngine)."""
        return icon if icon.isNull() else QIcon(ReadableIconEngine(self.ctx, icon))

    def _with_badge(self, engine: type, base: QIcon, *look) -> QIcon:
        """``base`` with a badge, kept for the next time (until it is the oldest of too many)."""
        key = (engine, base.cacheKey(), *look)
        icon = self._badged.get(key)
        if icon is None:
            # (it keeps the picture of ``base`` alive, and its own one of the same size)
            icon = self._badged.put(key, QIcon(engine(base, *look)), 2 * pixels_cost(base))
        return icon

    def with_network_badge(self, base: QIcon) -> QIcon:
        """``base`` with a small globe in its corner: a place on another computer (tabs)."""
        pal = self.ctx.theme.palette
        return self._with_badge(NetworkBadgeEngine, base, pal.get("accent", "#3d8fe0"), pal.get("surface", "#ffffff"),
                                pal.get("accent_fg", "#ffffff"))

    def with_pin_badge(self, base: QIcon) -> QIcon:
        """``base`` with a pin in its corner: an item pinned to the top (core/pins.py)."""
        pal = self.ctx.theme.palette
        return self._with_badge(PinBadgeEngine, base, pal.get("accent", "#3d8fe0"), pal.get("bg", "#ffffff"))

    def with_link_badge(self, base: QIcon) -> QIcon:
        """``base`` with a link arrow in its corner: a link to an item kept elsewhere."""
        pal = self.ctx.theme.palette
        return self._with_badge(SymbolBadgeEngine, base, "link-arrow", pal.get("accent", "#3d8fe0"), pal.get("bg", "#ffffff"))

    def with_tag_dots(self, base: QIcon, colours: tuple) -> QIcon:
        """``base`` with the dots of its tags (core/tags.py)."""
        return self._with_badge(TagDotsEngine, base, colours[:3], self.ctx.theme.palette.get("bg", "#ffffff"))

    def _git_colours(self, mark: str) -> tuple:
        pal = self.ctx.theme.palette
        return pal.get(GIT_COLOURS[mark], "#888888"), pal.get("bg", "#ffffff")

    def git(self, mark: str) -> QIcon:
        """Git's mark of a changed file (services/git.py)."""
        icon = self._special.get("git:" + mark)
        if icon is None:
            icon = self._special["git:" + mark] = QIcon(GitIconEngine(mark, *self._git_colours(mark)))
        return icon

    def with_git_mark(self, base: QIcon, mark: str, beside: bool = False) -> QIcon:
        """``base`` with that mark in its corner. ``beside``: a cloud is there already."""
        return self._with_badge(GitBadgeEngine, base, mark, *self._git_colours(mark), beside)

    def tag(self, colour: str) -> QIcon:
        icon = self._special.get("tag:" + colour)
        if icon is None:
            icon = self._special["tag:" + colour] = QIcon(TagIconEngine(colour))
        return icon

    def app_icon(self) -> QIcon:
        """PyExplorer's own icon for windows and the taskbar: the folder, as plain pictures.
        Pictures, not a painted icon engine: the operating system asks for it at odd times
        (Windows converts it for the taskbar), and Qt keeps window icons alive until after
        Python has shut down."""
        engine = FolderIconEngine(self.ctx.theme.palette.get("folder", "#e3b04b"))
        icon = QIcon()
        for side in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
            icon.addPixmap(engine.pixmap(QSize(side, side), QIcon.Mode.Normal, QIcon.State.Off))
        return icon

    # -- folders -----------------------------------------------------------------
    def folder_color(self, path: str) -> str:
        return self.ctx.folder_colors.get(path) or self.ctx.theme.palette.get("folder", "#e3b04b")

    def folder(self, color: Optional[str] = None) -> QIcon:
        color = color or self.ctx.theme.palette.get("folder", "#e3b04b")
        icon = self._folders.get(color)
        if icon is None:
            icon = self._folders[color] = QIcon(FolderIconEngine(color))
        return icon

    def folder_for(self, path: str) -> QIcon:
        pods = getattr(self.ctx, "pods", None)
        if pods is not None and pods.is_pod(path):
            return self.pod_folder(self.folder_color(path))
        return self.folder(self.folder_color(path))

    def pod_folder(self, color: Optional[str] = None) -> QIcon:
        """A Pod's icon: the folder (in its colour) with a pod in its corner."""
        color = color or self.ctx.theme.palette.get("folder", "#e3b04b")
        pal = self.ctx.theme.palette
        return self._with_badge(PodBadgeEngine, self.folder(color), pal.get("accent", "#3d8fe0"), pal.get("bg", "#ffffff"))

    # -- special locations -----------------------------------------------------
    def special(self, kind: str) -> QIcon:
        """kind: computer | drive | removable | optical | phone | network | share | trash"""
        icon = self._special.get(kind)
        if icon is None:
            names = {"computer": ("computer", QFileIconProvider.IconType.Computer),
                     "drive": ("drive-harddisk", QFileIconProvider.IconType.Drive),
                     "removable": ("drive-removable-media", QFileIconProvider.IconType.Drive),
                     "network": ("network-server", QFileIconProvider.IconType.Network),
                     "optical": ("media-optical", QFileIconProvider.IconType.Drive),
                     "phone": ("phone", QFileIconProvider.IconType.Drive),
                     "share": ("folder-remote", QFileIconProvider.IconType.Network),
                     "trash": ("user-trash", QFileIconProvider.IconType.Trashcan)}
            theme_name, fallback = names.get(kind, names["drive"])
            icon = QIcon.fromTheme(theme_name)
            if icon.isNull():
                icon = self._os.icon(fallback)
            icon = self._special[kind] = self.readable(icon)
        return icon

    def for_kind(self, kind: str, path: str = "") -> QIcon:
        """Icon for a sidebar item / tab, by its kind."""
        if kind == "cloud":
            root = self.ctx.cloud.find(path) if path else None
            return self.cloud_app(root)
        if kind == "folder":
            return self.folder_for(path) if path else self.folder()
        return self.special(kind)

    # -- cloud ---------------------------------------------------------------------
    def cloud_app(self, root) -> QIcon:
        """The sync app's own icon, or a plain cloud.
        Windows/macOS: read from the installed program (root.app_path).
        Linux: from the icon theme, by the names in root.icon_names."""
        names = tuple(getattr(root, "icon_names", ()) or ()) if root is not None else ()
        key = root.app_path if (root is not None and root.app_path) else (names or "")
        icon = self._apps.get(key)
        if icon is None:
            icon = QIcon()
            if isinstance(key, str) and key and os.path.exists(key):
                icon = self.os_icon(key)
            for name in names:
                if not icon.isNull():
                    break
                if QIcon.hasThemeIcon(name):
                    icon = self.readable(QIcon.fromTheme(name))
            if icon.isNull():
                icon = QIcon(CloudBadgeEngine())
            self._apps[key] = icon
        return icon

    def with_cloud_badge(self, base: QIcon, base_key, root, state: int) -> QIcon:
        """``base`` with a cloud-state badge. ``base_key`` identifies base for caching."""
        key = (base_key, root.app_path if root else "", state)
        icon = self._badged.get(key)
        if icon is None:
            pal = self.ctx.theme.palette
            icon = QIcon(CloudStateEngine(base, self.cloud_app(root), state, pal.get("bg", "#ffffff"),
                                          pal.get("accent", "#3d8fe0")))
            self._badged.put(key, icon, 2 * pixels_cost(base))
        return icon

    def icon_key(self, entry: FileEntry):
        """A cache key matching what for_entry() returns."""
        kind = entry.extra.get("kind") if entry.extra else None
        if kind == "cloud":                 # cloud storage in the Computer view: its app's icon
            return ("cloud", entry.path)
        if kind and kind != "folder":
            return ("special", kind)
        if entry.is_dir:
            return ("folder", self.folder_color(entry.path))
        if "://" not in entry.path and entry.ext in PER_FILE_ICON_EXTS:
            return ("perfile", entry.path)
        return ("file", entry.ext, entry.category)

    # -- files -------------------------------------------------------------------
    def _painted_file(self, entry: FileEntry) -> QIcon:
        key = "painted:" + entry.category + ":" + entry.ext
        icon = self._files.get(key)
        if icon is None:
            band = CATEGORY_COLORS.get(entry.category, CATEGORY_COLORS["other"])
            icon = self._files[key] = QIcon(FileIconEngine(band, entry.ext, self.ctx.theme.palette.get("page", "#ffffff")))
        return icon

    def file(self, entry: FileEntry) -> QIcon:
        if not self.ctx.settings.get("appearance.system_icons", True):
            return self._painted_file(entry)
        local = "://" not in entry.path
        if local and entry.ext in PER_FILE_ICON_EXTS:
            # Its own icon (a program, a shortcut...): one per file, kept while it is unchanged.
            key = (entry.path, entry.mtime)
            icon = self._per_file.get(key)
            if icon is None:
                icon = self._per_file.put(key, self.os_icon(entry.path))
            return icon if not icon.isNull() else self._painted_file(entry)
        key = "sys:" + (entry.ext or ("" if local else "remote"))
        icon = self._files.get(key)
        if icon is None:
            icon = QIcon()
            if IS_LINUX or not local:
                mime = self._mime.mimeTypeForFile(entry.name, QMimeDatabase.MatchMode.MatchExtension)
                icon = QIcon.fromTheme(mime.iconName())
                if icon.isNull():
                    icon = QIcon.fromTheme(mime.genericIconName())
            elif local:
                icon = self._os.icon(QFileInfo(entry.path))   # first file of this type
            icon = self._painted_file(entry) if icon.isNull() else self.readable(icon)
            self._files[key] = icon
        return icon

    def for_entry(self, entry: FileEntry) -> QIcon:
        kind = entry.extra.get("kind") if entry.extra else None
        if kind and kind != "folder":
            return self.for_kind(kind, entry.path)
        if entry.is_dir:
            return self.folder_for(entry.path)
        return self.file(entry)

    # -- toolbar / menu icons ------------------------------------------------------
    def view_mode(self, mode: str) -> QIcon:
        """Icon for a view mode ("view-<mode>" in ui/symbols.py)."""
        theme_names = {"icons": "view-list-icons", "list": "view-list-text",
                       "details": "view-list-details", "tree": "view-list-tree"}
        shape = f"view-{mode}" if symbols.exists(f"view-{mode}") else "view-details"
        return self.symbol(shape, theme_names.get(mode, ""))

    def symbol(self, shape: str, theme_name: str = "", fallback: Optional[QStyle.StandardPixmap] = None,
               force: bool = False, tint: str = "fg") -> QIcon:
        """A line icon from ui/symbols.py in the theme's colours (see SymbolIconEngine).
        ``theme_name`` / ``fallback``: the desktop icon to use instead when Settings ->
        Appearance -> Icons asks for the desktop's icon theme (never with ``force``).
        ``tint``: the palette colour to draw with ("fg" or "accent")."""
        key = f"symbol:{shape}:{theme_name}:{force}:{tint}"
        icon = self._special.get(key)
        if icon is None:
            native = QIcon() if force else self.action(theme_name, fallback) if (theme_name or fallback) else QIcon()
            icon = self._special[key] = QIcon(SymbolIconEngine(self.ctx, shape, native, tint, force))
        return icon

    def action(self, theme_name: str, fallback: Optional[QStyle.StandardPixmap] = None) -> QIcon:
        """Icon-theme icon by name; else Qt's built-in ``fallback`` (or no icon)."""
        key = "action:" + theme_name
        icon = self._special.get(key)
        if icon is None:
            icon = QIcon.fromTheme(theme_name)
            if icon.isNull() and fallback is not None:
                icon = QApplication.style().standardIcon(fallback)
            icon = self._special[key] = self.readable(icon)
        return icon
