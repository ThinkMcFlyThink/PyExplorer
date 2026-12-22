"""
Thumbnails (ui/thumbnails/): what each kind of file shows, the copies kept on disk, and the provider
that makes them in the background.

  * every maker on small files made here: pictures (AVIF through Pillow), camera RAW, videos (a frame,
    or the cover they carry), music (ID3 2.2 / 2.3 / 2.4, FLAC, M4A, Ogg, WAV, the folder's cover.jpg),
    books (EPUB, Kindle, comics), documents (PDF, saved previews), fonts
  * the disk cache: GLib's file names (so other apps' thumbnails are found), up-to-date checks,
    files that have no picture
  * the provider: newest first, nothing made for a folder you left, slow ones beside quick ones,
    the switches in Settings; the views: from which icon size thumbnails show

Video and some music checks need FFmpeg; they are skipped without it.

    python tests/test_thumbnails.py
"""
from __future__ import annotations

import base64
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-thumbs-cfg-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-thumbs-share-")

from PySide6.QtCore import QBuffer, QByteArray, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QPageSize, QPdfWriter, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])

from explorer.core.paths import thumbnails_dir  # noqa: E402
from explorer.core.tasks import CancelToken  # noqa: E402
from explorer.services.metadata import audio_covers, books, raw_previews  # noqa: E402
from explorer.ui.thumbnails import makers, pdf_pages, pictures  # noqa: E402
from explorer.ui.thumbnails.disk_cache import DiskCache, file_uri, png_texts, same_mtime  # noqa: E402
from explorer.ui.thumbnails.provider import ThumbnailProvider, make_thumbnail  # noqa: E402

FAILED = []
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def check(cond, message):
    print(("  ok - " if cond else "  FAIL - ") + message)
    if not cond:
        FAILED.append(message)


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def picture(w, h, colour, fmt="PNG", text="") -> bytes:
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor(colour))
    if text:
        p = QPainter(img)
        p.setPen(QColor("white"))
        p.drawText(img.rect(), int(Qt.AlignmentFlag.AlignCenter), text)
        p.end()
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, fmt)
    return bytes(ba)


def colour_of(image, x=0.5, y=0.5) -> str:
    """The colour at a point of a thumbnail (fractions of its size), as #rrggbb."""
    return image.pixelColor(int(image.width() * x), int(image.height() * y)).name()


def near(a: str, b: str, by=24) -> bool:
    ca, cb = QColor(a), QColor(b)
    return abs(ca.red() - cb.red()) + abs(ca.green() - cb.green()) + abs(ca.blue() - cb.blue()) <= by


TABLE = makers.by_extension(lambda kind: True)


def thumb(path, pixels=128):
    """A file's thumbnail, made here (no disk cache)."""
    maker = TABLE.get(path.rsplit(".", 1)[-1].lower())
    if maker is None:
        return None
    return make_thumbnail(path, os.path.getmtime(path), os.path.getsize(path), pixels, maker, None, 1.0, CancelToken())


D = os.path.realpath(tempfile.mkdtemp(prefix="pyx-thumbs-"))
RED, GREEN, BLUE, PURPLE, ORANGE = "#c82020", "#20a040", "#2040c0", "#7a2a8a", "#d07020"

# =====================================================================================================
print("pictures")
open(f"{D}/photo.jpg", "wb").write(picture(1600, 1000, ORANGE, "JPG"))
image = thumb(f"{D}/photo.jpg")
check(image is not None and (image.width(), image.height()) == (128, 80) and near(colour_of(image), ORANGE),
      "a JPEG: shrunk to fit, its shape kept")
open(f"{D}/small.png", "wb").write(picture(40, 30, ORANGE))
check(thumb(f"{D}/small.png").width() == 40, "...never enlarged")
open(f"{D}/broken.png", "wb").write(b"\x89PNG\r\n\x1a\nnot really")
check(thumb(f"{D}/broken.png") is None, "a damaged picture: none (its type's icon)")
if "avif" in pictures.pillow_formats():
    from PIL import Image
    Image.new("RGB", (300, 200), (32, 64, 192)).save(f"{D}/lake.avif")
    image = thumb(f"{D}/lake.avif")
    check("avif" not in pictures.qt_formats() and image is not None and image.width() == 128 and
          near(colour_of(image), "#2040c0", 40), "AVIF, which Qt can't read: through Pillow")
else:
    print("  (skipped AVIF: this Pillow can't read it)")

# =====================================================================================================
print("camera RAW")


