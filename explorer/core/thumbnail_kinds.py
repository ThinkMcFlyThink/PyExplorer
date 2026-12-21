"""
The kinds of file that show a thumbnail instead of their type's icon - one switch each in Settings
(``thumbnails.<key>``, on by default). What makes each kind's pictures is in ui/thumbnails/makers.py.

Adding a kind: a line here, and its makers there.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    help: str
    keywords: str = ""


KINDS = (
    Kind("pictures", "Pictures", "Photos and images. AVIF, JPEG 2000 and Photoshop files need Pillow; HEIC needs "
         "pillow-heif too.", "image photo avif heic webp psd"),
    Kind("raw", "Camera RAW photos", "The preview the camera stores inside CR2, CR3, NEF, ARW, DNG, RAF, ORF and other "
         "RAW files.", "nikon canon sony fuji olympus panasonic"),
    Kind("videos", "Videos", "The cover a video carries, or else a picture from 10% into it. Needs FFmpeg.",
         "movie film frame poster ffmpeg"),
    Kind("music", "Music", "The album art inside the file, or else the folder's cover.jpg or folder.jpg.",
         "album art cover audio mp3 flac"),
    Kind("books", "Books and comics", "The covers of EPUB and Kindle books and of comic books (CBR and CB7 need "
         "7-Zip).", "epub mobi azw cbz cbr ebook"),
    Kind("documents", "Documents", "The first page of PDFs, and the preview office apps save in their files "
         "(Word, Excel, PowerPoint, LibreOffice, Pages, Krita…).", "pdf docx odt office"),
    Kind("fonts", "Fonts", "“Aa” in the font itself.", "ttf otf typeface"),
)
