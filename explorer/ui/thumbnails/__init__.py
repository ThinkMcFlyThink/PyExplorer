"""
Thumbnails - a picture of what is in a file, shown instead of its type's icon: in the Icons view, and in
the other views, when the icons are big enough (Settings -> Views -> Thumbnails; ui/views/base.py: THUMBNAILS_FROM).

    provider.py     ThumbnailProvider: made once per file and size, remembered, never in the UI thread
    makers.py       what makes each kind's picture - one entry per kind (photos, RAW, videos, music,
                    books, documents, fonts); the kinds and their switches: core/thumbnail_kinds.py
    pictures.py     reading pictures: Qt, then Pillow for what Qt can't (AVIF, HEIC, JPEG 2000...)
    pdf_pages.py    a PDF's first page
    drawn.py        a font's "Aa"
    looks.py        a page's edge, a film strip's holes
    disk_cache.py   the ones kept on disk (the freedesktop.org standard: shared with other apps on Linux)

The covers, frames and saved previews themselves are read by services/metadata (books, documents,
media, audio_covers, raw_previews) - the same code the Info panel uses.
"""
from .provider import ThumbnailProvider

__all__ = ["ThumbnailProvider"]