def tiff_raw(path, orientation, jpegs, sensor=b""):
    """A RAW stand-in: a TIFF header whose first directory has an Orientation, then JPEGs and sensor data."""
    ifd = struct.pack("<H", 1) + struct.pack("<HHII", 0x0112, 3, 1, orientation) + struct.pack("<I", 0)
    open(path, "wb").write(b"II*\x00" + struct.pack("<I", 8) + ifd + b"".join(jpegs) + sensor)


# Sensor data stored as "lossless JPEG" (SOF3) - bigger than any preview, and no picture to show.
lossless = b"\xff\xd8" + b"\xff\xc3" + struct.pack(">HBHHB", 11, 8, 4000, 6000, 1) + b"\x01\x11\x00" + \
    b"\xff\xda" + struct.pack(">H", 8) + b"\x01\x01\x00\x00\x3f\x00" + os.urandom(3000) + b"\xff\xd9"
tiff_raw(f"{D}/shot.cr2", 6, [picture(160, 120, "#555555", "JPG"), lossless, picture(1200, 800, RED, "JPG")],
         os.urandom(20000))
found = raw_previews.embedded_preview(f"{D}/shot.cr2")
check(found is not None and found[1] == 6 and QImage.fromData(found[0]).width() == 1200,
      "the biggest JPEG inside (not the small thumbnail, not the lossless sensor data), and the orientation")
image = thumb(f"{D}/shot.cr2")
check(image is not None and (image.width(), image.height()) == (85, 128) and near(colour_of(image), RED),
      "...turned as the camera was held (90° clockwise)")
open(f"{D}/fuji.raf", "wb").write(b"FUJIFILMCCD-RAW 0201FF383501" + bytes(100) + picture(640, 480, GREEN, "JPG"))
image = thumb(f"{D}/fuji.raf")
check(image is not None and image.width() == 128 and near(colour_of(image), GREEN), "a RAW format that isn't TIFF (RAF)")
open(f"{D}/empty.nef", "wb").write(b"II*\x00" + os.urandom(5000))
check(thumb(f"{D}/empty.nef") is None, "no preview inside: none")
big = os.urandom(raw_previews.FIRST_READ + 1000)
tiff_raw(f"{D}/late.arw", 1, [picture(160, 120, "#444444", "JPG")], big + picture(1000, 700, BLUE, "JPG"))
found = raw_previews.embedded_preview(f"{D}/late.arw", 256)
check(found is not None and QImage.fromData(found[0]).width() == 1000,
      "a preview further in than the first read: read on when what was found is too small")

# =====================================================================================================
print("music")


def syncsafe(n):
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def apic(pic, kind=3, enc=0, desc=b"", v22=False):
    if v22:
        return bytes([enc]) + b"PNG" + bytes([kind]) + desc + b"\0" + pic
    return bytes([enc]) + b"image/png\0" + bytes([kind]) + desc + (b"\0\0" if enc in (1, 2) else b"\0") + pic


def id3(version, frames, tag_flags=0):
    if version == 2:
        data = b"".join(fid + len(body).to_bytes(3, "big") + body for fid, body in frames)
    else:
        size = (lambda n: syncsafe(n)) if version == 4 else (lambda n: struct.pack(">I", n))
        data = b"".join(fid + size(len(body)) + b"\0" + bytes([flags]) + body for fid, body, flags in frames)
    return b"ID3" + bytes([version, 0, tag_flags]) + syncsafe(len(data)) + data


front, back = picture(40, 40, PURPLE), picture(40, 40, "#101010")
mp3_frame = b"\xff\xfb\x90\x00" + bytes(400)
open(f"{D}/v23.mp3", "wb").write(id3(3, [(b"TIT2", b"\0Song", 0), (b"APIC", apic(back, 4), 0),
                                         (b"APIC", apic(front, 3, enc=1, desc="é".encode("utf-16")), 0)]) + mp3_frame)
check(audio_covers.embedded_cover(f"{D}/v23.mp3") == front, "MP3, ID3v2.3: the front cover, not the back (UTF-16 caption)")
unsync = front.replace(b"\xff", b"\xff\x00")
open(f"{D}/v24.mp3", "wb").write(id3(4, [(b"APIC", struct.pack(">I", len(apic(front))) + apic(unsync), 0x03)]) + mp3_frame)
check(audio_covers.embedded_cover(f"{D}/v24.mp3") == front, "ID3v2.4: unsynchronised, with a data length first")
open(f"{D}/v22.mp3", "wb").write(id3(2, [(b"PIC", apic(front, v22=True))]) + mp3_frame)
check(audio_covers.embedded_cover(f"{D}/v22.mp3") == front, "ID3v2.2: PIC")
open(f"{D}/bare.mp3", "wb").write(mp3_frame * 3)
check(audio_covers.embedded_cover(f"{D}/bare.mp3") is None, "an MP3 without tags: none")


