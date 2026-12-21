"""
Thumbnails that are drawn rather than read: a font's "Aa" (in the font itself).

The font is read with QRawFont - never added to the application's fonts (it would turn up in the
font lists) - and its letters are drawn as outlines, which works in worker threads.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QByteArray, QPointF
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QRawFont

MAX_FONT_BYTES = 64 * 1024 * 1024
# What to show: "Aa", or for a font without Latin letters, a sample in its own script.
SAMPLES = ("Aa", "Аа", "Αα", "永", "あ", "한", "אב", "اب", "क", "ก", "ა", "Ա", "12")


def font_sample(path: str, pixels: int) -> Optional[QImage]:
    with open(path, "rb") as fh:
        data = fh.read(MAX_FONT_BYTES + 1)
    if len(data) > MAX_FONT_BYTES:
        return None
    raw = QRawFont(QByteArray(data), 100, QFont.HintingPreference.PreferNoHinting)
    if not raw.isValid():
        return None
    shape = None
    for sample in SAMPLES:
        glyphs = raw.glyphIndexesForString(sample)
        if glyphs and all(glyphs):                       # (0: the font has no such letter)
            shape = QPainterPath()
            x = 0.0
            for glyph, advance in zip(glyphs, raw.advancesForGlyphIndexes(glyphs)):
                shape.addPath(raw.pathForGlyph(glyph).translated(x, 0))
                x += advance.x()
            if not shape.isEmpty():
                break
            shape = None
    if shape is None:
        return None
    image = QImage(pixels, pixels, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    box = shape.boundingRect()
    scale = pixels * 0.7 / max(box.width(), box.height(), 1.0)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(QPointF(pixels / 2, pixels / 2))
    p.scale(scale, scale)
    p.translate(-box.center())
    p.fillPath(shape, QColor(24, 24, 24))
    p.end()
    return image
