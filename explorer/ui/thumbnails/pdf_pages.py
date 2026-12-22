"""
The first page of a PDF, as a picture - for thumbnails and the Info panel's preview.

Qt's PDF module does one thing at a time. A thread that asks it for something meanwhile waits inside Qt, and everything
else in Python waits with it, the window too. Hence ``in_turn``: whoever uses the module holds it.
"""
from __future__ import annotations

import threading
from functools import lru_cache
from typing import Optional

from PySide6.QtCore import QSize, QSizeF
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from ...services.metadata import tools

in_turn = threading.Lock()


@lru_cache(maxsize=1)
def qt_pdf():
    """Qt's PDF module (its QPdfDocument), or None. To be used ``with in_turn``."""
    try:
        from PySide6.QtPdf import QPdfDocument
        return QPdfDocument
    except ImportError:
        return None


def can_draw() -> bool:
    return bool(qt_pdf() or tools.which("pdftoppm"))


def first_page(path: str, width: int = 640, fit: int = 0) -> Optional[QImage]:
    """Worker thread: ``width`` wide - or, with ``fit``, as big as fits in a ``fit`` x ``fit`` square (thumbnails)."""
    if qt_pdf() is not None:
        with in_turn:
            return _by_reader(path, width, fit) if _reads_pages() else _by_document(path, width, fit)
    exe = tools.which("pdftoppm")
    if exe:
        from .pictures import read
        data = tools.run([exe, "-jpeg", "-f", "1", "-l", "1", "-scale-to", str(fit or width), path], timeout=15)
        return read(data, fit or width) if data else None
    return None


@lru_cache(maxsize=1)
def _reads_pages() -> bool:
    return any(bytes(f) == b"pdf" for f in QImageReader.supportedImageFormats())


def _size(page: QSizeF, width: int, fit: int) -> QSize:
    if fit and page.height() > page.width():                             # (upright: as tall as fits)
        return QSize(max(1, round(fit * page.width() / page.height())), fit)
    width = fit or width
    return QSize(width, max(1, round(width * page.height() / page.width())))


def _by_reader(path: str, width: int, fit: int) -> Optional[QImage]:
    """Qt draws the page while the rest of the app goes on."""
    reader = QImageReader(path, b"pdf")
    page = QSizeF(reader.size())
    if page.isEmpty():
        return None
    reader.setBackgroundColor(QColor("white"))                           # (a PDF's page is see-through: paper is white)
    reader.setScaledSize(_size(page, width, fit))
    image = reader.read()
    return None if image.isNull() else image.convertToFormat(QImage.Format.Format_RGB32)


def _by_document(path: str, width: int, fit: int) -> Optional[QImage]:
    """The same where Qt's reader for PDF pages is a package of its own that isn't there (some Linux systems). While
    QPdfDocument draws, a tenth to a quarter of a second for each page, the window stands still."""
    doc = qt_pdf()(None)
    try:
        if doc.load(path) != qt_pdf().Error.None_ or doc.pageCount() < 1 or doc.pagePointSize(0).isEmpty():
            return None
        image = doc.render(0, _size(doc.pagePointSize(0), width, fit))
    finally:
        doc.close()
    if image.isNull():
        return None
    page = QImage(image.size(), QImage.Format.Format_RGB32)
    page.fill(QColor("white"))
    painter = QPainter(page)
    painter.drawImage(0, 0, image)
    painter.end()
    return page