def flac_picture(pic, kind=3):
    return struct.pack(">II", kind, 9) + b"image/png" + struct.pack(">I", 0) + struct.pack(">IIII", 40, 40, 24, 0) + \
        struct.pack(">I", len(pic)) + pic


block = flac_picture(front)
open(f"{D}/song.flac", "wb").write(b"fLaC" + bytes([0]) + (34).to_bytes(3, "big") + bytes(34) +
                                   bytes([0x86]) + len(block).to_bytes(3, "big") + block)
check(audio_covers.embedded_cover(f"{D}/song.flac") == front, "FLAC: the PICTURE block")


def box(kind, payload):
    return struct.pack(">I", 8 + len(payload)) + kind + payload


covr = box(b"covr", box(b"data", struct.pack(">II", 14, 0) + front))
moov = box(b"moov", box(b"udta", box(b"meta", b"\0\0\0\0" + box(b"hdlr", bytes(25)) + box(b"ilst", covr))))
open(f"{D}/song.m4a", "wb").write(box(b"ftyp", b"M4A \0\0\0\0") + box(b"mdat", bytes(70000)) + moov)
check(audio_covers.embedded_cover(f"{D}/song.m4a") == front, "M4A: the covr item (its moov after the audio)")


def ogg(packets):
    out, seq = b"", 0
    for packet in packets:
        lacing = [255] * (len(packet) // 255) + [len(packet) % 255]
        pos = 0
        for start in range(0, len(lacing), 255):
            part = lacing[start:start + 255]
            out += b"OggS\0" + bytes([1 if start else 0]) + bytes(8) + struct.pack("<II", 7, seq) + bytes(4) + \
                bytes([len(part)]) + bytes(part) + packet[pos:pos + sum(part)]
            pos += sum(part)
            seq += 1
    return out


noise = QImage(os.urandom(200 * 200 * 4), 200, 200, QImage.Format.Format_RGB32).copy()     # (doesn't compress)
ba = QByteArray()
buf = QBuffer(ba)
buf.open(QBuffer.OpenModeFlag.WriteOnly)
noise.save(buf, "PNG")
noisy = bytes(ba)
tag = b"METADATA_BLOCK_PICTURE=" + base64.b64encode(flac_picture(noisy))
comments = b"OpusTags" + struct.pack("<I", 4) + b"test" + struct.pack("<I", 2) + struct.pack("<I", 9) + b"TITLE=Hey" + \
    struct.pack("<I", len(tag)) + tag
open(f"{D}/song.opus", "wb").write(ogg([b"OpusHead" + bytes(11), comments]))
check(len(comments) > 65025 and audio_covers.embedded_cover(f"{D}/song.opus") == noisy,
      "Ogg Opus: the picture in the comments, across several Ogg pages")
wav_id3 = id3(3, [(b"APIC", apic(front), 0)])
fmt = box(b"fmt ", bytes(16))
riff = b"fmt " + struct.pack("<I", 16) + bytes(16) + b"data" + struct.pack("<I", 100) + bytes(100) + \
    b"id3 " + struct.pack("<I", len(wav_id3)) + wav_id3
open(f"{D}/song.wav", "wb").write(b"RIFF" + struct.pack("<I", 4 + len(riff)) + b"WAVE" + riff)
check(audio_covers.embedded_cover(f"{D}/song.wav") == front, "WAV: an ID3 tag in its own chunk")
open(f"{D}/odd.wma", "wb").write(b"0&\xb2u" + bytes(100))
try:
    audio_covers.embedded_cover(f"{D}/odd.wma")
    check(False, "a format not read here says so (FFmpeg may read it)")
except audio_covers.NotRead:
    check(True, "a format not read here says so (FFmpeg may read it)")
album = os.path.join(D, "album")
os.mkdir(album)
open(f"{album}/01 untagged.wav", "wb").write(b"RIFF" + struct.pack("<I", 4 + 24) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + bytes(16))
open(f"{album}/Folder.JPG", "wb").write(picture(300, 300, GREEN, "JPG"))
open(f"{album}/back.jpg", "wb").write(picture(300, 300, RED, "JPG"))
image = thumb(f"{album}/01 untagged.wav")
check(image is not None and near(colour_of(image), GREEN), "no picture inside: the folder's own (Folder.JPG)")
image = thumb(f"{D}/song.flac")
check(image is not None and near(colour_of(image), PURPLE), "...one inside comes first")
if HAVE_FFMPEG:
    open(f"{D}/c.png", "wb").write(picture(300, 300, PURPLE))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440", "-i", f"{D}/c.png", "-t", "1",
                    "-map", "0", "-map", "1", "-c:a", "libmp3lame", "-id3v2_version", "3", "-c:v", "png",
                    "-disposition:v", "attached_pic", f"{D}/made.mp3"], check=True)
    image = thumb(f"{D}/made.mp3")
    check(image is not None and near(colour_of(image), PURPLE), "an MP3 FFmpeg tagged")

