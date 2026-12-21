"""
How a thumbnail is dressed, by what it shows - drawn on it at the size it is shown, after the
plain picture was kept on disk (other apps share those):

    "page"   a sheet of paper: white where the picture is see-through, a thin edge all round
             (documents, book covers, fonts)
    "film"   the sprocket holes of a film strip down both sides (videos), from 64 px up
    ""       the picture as it is (photos, album art)
"""
from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPen

FILM_FROM = 64                              # (device pixels, on the longer side)


def dress(image: QImage, look: str) -> QImage:
    if look == "page":
        return _page(image)
    if look == "film" and max(image.width(), image.height()) >= FILM_FROM:
        return _film(image)
    return image


def _page(image: QImage) -> QImage:
    sheet = QImage(image.size(), QImage.Format.Format_RGB32)
    sheet.setDevicePixelRatio(image.devicePixelRatio())
    sheet.fill(QColor("white"))
    p = QPainter(sheet)
    p.drawImage(0, 0, image)
    p.setPen(QPen(QColor(0, 0, 0, 60), 0))               # (0: one device pixel, whatever the scale)
    w, h = image.width() / image.devicePixelRatio(), image.height() / image.devicePixelRatio()
    p.drawRect(QRectF(0, 0, w - 1 / image.devicePixelRatio(), h - 1 / image.devicePixelRatio()))
    p.end()
    return sheet


def _film(image: QImage) -> QImage:
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    w, h = image.width(), image.height()
    band = max(4, round(max(w, h) * 0.06))              # (device pixels: drawn without the scale)
    hole_w, hole_h = band * 0.5, band * 0.42
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.resetTransform()
    p.scale(1 / image.devicePixelRatio(), 1 / image.devicePixelRatio())
    for x in (0, w - band):
        p.fillRect(QRectF(x, 0, band, h), QColor(14, 14, 16, 235))
        y = band * 0.35
        while y + hole_h <= h:
            p.setPen(QPen(QColor(0, 0, 0, 0), 0))
            p.setBrush(QColor(238, 238, 238, 215))
            p.drawRoundedRect(QRectF(x + (band - hole_w) / 2, y, hole_w, hole_h), hole_w * 0.25, hole_w * 0.25)
            y += band * 0.95
    p.end()
    return image
