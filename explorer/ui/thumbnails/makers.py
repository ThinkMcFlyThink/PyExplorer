"""
What makes each kind of file's thumbnail - one entry per kind (core/thumbnail_kinds.py lists the kinds
for Settings: one switch each).

    Maker(kind, exts, make, look="", slow=True, needs=None, keep=..., reads=...)

``make(path, pixels, token)`` runs in a worker thread and returns the picture - a QImage, an encoded
picture (bytes), the path of a picture file - or None when the file has none. ``pixels``: the size it
is made at (one of the standard sizes kept on disk); bigger is fine, it is shrunk. ``token`` is a
CancelToken, for tools.run(). It may raise: the file then shows its type's icon.

``look`` dresses it (looks.py), ``slow`` runs it apart from the quick ones (it never holds up a
photo), ``needs`` says whether the programs it needs are there, ``keep(file_size)`` whether it is
worth keeping on disk, ``reads(ext)`` whether that kind of file can be read at all (asked in the
worker thread, if finding out takes a while).

Adding a format to a kind is a line in its maker; a new kind is a Maker here and a Kind there.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, Dict, FrozenSet, List

from ...services.metadata import audio_covers, books, documents, media, raw_previews, tools
from . import drawn, pdf_pages, pictures

MAX_PICTURE_BYTES = 80 * 1024 * 1024       # bigger pictures aren't decoded (a 500 MB scan, a panorama): as Settings says
KEEP_PICTURES_FROM = 1024 * 1024           # photos smaller than this are quicker to read than a kept thumbnail


def _always() -> bool:
    return True


def _keep_all(_size: int) -> bool:
    return True


def _reads_all(_ext: str) -> bool:
    return True


@dataclass(frozen=True)
class Maker:
    kind: str
    exts: FrozenSet[str]
    make: Callable[[str, int, Any], Any]
    look: str = ""
    slow: bool = True
    needs: Callable[[], bool] = _always
    keep: Callable[[int], bool] = _keep_all
    reads: Callable[[str], bool] = _reads_all


# -- the makers ----------------------------------------------------------------------------------------
def _picture(path: str, pixels: int, _token) -> Any:
    if os.path.getsize(path) > MAX_PICTURE_BYTES:
        return None
    return pictures.read(path, pixels)


def _raw(path: str, pixels: int, _token) -> Any:
    found = raw_previews.embedded_preview(path, pixels)
    return pictures.read(found[0], pixels, found[1]) if found else None


def _music(path: str, pixels: int, token) -> Any:
    try:
        cover = audio_covers.embedded_cover(path)
    except audio_covers.NotRead:                         # (WMA, APE...: FFmpeg reads those)
        cover = media.cover_art(path, token) if tools.which("ffmpeg") else None
    except (OSError, ValueError, IndexError):
        cover = None
    return cover or audio_covers.folder_cover(path)


def _book(path: str, pixels: int, token) -> Any:
    ext = path.rsplit(".", 1)[-1].lower()
    if ext in ("epub", "kepub"):
        with open(path, "rb") as fh:
            return books.epub_cover(fh)
    if ext in ("mobi", "azw", "azw3", "prc"):
        with open(path, "rb") as fh:
            return books.mobi_cover(fh)
    return books.comic_cover(path, ext, token)


def _document(path: str, pixels: int, _token) -> Any:
    ext = path.rsplit(".", 1)[-1].lower()
    if ext in PDF_EXTS:
        return pdf_pages.first_page(path, fit=pixels)
    with open(path, "rb") as fh:
        return documents.saved_preview(fh, ext)


PDF_EXTS = frozenset({"pdf", "ai"})
FONT_EXTS = frozenset({"ttf", "otf", "ttc", "otc", "woff", "woff2", "dfont"})
BOOK_EXTS = frozenset({"epub", "kepub", "mobi", "azw", "azw3", "prc", "cbz", "cbr", "cb7", "cbt"})


@lru_cache(maxsize=1)
def makers() -> List[Maker]:
    """Every maker (built when first asked: which pictures can be read depends on Qt and Pillow)."""
    return [
        Maker("pictures", pictures.picture_exts(), _picture, slow=False,
              keep=lambda size: size >= KEEP_PICTURES_FROM, reads=pictures.can_read),
        Maker("raw", raw_previews.RAW_EXTS, _raw),
        Maker("videos", frozenset(media.VIDEO_EXTS), lambda path, px, token: media.video_thumbnail(path, px, token),
              look="film", needs=lambda: bool(tools.which("ffmpeg") and tools.which("ffprobe"))),
        Maker("music", frozenset(media.AUDIO_EXTS), _music),
        Maker("books", BOOK_EXTS, _book, look="page"),
        Maker("documents", PDF_EXTS | frozenset(documents.SAVED_PREVIEWS), _document, look="page"),
        Maker("fonts", FONT_EXTS, lambda path, px, _token: drawn.font_sample(path, px), look="page", slow=False),
    ]


def by_extension(enabled: Callable[[str], bool]) -> Dict[str, Maker]:
    """The maker of each extension, of the kinds ``enabled(kind)`` says yes to (and whose programs are there).
    (Were two kinds to claim one, the one listed first would make it.)"""
    out: Dict[str, Maker] = {}
    for maker in makers():
        if not enabled(maker.kind) or not maker.needs():
            continue
        for ext in maker.exts:
            if maker.kind == "documents" and ext in PDF_EXTS and not pdf_pages.can_draw():
                continue
            out.setdefault(ext, maker)
    return out


def abilities() -> str:
    """What can be read here, as words: files that gave no picture are tried again when this changes
    (FFmpeg installed, Pillow upgraded...)."""
    return " ".join([*pictures.abilities(), *(p for p in ("ffmpeg", "ffprobe", "7z", "7za", "unrar", "pdftoppm")
                                                         if tools.which(p)), f"qtpdf={pdf_pages.can_draw()}"])