# =====================================================================================================
print("videos")
if HAVE_FFMPEG:
    def ff(*args):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)

    ff("-f", "lavfi", "-i", "color=c=black:s=640x360:r=25:d=1", "-f", "lavfi", "-i", "color=c=0x20a040:s=640x360:r=25:d=9",
       "-filter_complex", "[0][1]concat=n=2:v=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", f"{D}/clip.mp4")
    image = thumb(f"{D}/clip.mp4")
    check(image is not None and image.width() == 128 and near(colour_of(image), GREEN, 60),
          "a video: a picture from 10% in (not its black first second)")
    check(image is not None and colour_of(image, 0.02, 0.5) != colour_of(image), "...with a film strip down its sides")
    open(f"{D}/poster.png", "wb").write(picture(400, 600, RED))
    ff("-i", f"{D}/clip.mp4", "-attach", f"{D}/poster.png", "-metadata:s:t", "mimetype=image/png", "-metadata:s:t",
       "filename=cover.png", "-c", "copy", f"{D}/film.mkv")
    image = thumb(f"{D}/film.mkv")
    check(image is not None and image.height() == 128 and near(colour_of(image), RED, 40), "an MKV with a cover.png: the cover")
    ff("-i", f"{D}/clip.mp4", "-i", f"{D}/poster.png", "-map", "0", "-map", "1", "-c", "copy", "-c:v:1", "png",
       "-disposition:v:1", "attached_pic", f"{D}/covered.mp4")
    image = thumb(f"{D}/covered.mp4")
    check(image is not None and near(colour_of(image), RED, 40), "an MP4 with cover art: the cover")
    check(thumb(f"{D}/photo.jpg".replace("photo.jpg", "song.m4a")) is not None, "(an M4A is music, not a video)")
else:
    print("  (skipped: FFmpeg is not installed)")

# =====================================================================================================
print("books and documents")
with zipfile.ZipFile(f"{D}/book.epub", "w") as z:
    z.writestr("mimetype", "application/epub+zip")
    z.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
               'version="1.0"><rootfiles><rootfile full-path="OPS/package.opf"/></rootfiles></container>')
    z.writestr("OPS/package.opf", '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata><meta '
               'name="cover" content="c1"/></metadata><manifest><item id="other" href="art/pic.png" media-type="image/png"/>'
               '<item id="c1" href="art/front%20page.jpg" media-type="image/jpeg"/></manifest><spine/></package>')
    z.writestr("OPS/art/pic.png", picture(100, 100, GREEN))
    z.writestr("OPS/art/front page.jpg", picture(400, 600, BLUE, "JPG"))
image = thumb(f"{D}/book.epub")
check(image is not None and image.height() == 128 and near(colour_of(image), BLUE),
      "EPUB: the cover the metadata names (an escaped name), on a page")
check(colour_of(image, 0, 0) != colour_of(image), "...with an edge")


def mobi(cover: bytes, text_bytes: int) -> bytes:
    """A Kindle book: record 0 (with an EXTH cover offset), a text record of ``text_bytes``, the cover."""
    exth_records = struct.pack(">II", 201, 12) + struct.pack(">I", 0)
    exth = b"EXTH" + struct.pack(">II", 12 + len(exth_records), 1) + exth_records
    mobi_header = bytearray(232)
    mobi_header[0:4] = b"MOBI"
    mobi_header[4:8] = struct.pack(">I", 232)
    mobi_header[20:24] = struct.pack(">I", 6)
    mobi_header[68:76] = struct.pack(">II", 16 + 232 + len(exth), 4)          # the title, after the EXTH
    mobi_header[92:96] = struct.pack(">I", 2)                                  # first image: record 2
    mobi_header[112:116] = struct.pack(">I", 0x40)                             # there is an EXTH header
    rec0 = struct.pack(">HHIHHH", 1, 0, text_bytes, 1, 4096, 0) + bytes(2) + bytes(mobi_header) + exth + b"Book"
    records = [rec0, bytes(text_bytes), cover]
    start = 78 + 8 * len(records) + 2
    offsets, pos = [], start
    for r in records:
        offsets.append(pos)
        pos += len(r)
    head = b"Book".ljust(32, b"\0") + bytes(28) + b"BOOKMOBI" + bytes(8) + struct.pack(">H", len(records))
    return head + b"".join(struct.pack(">II", o, i) for i, o in enumerate(offsets)) + b"\0\0" + b"".join(records)


