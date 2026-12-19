"""
The made-up home folder that the screenshots in docs/ show: pictures drawn here, documents, a small
code project, a video, archives, and a backup drive that holds most of it twice. Nobody's real files.

    build(home, backup)        fills two empty folders

Big files are only reserved on the disk (posix_fallocate), not written, so this takes seconds. They
need about 3 GB for as long as the screenshots are being made.
"""
from __future__ import annotations

import math
import os
import random
import shutil
import subprocess
import time
import zipfile

from PIL import Image, ImageDraw, ImageFilter

KB, MB = 1024, 1024 * 1024
DAY = 86400
NOW = time.time()

PALETTES = [                                    # sky top, sky bottom, sun, far hills, near hills
    ("#2b5876", "#f4d9b8", "#fff2cf", "#7f95a8", "#1d3340"),
    ("#1b2a49", "#f08a5d", "#ffd9a0", "#8d5a73", "#1a1a2e"),
    ("#5fa8d3", "#e8f4fa", "#ffffff", "#8fb8a0", "#2c5f4b"),
    ("#3a506b", "#c9d6df", "#f7fbff", "#7d93a8", "#22333f"),
    ("#6d597a", "#f6bd60", "#fff0c9", "#b56576", "#355070"),
    ("#0b3954", "#bfd7ea", "#fdfffc", "#5b8aa3", "#087e8b"),
]


def _rgb(text: str) -> tuple:
    return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))


