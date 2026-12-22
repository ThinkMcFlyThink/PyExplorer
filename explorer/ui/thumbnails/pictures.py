"""
Reading pictures, at the size they are shown - for thumbnails and the Info panel's preview.

Qt first: it is quick, and decodes a JPEG straight at the small size. Then Pillow (optional:
``pip install pillow``), for what Qt can't read: AVIF, JPEG 2000, Photoshop, DDS... and HEIC or
JPEG XL when their Pillow plugins are installed (pillow-heif, pillow-jxl-plugin).

    read(path or bytes, pixels, orientation=0)   a QImage no bigger than pixels x pixels, or None
    picture_exts()                               the extensions worth a try, here
    can_read(ext)                                does Qt or Pillow read them? (For worker threads: Pillow has to load
                                                 all its plugins to say, 40 ms.)

Only QImage and QImageReader are used: safe in worker threads.
"""
from __future__ import annotations

import io
import logging
from functools import lru_cache
from importlib import import_module
from importlib.util import find_spec
from typing import FrozenSet, List, Optional, Union

from PySide6.QtCore import QBuffer, QByteArray, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QTransform

from ...core.pace import give_way

log = logging.getLogger(__name__)

# Extensions that are pictures (Qt and Pillow also read formats that are documents or videos - PDF,
# MPEG - or need other programs: those aren't pictures here).
PICTURE_EXTS = frozenset(
    "png apng jpg jpeg jfif jpe gif bmp dib webp tif tiff ico cur icns svg svgz avif avifs heic heif hif jxl "
    "jp2 j2k jpf jpx jpm j2c jpc psd tga dds qoi pcx xpm xbm pbm pgm ppm pnm pfm sgi rgb rgba bw ras wbmp".split())
PLUGINS = (("pillow_heif", "register_heif_opener"), ("pillow_avif", ""), ("pillow_jxl", ""))      # Pillow's, if installed


@lru_cache(maxsize=1)
def qt_formats() -> FrozenSet[str]:
    formats = {bytes(f).decode().lower() for f in QImageReader.supportedImageFormats()}
    if "jpeg" in formats:
        formats |= {"jpg", "jfif", "jpe"}
    if "tiff" in formats:
        formats.add("tif")
    return frozenset(formats & PICTURE_EXTS)


@lru_cache(maxsize=1)
def pillow_formats() -> FrozenSet[str]:
    """What Pillow reads here, with whichever of its plugins are installed."""
    try:
        from PIL import Image
    except ImportError:
        return frozenset()
    for plugin, register in PLUGINS:
        try:
            module = __import__(plugin)
            if register:
                getattr(module, register)()
        except Exception:  # noqa: BLE001 - a missing or broken plugin just means fewer formats
            pass
    for name in getattr(Image, "_plugins", ()):          # (what init() loads: forty modules, with turns for the window in between)
        give_way()
        try:
            import_module(f"PIL.{name}")
        except ImportError:
            pass
    Image.init()
    return frozenset(e.lstrip(".").lower() for e in Image.registered_extensions()) & PICTURE_EXTS


def picture_exts() -> FrozenSet[str]:
    return PICTURE_EXTS if find_spec("PIL") is not None else qt_formats()


def can_read(ext: str) -> bool:
    return ext in qt_formats() or ext in pillow_formats()


def abilities() -> List[str]:
    """What there is to read pictures with, as words (makers.abilities)."""
    words = sorted(qt_formats())
    if find_spec("PIL") is not None:
        import PIL
        words += [f"pillow={PIL.__version__}", *(plugin for plugin, _register in PLUGINS if find_spec(plugin) is not None)]
    return words


def read(source: Union[str, bytes], pixels: int, orientation: int = 0) -> Optional[QImage]:
    """A picture (a file's path, or its bytes) shrunk to fit ``pixels`` x ``pixels`` (never enlarged).
    ``orientation``: EXIF 1-8 to apply when the picture's own says nothing (camera RAW previews)."""
    image = _read_qt(source, pixels, orientation)
    if image is None and pillow_formats():
        image = _read_pillow(source, pixels)
    if image is None:
        return None
    return fit(image, pixels)


def fit(image: QImage, pixels: int) -> QImage:
    if image.width() > pixels or image.height() > pixels:
        return image.scaled(pixels, pixels, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return image


def _read_qt(source, pixels: int, orientation: int) -> Optional[QImage]:
    buf = None
    if isinstance(source, (bytes, bytearray)):
        buf = QBuffer()
        buf.setData(QByteArray(bytes(source)))
        buf.open(QBuffer.OpenModeFlag.ReadOnly)
        reader = QImageReader(buf)
    else:
        reader = QImageReader(str(source))
    reader.setAutoTransform(not orientation)            # (camera rotation, from the picture's EXIF)
    size = reader.size()
    if size.isValid() and size.width() > 0 and (size.width() > pixels or size.height() > pixels):
        reader.setScaledSize(size.scaled(QSize(pixels, pixels), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    del buf
    if image.isNull():
        return None
    return oriented(image, orientation) if orientation else image


def oriented(image: QImage, orientation: int) -> QImage:
    """The picture turned as EXIF orientation 2-8 says."""
    if orientation in (2, 5, 7):
        image = image.flipped(Qt.Orientation.Horizontal) if hasattr(image, "flipped") else image.mirrored(True, False)
    elif orientation == 4:
        image = image.flipped(Qt.Orientation.Vertical) if hasattr(image, "flipped") else image.mirrored(False, True)
    turn = {3: 180, 5: 270, 6: 90, 7: 90, 8: 270}.get(orientation)
    return image.transformed(QTransform().rotate(turn)) if turn else image


def _read_pillow(source, pixels: int) -> Optional[QImage]:
    from PIL import Image, ImageOps
    try:
        img = Image.open(io.BytesIO(bytes(source)) if isinstance(source, (bytes, bytearray)) else str(source))
        with img:
            img.draft("RGB", (pixels, pixels))           # (JPEG: decodes at a fraction of the size)
            img.thumbnail((pixels, pixels))
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGBA")
            data = img.tobytes("raw", "RGBA")
            return QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888).copy()
    except Exception:  # noqa: BLE001 - not a picture Pillow knows, or a damaged one
        log.debug("Pillow could not read %s", source if isinstance(source, str) else "a picture", exc_info=True)
        return None