open(f"{D}/kindle.azw3", "wb").write(mobi(picture(300, 450, PURPLE, "JPG"), 5 * 1024 * 1024))
with open(f"{D}/kindle.azw3", "rb") as fh:
    cover = books.mobi_cover(fh)
check(cover is not None and near(colour_of(QImage.fromData(cover)), PURPLE),
      "Kindle: the cover record, found past 5 MB of text (read by seeking, not all of it)")
check(thumb(f"{D}/kindle.azw3") is not None, "...as a thumbnail")
from explorer.services.metadata import gather  # noqa: E402
from explorer.ui.info_providers import register_qt_providers  # noqa: E402
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402
register_qt_providers()


def entry(path):
    return FileEntry(os.path.basename(path), path, os.path.dirname(path), False, os.path.getsize(path), os.path.getmtime(path))


info = gather(entry(f"{D}/kindle.azw3"), LocalFileSystem())
check(callable(info.preview) and cover is not None and info.preview(None) == cover,
      "the Info panel finds it too (it reads 4 MB, then seeks)")
with zipfile.ZipFile(f"{D}/comic.cbz", "w") as z:
    for n, c in ((10, RED), (2, GREEN), (1, BLUE)):
        z.writestr(f"Pages/page{n}.png", picture(300, 450, c))
    z.writestr("__MACOSX/Pages/._page0.png", b"junk")
image = thumb(f"{D}/comic.cbz")
check(image is not None and near(colour_of(image), BLUE), "CBZ: the first page in natural order (1, not 10)")
with tarfile.open(f"{D}/comic.cbt", "w") as t:
    for n, c in ((2, GREEN), (1, RED)):
        open(f"{D}/p{n}.png", "wb").write(picture(300, 450, c))
        t.add(f"{D}/p{n}.png", arcname=f"p{n}.png")
image = thumb(f"{D}/comic.cbt")
check(image is not None and near(colour_of(image), RED), "CBT (TAR)")
if shutil.which("7z"):
    subprocess.run(["7z", "a", "-bd", "-y", f"{D}/comic.cb7", f"{D}/p1.png", f"{D}/p2.png"], capture_output=True, check=True)
    image = thumb(f"{D}/comic.cb7")
    check(image is not None and near(colour_of(image), RED), "CB7, through 7-Zip")
with zipfile.ZipFile(f"{D}/report.docx", "w") as z:
    z.writestr("docProps/thumbnail.jpeg", picture(181, 256, BLUE, "JPG"))
with zipfile.ZipFile(f"{D}/notes.odt", "w") as z:
    z.writestr("Thumbnails/thumbnail.png", picture(181, 256, GREEN))
with zipfile.ZipFile(f"{D}/art.kra", "w") as z:
    z.writestr("mergedimage.png", picture(500, 500, RED))
with zipfile.ZipFile(f"{D}/plain.xlsx", "w") as z:
    z.writestr("xl/workbook.xml", "<x/>")
for name, colour in (("report.docx", BLUE), ("notes.odt", GREEN), ("art.kra", RED)):
    image = thumb(f"{D}/{name}")
    check(image is not None and near(colour_of(image), colour), f"{name}: the preview its app saved inside")
check(thumb(f"{D}/plain.xlsx") is None, "a document saved without a preview: none")
pdf = QPdfWriter(f"{D}/manual.pdf")
pdf.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
p = QPainter(pdf)
p.fillRect(QRectF(0, 0, pdf.width(), pdf.height()), QColor(BLUE))
p.end()
image = thumb(f"{D}/manual.pdf")
check(image is not None and image.height() == 128 and abs(image.width() - 90) <= 2 and near(colour_of(image), BLUE, 40),
      "PDF: the first page, its shape kept")