def _mix(a: tuple, b: tuple, t: float) -> tuple:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def landscape(seed: int, size=(1500, 1000), shift: float = 0.0) -> Image.Image:
    """A quiet landscape: sky, sun, a few rows of hills, sometimes water."""
    rnd = random.Random(seed)
    w, h = size
    top, bottom, sun, far, near = (_rgb(c) for c in PALETTES[seed % len(PALETTES)])
    img = Image.new("RGB", (1, h))
    for y in range(h):
        img.putpixel((0, y), _mix(top, bottom, min(1.0, y / (h * 0.62))))
    img = img.resize(size)
    glow = Image.new("RGB", size, (0, 0, 0))
    draw = ImageDraw.Draw(glow)
    x, y, r = w * rnd.uniform(0.2, 0.8), h * rnd.uniform(0.2, 0.42), h * rnd.uniform(0.04, 0.075)
    draw.ellipse([x - r * 2.6, y - r * 2.6, x + r * 2.6, y + r * 2.6], fill=_mix((0, 0, 0), sun, 0.35))
    glow = glow.filter(ImageFilter.GaussianBlur(r * 1.3))
    ImageDraw.Draw(glow).ellipse([x - r, y - r, x + r, y + r], fill=sun)
    img = Image.composite(Image.new("RGB", size, sun), img, glow.convert("L"))
    rows = rnd.randint(3, 5)
    for i in range(rows):
        t = i / max(1, rows - 1)
        base = h * (0.5 + 0.34 * t)
        waves = [(rnd.uniform(1.2, 2.4) * 2 ** k, rnd.uniform(0, 6.3), h * 0.11 / 1.9 ** k) for k in range(6)]
        points = [(px, base - sum(a * math.sin(f * (px / w + shift * (0.2 + t)) * 3.1 + p) for f, p, a in waves))
                  for px in range(0, w + 4, 4)]
        ImageDraw.Draw(img).polygon([(0, h), *points, (w, h)], fill=_mix(far, near, t))
    if seed % 3 == 0:                           # water: the picture above it, upside down and darker
        line = int(h * 0.74)
        mirror = img.crop((0, line - (h - line), w, line)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        mirror = Image.blend(mirror, Image.new("RGB", mirror.size, near), 0.35).filter(ImageFilter.GaussianBlur(3))
        img.paste(mirror, (0, line))
    return img


class Maker:
    def __init__(self) -> None:
        self.rnd = random.Random(11)

    def reserve(self, path: str, size: int, days: float = 30) -> None:
        """A file of ``size`` bytes or a few more, all but the first few not written: no two are the same."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "ab") as fh:
            if fh.tell() == 0:
                fh.write(self.rnd.randbytes(32))
                size += self.rnd.randrange(min(size // 3, 60 * KB))
            if size > fh.tell():
                os.posix_fallocate(fh.fileno(), 0, int(size))
        self.date(path, days)

    @staticmethod
    def date(path: str, days: float) -> None:
        when = round(NOW - days * DAY)
        os.utime(path, (when, when))

    def text(self, path: str, text: str, days: float = 30) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.date(path, days)

    def photo(self, path: str, seed: int, days: float, size=(1500, 1000)) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        exif = Image.Exif()
        taken = time.strftime("%Y:%m:%d %H:%M:%S", time.localtime(NOW - days * DAY))
        exif[0x010F], exif[0x0110], exif[0x0132] = "Example", "Example X100", taken
        ifd = exif.get_ifd(0x8769)
        ifd.update({0x829A: (1, 250), 0x829D: (56, 10), 0x8827: 200, 0x9003: taken, 0x920A: (23, 1),
                    0xA434: "Example 23mm F2"})
        landscape(seed, size).save(path, quality=90, exif=exif, dpi=(300, 300))
        self.reserve(path, self.rnd.randint(28, 72) * MB // 10, days)      # (as big as a camera's)


README_MD = """# Weather station

Reads a small sensor on the balcony and draws the last week as a graph.

## Running it

```bash
pip install -r requirements.txt
python -m station --port /dev/ttyUSB0
```

## How it works

- `station/sensor.py` reads one line every ten seconds
- `station/store.py` keeps a day per file
- `station/graph.py` draws temperature and rain
"""

CODE = '''"""Reads the sensor: one line every ten seconds."""
from dataclasses import dataclass


@dataclass
class Reading:
    when: float
    temperature: float
    humidity: float


def parse(line: str) -> Reading:
    when, temperature, humidity = line.split(",")
    return Reading(float(when), float(temperature), float(humidity))
'''


def _git(folder: str, *args: str, days: float = 0) -> None:
    when = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW - days * DAY))
    who = {"GIT_AUTHOR_NAME": "Alex", "GIT_AUTHOR_EMAIL": "alex@example.com", "GIT_COMMITTER_NAME": "Alex",
           "GIT_COMMITTER_EMAIL": "alex@example.com", "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when,
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    subprocess.run(["git", "-C", folder, *args], check=True, stdout=subprocess.DEVNULL, env={**os.environ, **who})


def project(m: Maker, base: str) -> None:
    p = os.path.join(base, "weather-station")
    m.text(f"{p}/README.md", README_MD, 3)
    m.text(f"{p}/requirements.txt", "pyserial\npillow\n", 60)
    m.text(f"{p}/docs/wiring.md", "# Wiring\n\nRed to 5 V, black to ground, yellow to pin 4.\n", 20)
    for i in range(14):
        m.reserve(f"{p}/data/2025-{i % 12 + 1:02}.csv", (40 + 37 * i % 90) * KB * 12, 30 - i)
    _git(p, "init", "-q", "-b", "main")
    _git(p, "add", ".")
    _git(p, "commit", "-qm", "Start with a plan", days=40)
    steps = [("sensor.py", "Read the sensor", 33), ("store.py", "Keep a day per file", 25),
             ("graph.py", "Draw temperature and rain", 12), ("__main__.py", "Run it with python -m station", 6)]
    for name, message, days in steps:
        m.text(f"{p}/station/{name}", CODE if name == "sensor.py" else f'"""{message}."""\n' + CODE[60:], days)
        m.text(f"{p}/tests/test_{name.strip('_')}", f'"""Tests: {message.lower()}."""\n', days)
        _git(p, "add", ".")
        _git(p, "commit", "-qm", message, days=days)

def video(path: str, work: str) -> None:
    """A minute of a slow pan, with two languages, subtitles and chapters."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    still = os.path.join(work, "still.png")
    landscape(3, (2400, 1350)).save(still)
    srt, meta = os.path.join(work, "s.srt"), os.path.join(work, "meta.txt")
    with open(srt, "w", encoding="utf-8") as fh:
        fh.write("1\n00:00:02,000 --> 00:00:06,000\nThe path follows the shore.\n")
    with open(meta, "w", encoding="utf-8") as fh:
        fh.write(";FFMETADATA1\ntitle=Coast walk\n")
        for i, name in enumerate(("The harbour", "Up the cliff", "The lighthouse")):
            fh.write(f"[CHAPTER]\nTIMEBASE=1/1\nSTART={i * 20}\nEND={i * 20 + 20}\ntitle={name}\n")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "24", "-i", still,
         "-f", "lavfi", "-i", "anoisesrc=a=0.02:c=brown:r=48000", "-i", srt, "-i", meta, "-t", "60",
         "-vf", "crop=1920:1080:x='min(t*8,480)':y=200", "-map", "0:v", "-map", "1:a", "-map", "1:a", "-map", "2:s",
         "-map_metadata", "3", "-map_chapters", "3", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-ac", "2", "-c:s", "srt", "-metadata:s:a:0", "language=eng", "-metadata:s:a:0", "title=Narration",
         "-metadata:s:a:1", "language=fra", "-metadata:s:a:1", "title=Commentaire", "-metadata:s:s:0", "language=eng",
         path], check=True)


