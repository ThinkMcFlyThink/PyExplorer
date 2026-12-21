"""
E-books and comics - with their covers.

    EPUB        title, authors, series, publisher, ISBN, language, description,
                pages (the publisher's page list if the book has one, otherwise
                an estimate from the word count), reading time, DRM, cover
    MOBI/AZW3   Kindle books: the same from the EXTH header, and the cover
    CBZ/CBR/CB7 comics: page count, ComicInfo.xml (series, issue, writer...), cover

Only Python's standard library is needed (CBR/CB7 use 7-Zip or unrar if installed).

epub_cover, mobi_cover and comic_cover read the cover alone, nothing else (thumbnails).
"""
from __future__ import annotations

import html
import posixpath
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

from ...core.sorting import natural_key
from . import tools
from .archives import read_7z, seven_zip
from .base import Info, InfoProvider, Source

WORDS_PER_PAGE = 275          # a typical printed paperback page
WORDS_PER_MINUTE = 250        # average adult reading speed
MAX_TEXT_BYTES = 80 * 1024 * 1024
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".jxl")

_TAG = re.compile(rb"<[^>]+>")
_HEAD = re.compile(rb"<head\b.*?</head>", re.S | re.I)
_STYLE = re.compile(rb"<(script|style)\b.*?</\1>", re.S | re.I)
_WORD = re.compile(r"\w+(?:['’]\w+)*")
_ENTITY = re.compile(rb"&#?\w+;")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _text(html_text: str) -> str:
    """A book description is often HTML: turn it into plain text with paragraphs."""
    text = re.sub(r"(?i)<\s*(br|/p|/div|/li|/h\d)\s*/?>", "\n", html_text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def reading_time(words: int) -> str:
    minutes = max(1, round(words / WORDS_PER_MINUTE))
    h, m = divmod(minutes, 60)
    return f"about {h} h {m:02d} min" if h else f"about {m} min"


def count_words(data: bytes) -> int:
    data = _STYLE.sub(b" ", _HEAD.sub(b" ", data))
    data = _ENTITY.sub(b" ", _TAG.sub(b" ", data))
    return sum(1 for _ in _WORD.finditer(data.decode("utf-8", "replace")))      # (no list of every word)


def _member(zf: zipfile.ZipFile, name: str) -> bytes:
    """A file inside the book, or b"" if it is missing or unpacks to more than is sensible."""
    try:
        return tools.read_member(zf, name)
    except (KeyError, ValueError):
        return b""


# ======================================================================================
# EPUB
# ======================================================================================
def _package(zf: zipfile.ZipFile, names) -> tuple:
    """(the root of the package file, its folder) - where an EPUB describes itself."""
    container = tools.parse_xml(tools.read_member(zf, "META-INF/container.xml", 1024 * 1024))
    opf_path = next((el.get("full-path") for el in container.iter() if _local(el.tag) == "rootfile"), None)
    if not opf_path or opf_path not in names:
        raise ValueError("Not a valid EPUB (no package file)")
    return tools.parse_xml(tools.read_member(zf, opf_path, 16 * 1024 * 1024)), posixpath.dirname(opf_path)


def _href(base: str, h: str) -> str:
    from urllib.parse import unquote
    return posixpath.normpath(posixpath.join(base, unquote(h.split("#")[0]))) if h else ""


def _cover_path(zf: zipfile.ZipFile, names, manifest: Dict[str, dict], named: Dict[str, str], guide_cover: str) -> str:
    """Which file in the book is its cover picture ("" if it has none): the one marked as the cover, the one
    the metadata names, one called "cover" - or the first picture on the cover page."""
    cover = next((m for m in manifest.values() if "cover-image" in m["props"].split()), None)
    if cover is None and named.get("cover") in manifest:
        cover = manifest[named["cover"]]
    if cover is None:
        cover = next((m for i, m in manifest.items() if m["type"].startswith("image/")
                      and "cover" in (i + m["href"]).lower()), None)
    cover_path = cover["href"] if cover else ""
    if not cover_path and guide_cover in names:              # an XHTML cover page: its first image
        page = _member(zf, guide_cover).decode("utf-8", "replace")
        found = re.search(r'(?:src|xlink:href|href)="([^"]+\.(?:jpe?g|png|gif|webp))"', page, re.I)
        if found:
            cover_path = posixpath.normpath(posixpath.join(posixpath.dirname(guide_cover), found.group(1)))
    return cover_path if cover_path in names else ""


def epub_cover(fh) -> Optional[bytes]:
    """The cover picture of an EPUB book (``fh``: the file, seekable), or None. Reads the package file
    and the picture - not the book (thumbnails)."""
    with zipfile.ZipFile(fh) as zf:
        names = set(zf.namelist())
        root, base = _package(zf, names)
        manifest: Dict[str, dict] = {}
        named: Dict[str, str] = {}
        guide_cover = ""
        for el in root.iter():
            tag = _local(el.tag)
            if tag == "meta" and el.get("name"):
                named[el.get("name").lower()] = el.get("content", "")
            elif tag == "item":
                manifest[el.get("id", "")] = {"href": _href(base, el.get("href", "")), "type": el.get("media-type", ""),
                                              "props": el.get("properties", "")}
            elif tag == "reference" and el.get("type") == "cover":
                guide_cover = _href(base, el.get("href", ""))
        path = _cover_path(zf, names, manifest, named, guide_cover)
        return (_member(zf, path) or None) if path else None


def read_epub(src: Source) -> Info:
    with zipfile.ZipFile(src.seekable()) as zf:
        names = set(zf.namelist())
        root, base = _package(zf, names)

        def href(h: str) -> str:
            return _href(base, h)

        meta: Dict[str, List[str]] = {}
        named: Dict[str, str] = {}             # <meta name="calibre:series" content="..."/>
        props: Dict[str, str] = {}             # EPUB 3 <meta property="...">value</meta>
        refines: Dict[str, Dict[str, str]] = {}
        ids: Dict[str, str] = {}
        identifiers: List[tuple] = []
        manifest: Dict[str, dict] = {}
        spine: List[str] = []
        guide_cover = ""
        for el in root.iter():
            tag = _local(el.tag)
            if tag == "meta":
                if el.get("name"):
                    named[el.get("name").lower()] = el.get("content", "")
                elif el.get("property"):
                    value = (el.text or "").strip()
                    target = (el.get("refines") or "").lstrip("#")
                    if target:
                        refines.setdefault(target, {})[el.get("property")] = value
                    else:
                        props.setdefault(el.get("property"), value)
            elif el.tag.startswith("{http://purl.org/dc/elements/1.1/}"):
                value = " ".join((el.text or "").split())
                if value:
                    meta.setdefault(tag, []).append(value)
                    if el.get("id"):
                        ids[el.get("id")] = value
                    if tag == "identifier":
                        scheme = next((v for k, v in el.attrib.items() if _local(k) == "scheme"), "")
                        identifiers.append((scheme, value))
            elif tag == "item":
                manifest[el.get("id", "")] = {"href": href(el.get("href", "")), "type": el.get("media-type", ""),
                                              "props": el.get("properties", "")}
            elif tag == "itemref":
                spine.append(el.get("idref", ""))
            elif tag == "reference" and el.get("type") == "cover":
                guide_cover = href(el.get("href", ""))

        version = root.get("version", "").split(".")[0]
        info = Info(kind=f"EPUB {version} book" if version else "EPUB book")
        s = info.section("Book")
        s.add("Title", (meta.get("title") or [""])[0])
        authors = []
        for el in root.iter():
            if _local(el.tag) == "creator" and (el.text or "").strip():
                role = next((v for k, v in el.attrib.items() if _local(k) == "role"), "")
                role = role or refines.get(el.get("id", ""), {}).get("role", "")
                if role in ("", "aut"):
                    authors.append(" ".join(el.text.split()))
        s.add("Author" if len(authors) == 1 else "Authors", authors)
        series = named.get("calibre:series") or props.get("belongs-to-collection", "")
        index = named.get("calibre:series_index", "")
        if not index:
            for rid, r in refines.items():
                if r.get("group-position") and props.get("belongs-to-collection"):
                    index = r["group-position"]
        if series:
            try:
                index = f"{float(index):g}" if index else ""
            except ValueError:
                pass
            s.add("Series", series + (f" #{index}" if index else ""))
        s.add("Publisher", (meta.get("publisher") or [""])[0])
        date = (meta.get("date") or [""])[0]
        s.add("Published", date[:10] if re.match(r"\d{4}-\d\d-\d\d", date) else date)
        s.add("Language", ", ".join(tools.language(lang.split("-")[0]) or lang for lang in meta.get("language", [])))
        isbn = next((v for sch, v in identifiers if "isbn" in sch.lower() or "isbn" in v.lower()), "")
        if not isbn:
            isbn = next((v for _sch, v in identifiers if re.fullmatch(r"(97[89])?\d{9}[\dXx]", v.replace("-", ""))), "")
        s.add("ISBN", re.sub(r"(?i)^urn:isbn:", "", isbn))
        s.add("Subjects", tools.clip(", ".join(meta.get("subject", [])), 300))
        s.add("Rights", tools.clip((meta.get("rights") or [""])[0], 200))
        if props.get("rendition:layout") == "pre-paginated":
            s.add("Layout", "Fixed (like a PDF)")

        # DRM: encryption.xml that encrypts more than fonts, or Adobe's rights.xml
        drm = "META-INF/rights.xml" in names
        if "META-INF/encryption.xml" in names and not drm:
            enc = _member(zf, "META-INF/encryption.xml").decode("utf-8", "replace")
            algorithms = set(re.findall(r'Algorithm="([^"]+)"', enc))
            font_obfuscation = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
            drm = bool(algorithms - font_obfuscation)
        if drm:
            s.add("DRM", "Yes — protected, some apps can't open it")

        # contents: the table of contents, the publisher's page list, words
        c = info.section("Contents")
        nav_item = next((m for m in manifest.values() if "nav" in m["props"].split()), None)
        ncx_item = next((m for m in manifest.values() if m["type"] == "application/x-dtbncx+xml"), None)
        toc = pages = 0
        if nav_item and nav_item["href"] in names:
            nav = _member(zf, nav_item["href"])
            toc_part = re.search(rb'epub:type="toc".*?</nav>', nav, re.S)
            if toc_part:
                toc = len(re.findall(rb"<a\b", toc_part.group(0)))
            page_part = re.search(rb'epub:type="page-list".*?</nav>', nav, re.S)
            if page_part:
                pages = len(re.findall(rb"<a\b", page_part.group(0)))
        if ncx_item and ncx_item["href"] in names and (not toc or not pages):
            ncx = _member(zf, ncx_item["href"])
            toc = toc or len(re.findall(rb"<navPoint\b", ncx))
            pages = pages or len(re.findall(rb"<pageTarget\b", ncx))
        c.add("Chapters", f"{toc:,}" if toc else "")
        words = 0
        read_text = src.local or src.entry.size <= InfoProvider.max_remote_size
        if read_text:
            budget = MAX_TEXT_BYTES
            for idref in spine:
                src.check()
                item = manifest.get(idref)
                if not item or item["href"] not in names or "html" not in item["type"]:
                    continue
                zi = zf.getinfo(item["href"])
                if zi.file_size > budget or zi.flag_bits & 0x1:
                    continue
                budget -= zi.file_size
                words += count_words(tools.read_member(zf, zi, budget + zi.file_size))
        if pages:
            c.add("Pages", f"{pages:,} (print edition page list)")
        elif words:
            c.add("Pages", f"≈ {max(1, round(words / WORDS_PER_PAGE)):,} (estimated from the words)")
        if words:
            c.add("Words", f"{words:,}")
            c.add("Reading time", reading_time(words))
        images = sum(1 for m in manifest.values() if m["type"].startswith("image/"))
        c.add("Images", f"{images:,}" if images else "")

        description = (meta.get("description") or [""])[0]
        if description:
            info.section("Description", text=tools.clip(_text(html.unescape(description)), 1500))

        # the cover image
        cover_path = _cover_path(zf, names, manifest, named, guide_cover)
        if cover_path:
            info.preview = _member(zf, cover_path) or None
    return info


# ======================================================================================
# MOBI / AZW3 (Kindle)
# ======================================================================================
EXTH_FIELDS = {100: "Author", 101: "Publisher", 103: "Description", 104: "ISBN", 105: "Subjects",
               106: "Published", 108: "Contributor", 109: "Rights", 113: "ASIN", 503: "Title", 524: "Language"}


def read_mobi(src: Source) -> Info:
    with src.open() as fh:
        data = fh.read(min(src.entry.size, 64 * 1024 * 1024) if not src.local else 4 * 1024 * 1024)
        if len(data) < 78 or data[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
            raise ValueError("Not a Kindle book")
        count = struct.unpack(">H", data[76:78])[0]
        offsets = [struct.unpack(">I", data[78 + i * 8: 82 + i * 8])[0] for i in range(count)]
        rec0 = data[offsets[0]:offsets[1] if count > 1 else None]
        _compression, _, text_len, _, _, encryption = struct.unpack(">HHIHHH", rec0[:14])
        info = Info(kind="Kindle book")
        s = info.section("Book")
        fields: Dict[str, List[str]] = {}
        cover_index = None
        first_image = None
        if rec0[16:20] == b"MOBI":
            version = struct.unpack(">I", rec0[36:40])[0]
            info.kind = "Kindle book (AZW3 / KF8)" if version >= 8 or src.entry.ext == "azw3" else "Kindle book (MOBI)"
            name_off, name_len = struct.unpack(">II", rec0[84:92])
            fields["Title"] = [rec0[name_off:name_off + name_len].decode("utf-8", "replace")]
            first_image = struct.unpack(">I", rec0[108:112])[0]
            for rtype, value in _exth(rec0):
                if rtype == 201 and len(value) == 4:
                    cover_index = struct.unpack(">I", value)[0]
                elif rtype in EXTH_FIELDS:
                    fields.setdefault(EXTH_FIELDS[rtype], []).append(value.decode("utf-8", "replace"))
        title = (fields.get("Title") or [""])[-1]
        s.add("Title", title)
        authors = fields.get("Author", [])
        s.add("Author" if len(authors) == 1 else "Authors", authors)
        s.add("Publisher", (fields.get("Publisher") or [""])[0])
        s.add("Published", (fields.get("Published") or [""])[0][:10])
        s.add("Language", (fields.get("Language") or [""])[0])
        s.add("ISBN", (fields.get("ISBN") or [""])[0])
        s.add("ASIN", (fields.get("ASIN") or [""])[0])
        s.add("Subjects", tools.clip(", ".join(fields.get("Subjects", [])), 300))
        if encryption:
            s.add("DRM", "Yes — protected, some apps can't open it")
        c = info.section("Contents")
        if text_len:
            c.add("Pages", f"≈ {max(1, round(text_len / (WORDS_PER_PAGE * 6))):,} (estimated from the text length)")
            c.add("Reading time", reading_time(text_len // 6))
        if fields.get("Description"):
            info.section("Description", text=tools.clip(_text(fields["Description"][0]), 1500))
        if first_image not in (None, 0xFFFFFFFF) and cover_index is not None:
            idx = first_image + cover_index
            if idx + 1 < count and offsets[idx + 1] <= len(data):
                img = data[offsets[idx]:offsets[idx + 1]]
                if _is_picture(img):
                    info.preview = img
            elif src.local:                                     # (past what was read: fetched when shown)
                path = src.path
                info.preview = lambda token=None: _mobi_cover_of(path)
        return info


def _is_picture(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"GIF"


def _exth(rec0: bytes):
    """The (type, value) records of a Kindle book's EXTH header - its metadata - from its first record."""
    if rec0[16:20] != b"MOBI" or len(rec0) < 132 or not struct.unpack(">I", rec0[128:132])[0] & 0x40:
        return
    pos = 16 + struct.unpack(">I", rec0[20:24])[0]
    if rec0[pos:pos + 4] != b"EXTH":
        return
    n_records = struct.unpack(">I", rec0[pos + 8:pos + 12])[0]
    pos += 12
    for _ in range(min(n_records, 4096)):                  # (the count comes from the file)
        if pos + 8 > len(rec0):
            return
        rtype, rlen = struct.unpack(">II", rec0[pos:pos + 8])
        if rlen < 8:                                       # a record holds its own 8-byte head:
            return                                         # less would never move on
        yield rtype, rec0[pos + 8:pos + rlen]
        pos += rlen


def mobi_cover(fh) -> Optional[bytes]:
    """The cover picture of a Kindle book (``fh``: the file, seekable), or None. Reads the record list, the
    first record and the picture - wherever it is in the book (thumbnails, and books bigger than the
    Info panel reads)."""
    head = fh.read(78)
    if len(head) < 78 or head[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
        return None
    count = struct.unpack(">H", head[76:78])[0]
    table = fh.read(count * 8)
    offsets = [struct.unpack(">I", table[i * 8:i * 8 + 4])[0] for i in range(len(table) // 8)]
    if len(offsets) < 2:
        return None
    fh.seek(offsets[0])
    rec0 = fh.read(min(offsets[1] - offsets[0], 1024 * 1024)) if offsets[1] > offsets[0] else b""
    if rec0[16:20] != b"MOBI" or len(rec0) < 112:
        return None
    first_image = struct.unpack(">I", rec0[108:112])[0]
    cover = next((struct.unpack(">I", v)[0] for t, v in _exth(rec0) if t == 201 and len(v) == 4), None)
    index = first_image + cover if first_image != 0xFFFFFFFF and cover is not None else len(offsets)
    if index >= len(offsets):
        return None
    start = offsets[index]
    if index + 1 < len(offsets):
        end = offsets[index + 1]
    else:                                                # (the last record: it runs to the end of the file)
        end = fh.seek(0, 2)
    if not 0 < end - start <= 16 * 1024 * 1024:
        return None
    fh.seek(start)
    img = fh.read(end - start)
    return img if _is_picture(img) else None


def _mobi_cover_of(path: str) -> Optional[bytes]:
    with open(path, "rb") as fh:
        return mobi_cover(fh)


# ======================================================================================
# Comics
# ======================================================================================
COMIC_FIELDS = [("Series", "Series"), ("Number", "Issue"), ("Volume", "Volume"), ("Title", "Title"),
                ("Writer", "Writer"), ("Penciller", "Artist"), ("Publisher", "Publisher"), ("Imprint", "Imprint"),
                ("Genre", "Genre"), ("LanguageISO", "Language"), ("AgeRating", "Age rating")]


def _comic_info(xml_bytes: bytes, info: Info) -> None:
    try:
        root = tools.parse_xml(xml_bytes)
    except ET.ParseError:
        return
    values = {_local(el.tag): (el.text or "").strip() for el in root}
    s = info.section("Comic")
    for key, label in COMIC_FIELDS:
        value = values.get(key.lower(), "")
        if key == "LanguageISO":
            value = tools.language(value)
        s.add(label, value)
    if values.get("year"):
        s.add("Date", "-".join(x for x in (values.get("year"), values.get("month", "").zfill(2) if values.get("month")
                                                                        else "") if x))
    if values.get("manga", "").lower().startswith("yes"):
        s.add("Reading", "Right to left (manga)")
    if values.get("summary"):
        info.section("Summary", text=tools.clip(values["summary"], 1500))


def read_comic(src: Source) -> Info:
    ext = src.entry.ext
    info = Info(kind={"cbz": "Comic book (ZIP)", "cbr": "Comic book (RAR)", "cb7": "Comic book (7z)",
                      "cbt": "Comic book (TAR)"}.get(ext, "Comic book"))
    pages: List[str] = []
    comic_xml = b""
    cover = None
    if ext == "cbz" or (ext != "cbr" and src.head(4) == b"PK\x03\x04"):   # some .cb7 files are really ZIPs
        with zipfile.ZipFile(src.seekable()) as zf:
            names = zf.namelist()
            pages = sorted((n for n in names if n.lower().endswith(IMAGE_EXTS) and "__macosx" not in n.lower()),
                           key=natural_key)
            xml_name = next((n for n in names if n.lower().endswith("comicinfo.xml")), None)
            if xml_name:
                comic_xml = _member(zf, xml_name)
            if pages:
                cover = _member(zf, pages[0]) or None
    elif src.local and (seven_zip() or (ext == "cbr" and tools.which("unrar"))):
        if seven_zip():
            listing = read_7z(src.path, src.token)
            names = listing.names
        else:
            names = tools.run([tools.which("unrar"), "lb", "--", src.path], timeout=15,
                              token=src.token).decode("utf-8", "replace").splitlines()
        pages = sorted((n for n in names if n.lower().endswith(IMAGE_EXTS)), key=natural_key)
        xml_name = next((n for n in names if n.lower().endswith("comicinfo.xml")), None)
        if xml_name:
            comic_xml = _extract(src.path, xml_name, src.token)
        if pages:
            first, path = pages[0], src.path
            cover = lambda token=None: _extract(path, first, token)     # noqa: E731 - runs later, in a worker
    else:
        info.note = "Install 7-Zip to read this comic's pages."
    if comic_xml:
        _comic_info(comic_xml, info)
    info.section("Contents").add("Pages", f"{len(pages):,}" if pages else "")
    info.preview = cover
    return info


def _extract(archive: str, member: str, token) -> bytes:
    if seven_zip():
        return tools.run([seven_zip(), "e", "-so", "-bd", "--", archive, member], timeout=15, token=token)
    return tools.run([tools.which("unrar"), "p", "-inul", "--", archive, member], timeout=15, token=token)


def comic_cover(path: str, ext: str, token=None) -> Optional[bytes]:
    """The first page of a comic book (a file of this computer), or None: CBZ and CBT read here, CBR and CB7
    with 7-Zip or unrar (thumbnails)."""
    with open(path, "rb") as fh:
        magic = fh.read(262)
        if ext == "cbz" or (ext != "cbr" and magic[:4] == b"PK\x03\x04"):    # (some .cb7 files are really ZIPs)
            fh.seek(0)
            with zipfile.ZipFile(fh) as zf:
                pages = sorted((n for n in zf.namelist() if n.lower().endswith(IMAGE_EXTS) and "__macosx" not in n.lower()),
                               key=natural_key)
                return (_member(zf, pages[0]) or None) if pages else None
        if ext == "cbt" or magic[257:262] == b"ustar":
            import tarfile
            fh.seek(0)
            with tarfile.open(fileobj=fh) as tf:
                members = sorted((m for m in tf.getmembers() if m.isfile() and m.name.lower().endswith(IMAGE_EXTS)),
                                 key=lambda m: natural_key(m.name))
                if not members or members[0].size > tools.MAX_MEMBER:
                    return None
                page = tf.extractfile(members[0])
                return page.read() if page is not None else None
    if seven_zip():
        names = read_7z(path, token).names
    elif ext == "cbr" and tools.which("unrar"):
        names = tools.run([tools.which("unrar"), "lb", "--", path], timeout=15, token=token).decode("utf-8", "replace").splitlines()
    else:
        return None
    pages = sorted((n for n in names if n.lower().endswith(IMAGE_EXTS)), key=natural_key)
    return (_extract(path, pages[0], token) or None) if pages else None


class BookProvider(InfoProvider):
    name = "E-books and comics"
    exts = frozenset({"epub", "kepub", "mobi", "azw", "azw3", "prc", "cbz", "cbr", "cb7", "cbt"})
    priority = 70
    local_only = False

    def extract(self, src: Source) -> Optional[Info]:
        ext = src.entry.ext
        if ext in ("epub", "kepub"):
            return read_epub(src)
        if ext in ("mobi", "azw", "azw3", "prc"):
            return read_mobi(src)
        return read_comic(src)
