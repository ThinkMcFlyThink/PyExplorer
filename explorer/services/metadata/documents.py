"""
Office documents - Word / Excel / PowerPoint (OOXML) and LibreOffice /
OpenDocument. Both are ZIP files with small XML files describing the
document, so only Python's standard library is needed:

    title, author, last edited by, dates, revision, application,
    pages / words / characters / slides / sheet names,
    and the thumbnail the office app saved inside (when it did).

saved_preview() reads only that picture - of these and of a few other apps' files (thumbnails).
"""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Dict, Optional

from ...core.formatting import human_time
from . import tools
from .base import Info, InfoProvider, Source

OOXML = {"docx": "Word document", "docm": "Word document (macros)", "dotx": "Word template",
         "xlsx": "Excel workbook", "xlsm": "Excel workbook (macros)", "xltx": "Excel template",
         "pptx": "PowerPoint presentation", "pptm": "PowerPoint presentation (macros)", "ppsx": "PowerPoint show",
         "potx": "PowerPoint template", "vsdx": "Visio drawing"}
ODF = {"odt": "OpenDocument text", "ods": "OpenDocument spreadsheet", "odp": "OpenDocument presentation",
       "odg": "OpenDocument drawing", "ott": "OpenDocument text template", "ots": "OpenDocument spreadsheet template",
       "otp": "OpenDocument presentation template", "odf": "OpenDocument formula"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_fields(zf: zipfile.ZipFile, name: str) -> Dict[str, str]:
    """The text and attributes of a small XML file inside the document, by tag name."""
    out: Dict[str, str] = {}
    try:
        root = tools.parse_xml(tools.read_member(zf, name, 4 * 1024 * 1024))
    except (KeyError, ValueError, ET.ParseError):
        return out
    for el in root.iter():
        if el is root:
            continue
        text = (el.text or "").strip()
        if text:
            out.setdefault(_local(el.tag), text)
        for k, v in el.attrib.items():                    # ODF statistics are attributes
            out.setdefault(_local(k), v)
    return out


def _head(zf: zipfile.ZipFile, name: str, size: int = 4 * 1024 * 1024) -> bytes:
    """The start of a file inside the document (enough to find sheet names)."""
    with zf.open(name) as fh:
        return fh.read(size)


def _member_or_none(zf: zipfile.ZipFile, name: str, limit: int = tools.MAX_MEMBER) -> Optional[bytes]:
    try:
        return tools.read_member(zf, name, limit)
    except (KeyError, ValueError):
        return None                       # too big to be real: no preview / count rather than no details


def _date(text: str) -> str:
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return human_time(dt.timestamp())
    except ValueError:
        return text[:19].replace("T", " ")


def _count(value) -> str:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    return f"{n:,}" if n else ""


def _document(info: Info, fields: dict, *names: str):
    """The "Document" section, from ``fields``; ``names``: what this format calls each of its facts."""
    d = info.section("Document")
    for label, name in zip(("Title", "Subject", "Author", "Last edited by", "Created", "Saved", "Revision", "Keywords"), names):
        value = fields.get(name)
        d.add(label, _date(value or "") if label in ("Created", "Saved") else value)
    return d


def _sheets(names: list) -> str:
    return f"{len(names)}: " + tools.clip(", ".join(x.decode("utf-8", "replace") for x in names), 300) if names else ""


def read_ooxml(zf: zipfile.ZipFile, ext: str) -> Info:
    names = set(zf.namelist())
    info = Info(kind=OOXML.get(ext, "Office document"))
    core = _xml_fields(zf, "docProps/core.xml") if "docProps/core.xml" in names else {}
    app = _xml_fields(zf, "docProps/app.xml") if "docProps/app.xml" in names else {}
    d = _document(info, core, "title", "subject", "creator", "lastModifiedBy", "created", "modified", "revision", "keywords")
    d.add("Company", app.get("Company"))
    application = app.get("Application", "")
    if application and app.get("AppVersion"):
        application += f" {app['AppVersion']}"
    d.add("Made with", application)
    d.add("Template", app.get("Template") if app.get("Template", "").lower() not in ("normal.dotm", "normal") else "")
    if any(n.startswith(("word/vbaProject", "xl/vbaProject", "ppt/vbaProject")) for n in names):
        d.add("Macros", "Yes — only open it if you trust where it came from")
    s = info.section("Statistics")
    if ext.startswith("doc"):
        s.add("Pages", _count(app.get("Pages")))
        s.add("Words", _count(app.get("Words")))
        s.add("Characters", _count(app.get("CharactersWithSpaces") or app.get("Characters")))
        s.add("Paragraphs", _count(app.get("Paragraphs")))
        minutes = app.get("TotalTime", "")
        s.add("Editing time", f"{int(minutes):,} min" if minutes.isdigit() and int(minutes) else "")
    elif ext.startswith("xl"):
        if "xl/workbook.xml" in names:
            s.add("Sheets", _sheets(re.findall(rb'<(?:\w+:)?sheet\b[^>]*\bname="([^"]*)"', _head(zf, "xl/workbook.xml"))))
    elif ext.startswith(("ppt", "pps", "pot")):
        s.add("Slides", _count(app.get("Slides")) or _count(sum(1 for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n))))
        s.add("Notes", _count(app.get("Notes")))
        s.add("Hidden slides", _count(app.get("HiddenSlides")))
        s.add("Media clips", _count(app.get("MMClips")))
    media = sum(1 for n in names if "/media/" in n)
    s.add("Embedded images and media", _count(media))
    thumb = next((n for n in ("docProps/thumbnail.jpeg", "docProps/thumbnail.jpg", "docProps/thumbnail.png",
                              "docProps/thumbnail.wmf") if n in names and not n.endswith("wmf")), None)
    if thumb:
        info.preview = _member_or_none(zf, thumb)
    return info