check(thumb(f"{D}/plain.xlsx") is None and pdf_pages.first_page(f"{D}/plain.xlsx", fit=128) is None, "(not a PDF: none)")
if pdf_pages.qt_pdf() is not None:
    pdf = QPdfWriter(f"{D}/plan.pdf")                    # a page that takes a while to draw
    pdf.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    p = QPainter(pdf)
    for n in range(6000):
        p.setPen(QPen(QColor(n * 7 % 256, n * 13 % 256, n * 29 % 256), 4))
        p.drawLine(n * 97 % pdf.width(), n * 61 % pdf.height(), n * 41 % pdf.width(), n * 89 % pdf.height())
    p.end()

    def drawn(*ways):
        """The pages those make in a thread each; how long that took, and how long this one had to wait meanwhile."""
        pages = []
        threads = [threading.Thread(target=lambda way=way: pages.append(way())) for way in ways]
        began = last = time.perf_counter()
        for t in threads:
            t.start()
        worst = 0.0
        while any(t.is_alive() for t in threads):
            now = time.perf_counter()
            worst, last = max(worst, now - last), now
            time.sleep(0)
        return pages, time.perf_counter() - began, worst
    pages, took, waited = drawn(*[lambda: pdf_pages.first_page(f"{D}/plan.pdf", fit=512)] * 2)
    if pdf_pages._reads_pages():
        check(waited < took / 3, f"two pages drawn in {took * 1000:.0f} ms: nothing else waited longer than {waited * 1000:.0f} ms")
        real, pdf_pages._reads_pages = pdf_pages._reads_pages, lambda: False
        other = pdf_pages.first_page(f"{D}/plan.pdf", fit=512)
        pdf_pages._reads_pages = real
        check(pages[0] == pages[1] == other and other.height() == 512, "where Qt has no reader for PDF pages: the same picture")

# =====================================================================================================
print("fonts")
fonts = sorted(os.path.join(r, n) for r, _d, ns in os.walk("/usr/share/fonts") for n in ns if n.lower().endswith(".ttf"))
if fonts:
    shutil.copy(fonts[0], f"{D}/font.ttf")
    image = thumb(f"{D}/font.ttf")
    dark = sum(1 for y in range(0, 128, 4) for x in range(0, 128, 4) if image is not None and image.pixelColor(x, y).value() < 100)
    check(image is not None and image.width() == 128 and dark > 10, "a font: its letters drawn on a white page")
    from PySide6.QtGui import QFontDatabase
    check(not any("font.ttf" in f for f in QFontDatabase.families()), "...without adding it to the application's fonts")
open(f"{D}/fake.otf", "wb").write(b"OTTO" + bytes(200))
check(thumb(f"{D}/fake.otf") is None, "a damaged font: none")

# =====================================================================================================
print("kept on disk")
root = tempfile.mkdtemp(prefix="pyx-thumbs-disk-")
check(thumbnails_dir().startswith(os.environ["PYEXPLORER_CONFIG_DIR"]), "(tests and portable setups keep their own)")
if shutil.which("gio"):
    odd = os.path.join(D, "odd names")
    os.mkdir(odd)
    names = ["a b;c#d%e[f]&g+h,i=j@k~l!m'n(o)p*q.jpg", "café ✓.jpg", "why?.jpg", 'x"y<z>{|}^`.jpg', "col:on$.jpg"]
    same = 0
    for name in names:
        path = os.path.join(odd, name)
        open(path, "wb").close()
        out = subprocess.run(["gio", "info", "-a", "standard::name", path], capture_output=True, text=True).stdout
        same += any(line == "uri: " + file_uri(path) for line in out.splitlines())
    check(same == len(names), f"file names as GLib makes them ({same} of {len(names)} the same): other apps' thumbnails are found")
else:
    check(file_uri("/tmp/a b;c/é#?.jpg") == "file:///tmp/a%20b%3Bc/%C3%A9%23%3F.jpg", "file names as GLib makes them")
cache = DiskCache(root, "abilities one")
photo = f"{D}/photo.jpg"
mtime = os.path.getmtime(photo)
image = make_thumbnail(photo, mtime, 3_000_000, 200, TABLE["jpg"], cache, 1.0, CancelToken())
import hashlib  # noqa: E402
name = hashlib.md5(file_uri(photo).encode()).hexdigest() + ".png"
kept = os.path.join(root, "large", name)
check(image is not None and os.path.exists(kept) and not os.path.exists(os.path.join(root, "normal", name)),
      "a big photo is kept, at the standard size above what is shown (200 -> large, 256)")
with open(kept, "rb") as fh:
    texts = png_texts(fh)
check(texts.get("Thumb::URI") == file_uri(photo) and texts.get("Thumb::MTime") == str(int(mtime)) and
      QImage(kept).width() == 256, "...a PNG saying which file and when it changed, 256 px")