def build(home: str, backup: str, work: str) -> None:
    m = Maker()
    h = home
    for name in ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos", "Projects"):
        os.makedirs(os.path.join(h, name), exist_ok=True)

    # pictures
    albums = [("2023 Mountains", 9, 800), ("2024 Coast", 12, 430), ("2025 Islands", 15, 120)]
    seed = 0
    for album, count, days in albums:
        for i in range(count):
            seed += 1
            m.photo(f"{h}/Pictures/{album}/IMG_{1000 + seed * 7}.jpg", seed, days - i * 0.4)
    for i, name in enumerate(("Dawn", "Harbour", "Valley", "Winter lake")):
        m.photo(f"{h}/Pictures/Wallpapers/{name}.jpg", 40 + i, 300 + i, (1920, 1200))

    # documents
    for i in range(12):
        m.reserve(f"{h}/Documents/Invoices/invoice-2025-{i + 1:02}.pdf", (90 + 13 * i) * KB, 340 - 28 * i)
    for name, size, days in (("Annual report 2024.docx", 2300, 350), ("Annual report 2025.docx", 2750, 4),
                             ("Budget 2025.xlsx", 480, 9), ("Budget 2026.xlsx", 510, 1), ("Floor plan.pdf", 6400, 210),
                             ("Presentation.pptx", 18400, 32), ("Travel insurance.pdf", 730, 95)):
        m.reserve(f"{h}/Documents/{name}", size * KB, days)
    for name in ("Apple pie", "Bread", "Lentil soup", "Pancakes", "Tomato sauce", "Vegetable curry"):
        m.text(f"{h}/Documents/Recipes/{name}.md", f"# {name}\n\nFor four people.\n\n1. Read it all first.\n" * 40, 500)
    m.text(f"{h}/Documents/Meeting notes.md", "# Meeting notes\n\n- The annual report is due on Friday\n- Alex brings the budget\n", 2)
    m.text(f"{h}/Documents/Reading list.txt", "The annual report of the library\nA short history of maps\n", 40)

    # downloads, music, video
    for name, size, days in (("linux-desktop-amd64.iso", 620 * MB, 15), ("dataset.tar.gz", 210 * MB, 50),
                             ("fonts.zip", 34 * MB, 80), ("manual.pdf", 9 * MB, 7), ("setup.exe", 88 * MB, 21),
                             ("podcast-episode-12.mp3", 46 * MB, 3)):
        m.reserve(f"{h}/Downloads/{name}", size, days)
    with zipfile.ZipFile(f"{h}/Downloads/website-backup.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for rel, size in (("website/index.html", 9), ("website/about.html", 6), ("website/contact.html", 4),
                          ("website/css/site.css", 18), ("website/js/app.js", 44), ("website/img/logo.svg", 7),
                          ("website/img/header.jpg", 92), ("website/blog/first-post.html", 12),
                          ("website/blog/second-post.html", 14), ("README.txt", 1)):
            z.writestr(rel, bytes(m.rnd.randrange(32, 120) for _ in range(size * KB)))
    m.date(f"{h}/Downloads/website-backup.zip", 1)
    for artist, album, tracks in (("The Example Band", "First Light", 11), ("The Example Band", "Long Way Round", 9),
                                  ("Sample Quartet", "Evenings", 8), ("Placeholder", "Lorem Ipsum", 12)):
        for i in range(tracks):
            m.reserve(f"{h}/Music/{artist}/{album}/{i + 1:02} - Track {i + 1}.flac", m.rnd.randint(14, 34) * MB, 600)
    video(f"{h}/Videos/Coast walk.mkv", work)
    m.date(f"{h}/Videos/Coast walk.mkv", 100)
    for name, size, days in (("Birthday.mp4", 310, 260), ("Garden time-lapse.mp4", 180, 70), ("Island ferry.mp4", 240, 118)):
        m.reserve(f"{h}/Videos/{name}", size * MB, days)

    # projects
    project(m, f"{h}/Projects")
    site = (("index.html", 9), ("about.html", 6), ("contact.html", 4), ("css/site.css", 18), ("js/app.js", 44),
            ("img/header.jpg", 92), ("img/team.jpg", 61), ("fonts/text.woff2", 38), ("blog/first-post.html", 12),
            ("blog/second-post.html", 14), ("blog/third-post.html", 11))
    for rel, size in site:
        m.reserve(f"{h}/Projects/website/{rel}", size * KB, 20)

    # the backup drive: older copies, not quite the same
    for name in ("Pictures", "Documents", "Projects/website", "Music/Sample Quartet"):
        shutil.copytree(os.path.join(h, name), os.path.join(backup, "Backup 2025", name))
    b = os.path.join(backup, "Backup 2025")
    shutil.rmtree(f"{b}/Pictures/Wallpapers")
    for name in sorted(os.listdir(f"{b}/Pictures/2025 Islands"))[-3:]:
        os.remove(f"{b}/Pictures/2025 Islands/{name}")
    for i in range(2):
        m.photo(f"{b}/Pictures/2025 Islands/IMG_{1290 + i * 7}.jpg", 60 + i, 119)
    os.remove(f"{b}/Documents/Budget 2026.xlsx")
    for rel, size, days in (("js/app.js", 41, 60), ("css/site.css", 17, 60), ("index.html", 8, 55), ("img/team.jpg", 48, 70)):
        os.remove(f"{b}/Projects/website/{rel}")
        m.reserve(f"{b}/Projects/website/{rel}", size * KB, days)
    m.reserve(f"{b}/Projects/website/blog/draft.html", 10 * KB, 50)
    shutil.copytree(f"{h}/Projects/website", f"{h}/Downloads/website (1)")
    os.remove(f"{h}/Downloads/website (1)/contact.html")
    os.makedirs(f"{backup}/Camera", exist_ok=True)

    # files that are in a cloud folder, for the Cloud page
    for name, size, days in (("Budget.xlsx", 480, 9), ("Contract.pdf", 910, 60), ("Holiday plan.docx", 130, 12),
                             ("Logo.svg", 24, 200), ("Presentation.pptx", 18400, 32), ("Scan 0012.pdf", 2200, 90)):
        m.reserve(f"{h}/OneDrive/{name}", size * KB, days)
    m.photo(f"{h}/OneDrive/Harbour.jpg", 14, 80)
    os.makedirs(f"{h}/OneDrive/Shared", exist_ok=True)
    for root, _dirs, _files in os.walk(h):
        if "/.git" not in root:
            m.date(root, m.rnd.uniform(1, 60))