def read_odf(zf: zipfile.ZipFile, ext: str) -> Info:
    names = set(zf.namelist())
    info = Info(kind=ODF.get(ext, "OpenDocument file"))
    meta = _xml_fields(zf, "meta.xml") if "meta.xml" in names else {}
    d = _document(info, meta, "title", "subject", "initial-creator", "creator", "creation-date", "date", "editing-cycles",
                  "keyword")
    d.add("Made with", (meta.get("generator") or "").split("$")[0].replace("/", " ").strip())
    s = info.section("Statistics")
    s.add("Pages", _count(meta.get("page-count")))
    s.add("Words", _count(meta.get("word-count")))
    s.add("Characters", _count(meta.get("character-count")))
    s.add("Paragraphs", _count(meta.get("paragraph-count")))
    s.add("Tables", _count(meta.get("table-count")))
    s.add("Images", _count(meta.get("image-count")))
    s.add("Cells", _count(meta.get("cell-count")))
    if ext in ("ods", "ots") and "content.xml" in names:
        s.add("Sheets", _sheets(re.findall(rb'<table:table\b[^>]*\btable:name="([^"]*)"', _head(zf, "content.xml"))))
    if ext in ("odp", "otp") and "content.xml" in names:
        content = _member_or_none(zf, "content.xml", 64 * 1024 * 1024)
        if content is not None:
            s.add("Slides", _count(len(re.findall(rb"<draw:page\b", content))))
    if "Thumbnails/thumbnail.png" in names:
        info.preview = _member_or_none(zf, "Thumbnails/thumbnail.png")
    return info


# The picture an app saves inside its files, by extension: the first of these names that is there.
_IWORK = ("preview.jpg", "QuickLook/Thumbnail.jpg", "QuickLook/Preview.jpg")
SAVED_PREVIEWS: Dict[str, tuple] = {
    **{ext: ("docProps/thumbnail.jpeg", "docProps/thumbnail.jpg", "docProps/thumbnail.png") for ext in OOXML},
    **{ext: ("Thumbnails/thumbnail.png",) for ext in ODF},
    "pages": _IWORK, "numbers": _IWORK, "key": _IWORK,             # Apple iWork
    "kra": ("preview.png", "mergedimage.png"), "krz": ("preview.png", "mergedimage.png"),   # Krita
    "ora": ("Thumbnails/thumbnail.png", "mergedimage.png"),         # OpenRaster (MyPaint, GIMP...)
    "3mf": ("Metadata/thumbnail.png", "Metadata/thumbnail.jpg"),     # 3D printing
    "xmind": ("Thumbnails/thumbnail.png",),
    "sketch": ("previews/preview.png",),
}


def saved_preview(fh, ext: str) -> Optional[bytes]:
    """The preview an app saved inside its file (``fh``: the file, seekable), or None."""
    with zipfile.ZipFile(fh) as zf:
        names = set(zf.namelist())
        for name in SAVED_PREVIEWS.get(ext, ()):
            if name in names:
                data = _member_or_none(zf, name)
                if data:
                    return data
    return None


class OfficeProvider(InfoProvider):
    name = "Office documents"
    exts = frozenset(set(OOXML) | set(ODF))
    priority = 60
    local_only = False

    def extract(self, src: Source) -> Optional[Info]:
        with zipfile.ZipFile(src.seekable()) as zf:
            if src.entry.ext in OOXML:
                return read_ooxml(zf, src.entry.ext)
            return read_odf(zf, src.entry.ext)