check(oct(os.stat(kept).st_mode & 0o777) == "0o600" and oct(os.stat(os.path.dirname(kept)).st_mode & 0o777) == "0o700",
      "...only you may read it (thumbnails show what files hold)")
check(cache.load(photo, mtime, 200) is not None and cache.load(photo, mtime, 100) is not None and
      cache.load(photo, mtime, 400) is None, "found again for any size it is big enough for")
check(cache.load(photo, mtime + 5, 200) is None, "not when the file has changed since")
with open(kept, "rb") as fh:
    whole = fh.read()
colours = b"iCCP" + os.urandom(300_000)                 # (a colour profile before the texts, as photo programs write it)
with open(kept, "wb") as fh:
    fh.write(whole[:33] + struct.pack(">I", 300_000) + colours + struct.pack(">I", zlib.crc32(colours)) + whole[33:])
check(cache.load(photo, mtime, 200) is not None, "another program's, with a large colour profile in front of what it says")
with open(kept, "wb") as fh:
    fh.write(whole[:60])
check(cache.load(photo, mtime, 200) is None, "one that was cut off is none")
with open(kept, "wb") as fh:
    fh.write(whole)
check(same_mtime("1709472912", 1709472912.7) and same_mtime("1709472912.700001", 1709472912.700001) and
      not same_mtime("1709472912.100000", 1709472912.7) and not same_mtime("1709472913", 1709472912.2),
      "change times as the standard writes them, and as GNOME does (with microseconds)")
os.remove(kept)
tiny = f"{D}/tiny.png"
open(tiny, "wb").write(picture(30, 30, RED))
make_thumbnail(tiny, os.path.getmtime(tiny), os.path.getsize(tiny), 128, TABLE["png"], cache, 1.0, CancelToken())
check(not os.listdir(os.path.join(root, "large")) and not os.path.exists(os.path.join(root, "normal")),
      "a small photo isn't kept (quicker to read again than a kept copy)")
broken = f"{D}/broken.png"
check(make_thumbnail(broken, os.path.getmtime(broken), 30, 128, TABLE["png"], cache, 1.0, CancelToken()) is None and
      cache.failed(broken, os.path.getmtime(broken)), "a file with no picture is remembered...")
check(not DiskCache(root, "abilities two").failed(broken, os.path.getmtime(broken)),
      "...until what we can read changes (FFmpeg installed: try again)")
check(not cache.keeps(os.path.join(root, "large", "x.png")), "the thumbnails themselves get none")
if HAVE_FFMPEG:
    began = time.perf_counter()
    make_thumbnail(f"{D}/clip.mp4", os.path.getmtime(f"{D}/clip.mp4"), 1, 96, TABLE["mp4"], cache, 1.0, CancelToken())
    first = time.perf_counter() - began
    began = time.perf_counter()
    again = make_thumbnail(f"{D}/clip.mp4", os.path.getmtime(f"{D}/clip.mp4"), 1, 96, TABLE["mp4"], cache, 1.0, CancelToken())
    second = time.perf_counter() - began
    check(again is not None and second < first / 3, f"a video's frame, kept: {first * 1000:.0f} ms, then {second * 1000:.0f} ms")

# =====================================================================================================
print("the provider")


class Runner:
    """Runs nothing until asked: the order of the work can be watched."""

    def __init__(self):
        self.tasks = []

    def submit(self, fn, *args, pool="misc", on_done=None, on_error=None, token=None, **kwargs):
        self.tasks.append((pool, fn, args, on_done))

    def run(self, index=0):
        _pool, fn, args, on_done = self.tasks.pop(index)
        on_done(fn(*args))


