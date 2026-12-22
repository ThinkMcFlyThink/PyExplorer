"""
Thumbnails kept on disk - the freedesktop.org Thumbnail Managing Standard, which GNOME's Files,
Dolphin, Thunar and others follow. On Linux the folder is shared (~/.cache/thumbnails): what one
of them made shows here at once, and the other way round. (Elsewhere: a folder of our own, laid
out the same way - core/paths.thumbnails_dir.)

    <root>/normal/<md5>.png      at most 128 x 128        <root>/x-large/   512
    <root>/large/<md5>.png       256                      <root>/xx-large/  1024
    <root>/fail/pyexplorer-<what we can read>/<md5>.png   files that have no picture

<md5> is the MD5 of the file's URI, escaped exactly as GLib escapes it (or the other apps' thumbnails
would never be found). Each PNG says which file it shows and when that file was last changed
(Thumb::URI, Thumb::MTime): a file changed since gets a new one.
"""
from __future__ import annotations

import hashlib
import logging
import os
import struct
import tempfile
import zlib
from typing import BinaryIO, Dict, Optional, Tuple
from urllib.parse import quote

from PySide6.QtGui import QImage, QImageReader, QImageWriter

log = logging.getLogger(__name__)

SIZES = (("normal", 128), ("large", 256), ("x-large", 512), ("xx-large", 1024))
MAX_THUMBNAIL_BYTES = 16 * 1024 * 1024      # a kept thumbnail bigger than this isn't one
# The characters GLib leaves as they are in a file URI's path (g_filename_to_uri); all else is %XX.
_GLIB_SAFE = "!$&'()*+,-./:=@_~"


def file_uri(path: str) -> str:
    """``file:///...`` for a path, escaped as GLib does."""
    path = os.path.abspath(path)
    if os.name == "nt":                                  # file:///C:/Users/...
        return "file:///" + quote(path.replace("\\", "/").encode("utf-8"), safe=_GLIB_SAFE)
    return "file://" + quote(os.fsencode(path), safe=_GLIB_SAFE)


def png_texts(png: BinaryIO) -> Dict[str, str]:
    """The text chunks before a PNG's picture: {"Thumb::URI": ..., "Thumb::MTime": ...}. (Read here: Qt's
    QImageReader.text() cuts keys at their first colon, so "Thumb::URI" can't be asked for there.)"""
    texts: Dict[str, str] = {}
    png.seek(8)
    while len(head := png.read(8)) == 8:
        length, kind = struct.unpack(">I4s", head)
        if kind == b"IDAT" or kind == b"IEND":
            break
        body = png.read(length)
        png.seek(4, os.SEEK_CUR)                         # (its checksum)
        key, _, rest = body.partition(b"\0")
        try:
            if kind == b"tEXt":
                texts[key.decode("latin-1")] = rest.decode("latin-1")
            elif kind == b"zTXt" and rest[:1] == b"\0":
                texts[key.decode("latin-1")] = zlib.decompress(rest[1:]).decode("latin-1")
            elif kind == b"iTXt":                        # compressed?, method, language, translated key, text
                compressed, rest = rest[:1] == b"\1", rest[2:]
                _lang, _, rest = rest.partition(b"\0")
                _key, _, text = rest.partition(b"\0")
                texts[key.decode("latin-1")] = (zlib.decompress(text) if compressed else text).decode("utf-8")
        except (UnicodeDecodeError, zlib.error):
            pass
    return texts


def same_mtime(stored: str, mtime: float) -> bool:
    """Thumb::MTime against the file's: whole seconds, as the standard says - or, as GNOME writes them now,
    seconds and microseconds ("1709472912.123456"), compared to the microsecond (give or take rounding)."""
    seconds, _, fraction = stored.strip().partition(".")
    if not seconds.isdigit() or int(seconds) != int(mtime):
        return False
    if not fraction:
        return True
    if not fraction.isdigit():
        return False
    return abs(int(fraction[:6].ljust(6, "0")) - round((mtime - int(mtime)) * 1_000_000)) <= 2