class Settings(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


runner, settings = Runner(), Settings({"thumbnails.keep_on_disk": False})
provider = ThumbnailProvider(runner, settings)
quick = makers.Maker("pictures", frozenset({"aaa"}), lambda path, px, token: QImage(px, px // 2, QImage.Format.Format_RGB32),
                     slow=False)
slow = makers.Maker("videos", frozenset({"bbb"}), lambda path, px, token: QImage(px, px, QImage.Format.Format_RGB32))
nothing = makers.Maker("books", frozenset({"ccc"}), lambda path, px, token: None)
provider._by_ext = {"aaa": quick, "bbb": slow, "ccc": nothing}
told, shown = [], set()


def ask(name):
    """As a view does: with "is it still shown?", tagged with who asks."""
    shown.add(name)
    return provider.get(f"/x/{name}", 1.0, 64, 10, lambda: told.append(name), lambda: name in shown, ("view", name))


answers = [ask(f"{n}.aaa") for n in range(6)]
check(answers == [None] * 6 and len(runner.tasks) == 3, "three quick ones at once; the rest wait")
ask("6.bbb")
ask("7.bbb")
check([t[0] for t in runner.tasks] == ["thumb"] * 3 + ["thumb_slow"] * 2,
      "the slow ones have a lane of their own: a folder of videos never holds up its photos")
ask("4.aaa")                                             # (asked again: it is on screen now)
runner.run(0)
check(runner.tasks[-1][2][0] == "/x/4.aaa", "the one asked for last is made next (it is on screen now)")
shown -= {"3.aaa", "5.aaa"}                              # (the view moved on: those aren't shown any more)
ask("1.aaa")
ask("1.aaa")
while runner.tasks:
    runner.run(0)
check(sorted(told) == ["0.aaa", "1.aaa", "2.aaa", "4.aaa", "6.bbb", "7.bbb"],
      "what isn't shown any more (the folder was left) is never made; the asker is told once, however often it asked")
icon = provider.get("/x/4.aaa", 1.0, 64, 10, lambda: None)
check(icon is not None and not icon.isNull() and not runner.tasks, "then it comes straight from memory")
provider.get("/x/a.ccc", 1.0, 64, 10, lambda: None)
runner.run(0)
check(provider.get("/x/a.ccc", 1.0, 64, 10, lambda: None) is None and not runner.tasks,
      "a file with no picture isn't asked again")
check(provider.get("/x/a.txt", 1.0, 64, 10, lambda: None) is None and not runner.tasks, "nor a kind with no maker")
settings["thumbnails.videos"] = False
provider.refresh_settings()
check(not provider.handles("mp4") and provider.handles("jpg") and provider.handles("epub"),
      "a kind switched off in Settings has none")
settings["thumbnails.videos"] = True
provider.refresh_settings()
check(provider.handles("mp4") == HAVE_FFMPEG, "...back on (videos need FFmpeg)")

# =====================================================================================================
print("in the views")
from explorer.app import build_context  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1000, 700)
main.show()
c = ctx.commands
tab = c.active_tab()
tab.navigate(D)
spin(lambda: tab.path == D and not tab._loading)
for mode, zoom, size in (("details", 2, 0), ("details", 3, 32), ("tree", 4, 48), ("list", 3, 32), ("columns", 2, 0),
                         ("icons", 0, 0), ("icons", 1, 48)):
    c.set_view_mode(mode)
    spin(lambda: tab.view is not None and tab.view.mode == mode, 2)
    tab.view.set_zoom(zoom)
    check(tab.qmodel.thumbnail_size == size, f"{mode}, {tab.view.icon_px} px icons: " + ("thumbnails" if size else "type icons"))
c.set_view_mode("details")
spin(lambda: tab.view.mode == "details", 2)
tab.view.set_zoom(3)
index = tab.qmodel.index_for_path(f"{D}/photo.jpg")
typed = ctx.icons.for_entry(tab.qmodel.entry(index))


def shown_icon():
    tab.view.viewport().repaint()
    return tab.qmodel.cell(index)[2]


check(spin(lambda: shown_icon().cacheKey() != typed.cacheKey(), 4), "Details at 32 px: the photo shows itself")
ctx.settings.set("thumbnails.pictures", False)
check(spin(lambda: shown_icon().cacheKey() == typed.cacheKey(), 2), "Pictures switched off: its type's icon again")
ctx.settings.set("thumbnails.pictures", True)
ctx.settings.set("view.thumbnails", False)
check(tab.qmodel.thumbnail_size == 0, "Thumbnails switched off: none anywhere")
ctx.settings.set("view.thumbnails", True)
if "avif" in pictures.pillow_formats():
    from explorer.ui.info_panel import decode_preview
    image = decode_preview(f"{D}/lake.avif", 200)
    check(image is not None and image.width() == 200, "the Info panel shows AVIF pictures too (Pillow)")
    info = gather(entry(f"{D}/lake.avif"), LocalFileSystem())
    check(any(k == "Dimensions" and v.startswith("300 × 200") for s in info.sections for k, v in s.rows),
          "...and their size")

main.close()
print()
if FAILED:
    print(f"{len(FAILED)} FAILED:")
    for f in FAILED:
        print("  -", f)
    sys.stdout.flush()
    os._exit(1)
print("THUMBNAIL TESTS PASSED")
sys.stdout.flush()
os._exit(0)