def bucket(pixels: int) -> Tuple[str, int]:
    """The smallest of the standard sizes that holds ``pixels``."""
    return next(((name, size) for name, size in SIZES if pixels <= size), SIZES[-1])


class DiskCache:
    def __init__(self, root: str, abilities: str = "") -> None:
        """``abilities``: what we can read (FFmpeg there or not...). Files that gave no picture are
        remembered per set of abilities: installing a program tries them again."""
        self.root = root
        self.fail_dir = os.path.join(root, "fail", "pyexplorer-" + hashlib.md5(abilities.encode()).hexdigest()[:8])

    def keeps(self, path: str) -> bool:
        """Not the thumbnails themselves (the standard says so: it would never end)."""
        return not os.path.abspath(path).startswith(os.path.abspath(self.root) + os.sep)

    def _name(self, path: str) -> Tuple[str, str]:
        uri = file_uri(path)
        return uri, hashlib.md5(uri.encode("utf-8")).hexdigest() + ".png"

    def load(self, path: str, mtime: float, pixels: int) -> Optional[QImage]:
        """A kept thumbnail of this file as it is now, at least ``pixels`` big (or the file's whole picture
        if that is smaller); None if there is none."""
        uri, name = self._name(path)
        first = SIZES.index(bucket(pixels))
        for folder, _size in SIZES[first:]:
            image = self._read(os.path.join(self.root, folder, name), uri, mtime)
            if image is not None:
                return image
        return None

    def failed(self, path: str, mtime: float) -> bool:
        uri, name = self._name(path)
        return self._read(os.path.join(self.fail_dir, name), uri, mtime) is not None

    @staticmethod
    def _read(file: str, uri: str, mtime: float) -> Optional[QImage]:
        try:
            with open(file, "rb") as fh:
                texts = png_texts(fh) if os.fstat(fh.fileno()).st_size <= MAX_THUMBNAIL_BYTES else {}
        except OSError:
            return None
        if texts.get("Thumb::URI") != uri or not same_mtime(texts.get("Thumb::MTime", ""), mtime):
            return None                                  # another file's (a different spelling), or old
        image = QImageReader(file, b"png").read()        # (QImage.fromData would keep everything waiting meanwhile)
        return None if image.isNull() else image

    def save(self, path: str, mtime: float, file_size: int, image: QImage, pixels: int) -> None:
        """Keep a thumbnail made for ``pixels``, at that size's standard size (a picture smaller than it is
        kept there as it is: it is all there is)."""
        self._write(os.path.join(self.root, bucket(pixels)[0]), path, mtime, file_size, image)

    def save_failure(self, path: str, mtime: float) -> None:
        mark = QImage(1, 1, QImage.Format.Format_ARGB32)
        mark.fill(0)
        self._write(self.fail_dir, path, mtime, 0, mark)

    def _write(self, folder: str, path: str, mtime: float, file_size: int, image: QImage) -> None:
        uri, name = self._name(path)
        image = QImage(image)
        image.setText("Thumb::URI", uri)
        image.setText("Thumb::MTime", str(int(mtime)))
        if file_size:
            image.setText("Thumb::Size", str(file_size))
        image.setText("Software", "PyExplorer")
        try:
            os.makedirs(folder, mode=0o700, exist_ok=True)
            fd, temp = tempfile.mkstemp(prefix=name + ".", suffix=".tmp", dir=folder)    # (made 0600: thumbnails
            os.close(fd)                                                                  # show what files hold)
            writer = QImageWriter(temp, b"png")
            if writer.write(image):
                os.replace(temp, os.path.join(folder, name))     # (whole, or not at all: others read these too)
            else:
                os.unlink(temp)
        except OSError:
            log.debug("Couldn't keep the thumbnail of %s", path, exc_info=True)
