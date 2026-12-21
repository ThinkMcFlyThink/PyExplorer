"""
Tests for changing archives: services/archive_edit.py on zip, tar (plain and packed) and 7z files made by other
programs, checked with those programs again; that the old archive survives whatever goes wrong; and the interface:
dropping, pasting, deleting and renaming in an open archive.

    python tests/test_archive_edit.py
"""
from __future__ import annotations

import io
import os
import random
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-edit-cfg-")
BASE = os.path.realpath(tempfile.mkdtemp(prefix="pyx-edit-"))
os.environ["XDG_DATA_HOME"] = os.path.join(BASE, "share")

from explorer.core.tasks import Cancelled, CancelToken  # noqa: E402
from explorer.services import archive_edit as ae, archives  # noqa: E402
from explorer.services.archive_edit import Edit, Put  # noqa: E402

rng = random.Random(7)
SEVEN = bool(shutil.which("7z") or shutil.which("7zz"))


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def write(path: str, data=b"x") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data.encode() if isinstance(data, str) else data)
    return path


def content(path: str) -> dict:
    """{name: what is in it} - by our own reader, read anew."""
    archives._INDEXES.clear()
    index = archives.read_index(path)
    out = {}
    for m in index.walk():
        if m.is_dir:
            out[m.name + "/"] = None
        else:
            with archives.open_member(path, m.name) as fh:
                out[m.name] = fh.read()
    return out


def sound(path: str) -> None:
    """Other programs find nothing wrong with it."""
    tools = []
    if ae.family(path) == "zip":
        with zipfile.ZipFile(path) as z:
            if not z.namelist() or any(i.flag_bits & 1 for i in z.infolist()):
                pass
            elif z.testzip():
                check(False, f"Python finds a bad file in {path}")
        if shutil.which("unzip") and zipfile.ZipFile(path).namelist() and not any(i.flag_bits & 1 for i in zipfile.ZipFile(path).infolist()):
            tools.append(["unzip", "-tqq", path])
    elif ae.family(path) == "tar":
        tools.append(["tar", "-tf", path])
    if SEVEN and os.path.getsize(path) > 22:
        tools.append([archives.seven_zip(), "t", "-psecret", path])
    for tool in tools:
        done = subprocess.run(tool, capture_output=True, stdin=subprocess.DEVNULL)
        if done.returncode:
            check(False, f"{tool[0]} finds something wrong with {path}: {done.stdout.decode()[-400:]} {done.stderr.decode()[-400:]}")


def leftovers(folder: str) -> list:
    return [n for n in os.listdir(folder) if n.startswith(".")]


new1 = write(os.path.join(BASE, "in", "new one.txt"), b"fresh " * 5000)
new2 = write(os.path.join(BASE, "in", "ümlaut €.bin"), rng.randbytes(300_000))
folder = os.path.join(BASE, "in", "Photos")
write(os.path.join(folder, "2024", "a.jpg"), rng.randbytes(50_000))
write(os.path.join(folder, "b.txt"), "b")
os.makedirs(os.path.join(folder, "empty one"))
OLD = {"readme.txt": b"read me\n" * 400, "docs/a.txt": b"aaa", "docs/deep/b.txt": b"bbb" * 999, "docs/naïve.txt": b"n",
       "pic.png": rng.randbytes(120_000), "empty.txt": b""}


def make_zip(path: str, **kw) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("docs/"), "")
        for name, data in OLD.items():
            z.writestr(name, data)
        z.comment = b"a comment"
    return path


def expect(path: str, wanted: dict, message: str) -> None:
    sound(path)
    got = content(path)
    files = {k: v for k, v in got.items() if not k.endswith("/")}
    want = {k: v for k, v in wanted.items() if not k.endswith("/")}
    if files != want:
        check(False, f"{message}: files differ: {sorted(set(files) ^ set(want)) or [k for k in want if files.get(k) != want[k]]}")
    missing = {k for k in wanted if k.endswith("/")} - set(got)
    if missing or leftovers(os.path.dirname(path)):
        check(False, f"{message}: folders {missing}, left behind {leftovers(os.path.dirname(path))}")
    check(True, message)


def everything(path: str, how: str) -> None:
    """The same changes for every kind of archive."""
    put, left = ae.gather([new1, new2, folder], "docs")
    result = ae.change(path, Edit(adds=put))
    now = dict(OLD)
    now.update({"docs/new one.txt": open(new1, "rb").read(), "docs/ümlaut €.bin": open(new2, "rb").read(), "docs/Photos/b.txt": b"b",
                "docs/Photos/2024/a.jpg": open(os.path.join(folder, "2024", "a.jpg"), "rb").read(), "docs/Photos/empty one/": None})
    check(result.added == 4 and not result.errors and sorted(result.done) == sorted(p.path for p in put if not p.is_dir) and not left,
          f"{how}: files and a folder put into docs")
    expect(path, now, "...they are there, with everything that was")
    write(new1, b"newer " * 10)
    result = ae.change(path, Edit(adds=ae.gather([new1], "docs")[0], removes={"docs/deep", "pic.png"}))
    now["docs/new one.txt"] = open(new1, "rb").read()
    now = {k: v for k, v in now.items() if not k.startswith("docs/deep") and k != "pic.png"}
    expect(path, now, "a file replaced, another and a whole folder taken out, in one go")
    ae.change(path, Edit(renames={"docs/Photos": "Pictures of 2024 ü", "readme.txt": "docs/READ ME.txt"}))
    now = {("Pictures of 2024 ü" + k[len("docs/Photos"):] if k.startswith("docs/Photos") else "docs/READ ME.txt" if k == "readme.txt" else k): v
           for k, v in now.items()}
    expect(path, now, "a folder renamed, with all in it; a file moved to another folder")
    ae.change(path, Edit(adds=[Put("", "brand new", True), Put("", "brand new/blank.txt")]))
    now.update({"brand new/": None, "brand new/blank.txt": b""})
    expect(path, now, "a new folder, a new empty file")
    write(new1, b"fresh " * 5000)


print("zip")
z = make_zip(os.path.join(BASE, "z", "plain.zip"))
before = {i.filename: (i.compress_size, i.CRC, i.date_time, i.external_attr) for i in zipfile.ZipFile(z).infolist()}
everything(z, "zip")
after = {i.filename: (i.compress_size, i.CRC, i.date_time, i.external_attr) for i in zipfile.ZipFile(z).infolist()}
check(all(after[n] == before[n] for n in ("docs/a.txt", "empty.txt", "docs/naïve.txt")) and zipfile.ZipFile(z).comment == b"a comment",
      "what was in it is untouched: packed size, date, attributes, the comment")
tool = os.path.join(BASE, "tool.sh")
write(tool, "#!/bin/sh\n")
os.chmod(tool, 0o755)
os.utime(tool, (1_500_000_000, 1_500_000_000))
ae.change(z, Edit(adds=ae.gather([tool], "")[0]))
info = zipfile.ZipFile(z).getinfo("tool.sh")
check(info.external_attr >> 16 & 0o777 == 0o755 and abs(time.mktime(info.date_time + (0, 0, -1)) - 1_500_000_000) <= 2, "what goes in keeps its date and permissions")
ae.change(z, Edit(copies={"tool.sh": "tool (2).sh", "docs": "docs again"}))
check(content(z)["docs again/a.txt"] == b"aaa" and content(z)["tool (2).sh"] == b"#!/bin/sh\n" and content(z)["docs/a.txt"] == b"aaa", "duplicated inside it")
sound(z)

print("zips by other programs")
work = os.path.join(BASE, "w")
for name, data in OLD.items():
    write(os.path.join(work, name), data)
if shutil.which("zip"):
    streamed = os.path.join(BASE, "z2", "streamed.zip")
    os.makedirs(os.path.dirname(streamed))
    with open(streamed, "wb") as out:                       # (written to a pipe: the sizes follow the data)
        subprocess.run("zip -qr - . | cat", shell=True, cwd=work, stdout=out, check=True)
    check(any(i.flag_bits & 8 for i in zipfile.ZipFile(streamed).infolist()), "one that was written to a pipe")
    everything(streamed, "...can be changed all the same")
    locked = os.path.join(BASE, "z3", "locked.zip")
    os.makedirs(os.path.dirname(locked))
    subprocess.run(["zip", "-qr", "-P", "secret", locked, "."], cwd=work, check=True)
    ae.change(locked, Edit(removes={"docs/deep"}, renames={"readme.txt": "renamed.txt"}))
    with zipfile.ZipFile(locked) as check_zip:
        check(check_zip.read("renamed.txt", b"secret") == OLD["readme.txt"] and "docs/deep/b.txt" not in check_zip.namelist(),
              "one with a password: taking out and renaming needs no password, and what is left still opens with it")
    if SEVEN:
        put = ae.gather([new1], "")[0]
        for password in ("", "wrong"):
            try:
                ae.change(locked, Edit(adds=put), password=password)
                check(False, "a password is needed")
            except ae.NeedsPassword as exc:
                check(True, f"adding to it: {exc}")
        ae.change(locked, Edit(adds=put), password="secret")
        listed = subprocess.run([archives.seven_zip(), "l", "-slt", locked], capture_output=True).stdout.decode()
        block = next(b for b in listed.split("\n\n") if "Path = new one.txt" in b)
        out = subprocess.run([archives.seven_zip(), "x", "-so", "-psecret", locked, "new one.txt"], capture_output=True).stdout
        check("Encrypted = +" in block and out == open(new1, "rb").read() and not leftovers(os.path.dirname(locked)), "...with it, the new file is locked, too")
old_names = os.path.join(BASE, "z4", "dos.zip")
os.makedirs(os.path.dirname(old_names))
with zipfile.ZipFile(old_names, "w") as zz:
    zz.writestr("XXXX.txt", "umlauts")
raw = open(old_names, "rb").read().replace(b"XXXX.txt", "äöü€".replace("€", "x").encode("cp437") + b".txt")
write(old_names, raw)
ae.change(old_names, Edit(adds=ae.gather([tool], "")[0]))
check(content(old_names)["äöüx.txt"] == b"umlauts" and zipfile.ZipFile(old_names).read("äöüx.txt") == b"umlauts", "names in an old alphabet stay as they are")
ae.change(old_names, Edit(renames={"äöüx.txt": "日本.txt"}))
check(zipfile.ZipFile(old_names).read("日本.txt") == b"umlauts", "...and can become any other")
front = os.path.join(BASE, "z5", "front.zip")
write(front, b"#!/bin/sh\necho something in front\n" + open(make_zip(os.path.join(BASE, "z5b", "x.zip")), "rb").read())
ae.change(front, Edit(adds=ae.gather([new1], "docs")[0], removes={"readme.txt"}))
check(open(front, "rb").read(9) == b"#!/bin/sh" and content(front)["docs/new one.txt"] == open(new1, "rb").read() and "readme.txt" not in content(front),
      "something in front of the zip (a self-extracting one) stays there")
sound(front)
many = os.path.join(BASE, "z6", "many.zip")
os.makedirs(os.path.dirname(many))
with zipfile.ZipFile(many, "w") as zz:
    for n in range(70_000):
        zz.writestr(f"d{n % 70}/f{n}.txt", str(n))
began = time.monotonic()
ae.change(many, Edit(adds=ae.gather([new1], "d5")[0], removes={"d7"}))
took = time.monotonic() - began
with zipfile.ZipFile(many) as zz:
    check(len(zz.namelist()) == 69_001 and zz.read("d66/f69996.txt") == b"69996" and zz.read("d5/new one.txt"), f"70,000 files in it: {took:.1f} s")
sound(many)
empty = write(os.path.join(BASE, "z7", "empty.zip"), zipfile.ZipFile(io.BytesIO(), "w").close() or b"PK\x05\x06" + b"\0" * 18)
ae.change(empty, Edit(adds=ae.gather([new1], "")[0]))
zero = write(os.path.join(BASE, "z7", "zero.zip"), b"")
ae.change(zero, Edit(adds=ae.gather([folder], "")[0]))
check(content(empty)["new one.txt"] and content(zero)["Photos/b.txt"] == b"b", "an empty zip, and an empty file called .zip")
epub = os.path.join(BASE, "z8", "book.epub")
os.makedirs(os.path.dirname(epub))
with zipfile.ZipFile(epub, "w") as zz:
    zz.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
    zz.writestr("META-INF/container.xml", "<x/>", zipfile.ZIP_DEFLATED)
ae.change(epub, Edit(adds=ae.gather([new1], "OEBPS")[0]))
check(zipfile.ZipFile(epub).infolist()[0].filename == "mimetype" and open(epub, "rb").read()[38:58] == b"application/epub+zip", "the order in it stays (a book's first file must be first)")
big = os.path.join(BASE, "z9", "sparse.zip")
os.makedirs(os.path.dirname(big))
real_limit = ae._MAX32
put = ae.gather([new2], "")[0]
shutil.copy(z, big)
ae._MAX32, real = 100_000, ae._MAX32                        # (as if 32 bits ended there: the 64-bit fields are used)
try:
    with open(big, "rb") as fh:
        data = fh.read()
    with io.BytesIO() as dst:
        entry, crc = ae._add_to_zip(dst, put[0], 5, ae._Meter(1, None, None))
        record = struct.unpack_from("<4x6H3L5H2L", entry)
        check(record[8] == 100_000 and struct.unpack_from("<HHQ", entry, 46 + record[9])[2] == os.path.getsize(new2), "a size beyond 32 bits goes into the 64-bit field")
finally:
    ae._MAX32 = real

print("tar")
for ending, mode in ((".tar", "w"), (".tar.gz", "w:gz"), (".tar.xz", "w:xz"), (".tbz2", "w:bz2")):
    path = os.path.join(BASE, "t" + mode.replace(":", ""), "a" + ending)
    os.makedirs(os.path.dirname(path))
    with tarfile.open(path, mode) as t:
        for name in ("docs", *OLD):
            t.add(os.path.join(work, name), name, recursive=False)
    everything(path, ending)
links = os.path.join(BASE, "tl", "links.tar")
src = os.path.join(BASE, "links")
long_name = "/".join(["a rather long folder name"] * 8) + "/file.txt"
write(os.path.join(src, "real.txt"), "real")
write(os.path.join(src, long_name), "long")
os.symlink("real.txt", os.path.join(src, "soft"))
os.link(os.path.join(src, "real.txt"), os.path.join(src, "zz hard"))
os.makedirs(os.path.dirname(links))
for fmt in ("gnu", "pax", "oldgnu"):
    subprocess.run(["tar", "--format", fmt, "-cf", links, "-C", src, "."], check=True)
    ae.change(links, Edit(adds=ae.gather([new1], "x")[0]))
    out = os.path.join(BASE, "tl-out", fmt)
    os.makedirs(out)
    subprocess.run(["tar", "-xf", links, "-C", out], check=True)
    if os.readlink(os.path.join(out, "soft")) != "real.txt" or open(os.path.join(out, "zz hard")).read() != "real" or \
            open(os.path.join(out, long_name)).read() != "long" or not os.path.exists(os.path.join(out, "x", "new one.txt")):
        check(False, f"{fmt}: links or long names")
check(True, "links in it (which we don't show) and very long names stay, in every dialect of tar")
first = "real.txt" if tarfile.open(links).getmember("./zz hard").islnk() else "zz hard"
try:
    ae.change(links, Edit(removes={first}))
    check(False, "a file others are only names for")
except OSError as exc:
    check("another name" in str(exc), "a file that others are only another name for isn't taken from under them")
ae.change(links, Edit(renames={first: "renamed"}))
out = os.path.join(BASE, "tl-out", "renamed")
os.makedirs(out)
subprocess.run(["tar", "-xf", links, "-C", out], check=True)
check(sorted(open(os.path.join(out, n)).read() for n in ("renamed", "real.txt", "zz hard") if os.path.exists(os.path.join(out, n))) == ["real", "real"],
      "...renamed, the other names follow")

if SEVEN:
    print("7z")
    path = os.path.join(BASE, "7", "a.7z")
    os.makedirs(os.path.dirname(path))
    subprocess.run([archives.seven_zip(), "a", "-bso0", path, "."], cwd=work, check=True)
    everything(path, "7z")
    star = write(os.path.join(BASE, "in", "st*r?.txt"), "star")
    ae.change(path, Edit(adds=ae.gather([star], "")[0]))
    ae.change(path, Edit(removes={"st*r?.txt"}))
    check("st*r?.txt" not in content(path) and "docs/a.txt" in content(path), "a name with * and ? in it means itself only")
    locked = os.path.join(BASE, "7b", "locked.7z")
    os.makedirs(os.path.dirname(locked))
    subprocess.run([archives.seven_zip(), "a", "-bso0", "-psecret", locked, "."], cwd=work, check=True)
    ae.change(locked, Edit(adds=ae.gather([new1], "")[0]), password="secret")
    out = subprocess.run([archives.seven_zip(), "x", "-so", "-psecret", locked, "new one.txt"], capture_output=True).stdout
    check(out == open(new1, "rb").read(), "one with a password")

print("whatever goes wrong, the old archive stays")
z = make_zip(os.path.join(BASE, "bad", "x.zip"))
targz = os.path.join(BASE, "bad", "x.tar.gz")
with tarfile.open(targz, "w:gz") as t:
    t.add(work, "w")
olds = {p: open(p, "rb").read() for p in (z, targz)}


def stays(what: str, fn) -> None:
    for path in olds:
        try:
            fn(path)
            check(False, f"{what}: it should have failed")
        except (OSError, Cancelled):
            pass
        if open(path, "rb").read() != olds[path] or leftovers(os.path.dirname(path)):
            check(False, f"{what}: {path} changed, or something was left behind: {leftovers(os.path.dirname(path))}")
    check(True, what)


class Stop(CancelToken):
    def __init__(self, after: int) -> None:
        super().__init__()
        self.after = after

    def check(self) -> None:
        self.after -= 1
        if self.after < 0:
            raise Cancelled()


put = ae.gather([new2, folder], "")[0]
for after in (0, 1, 3):
    stays(f"cancelled (after {after} steps)", lambda p, a=after: ae.change(p, Edit(adds=put), token=Stop(a)))
real = os.fsync
os.fsync = lambda fd: (_ for _ in ()).throw(OSError(28, "No space left on device"))
stays("the drive is full", lambda p: ae.change(p, Edit(adds=put)))
os.fsync = real
real = ae._crc_in_zip, ae._check_tar
ae._crc_in_zip = lambda *a: 12345
ae._check_tar = lambda *a: (_ for _ in ()).throw(OSError("didn't arrive"))
stays("a file that doesn't arrive as it was: found when it is read back", lambda p: ae.change(p, Edit(adds=put)))
ae._crc_in_zip, ae._check_tar = real
gone = Put(os.path.join(BASE, "in", "gone.txt"), "gone.txt", False, 5)
r = ae.change(z, Edit(adds=[gone, *ae.gather([new1], "")[0]]))
check(r.errors and "gone.txt" in r.errors[0] and r.added == 1 and "new one.txt" in content(z) and "gone.txt" not in content(z), "a file that can't be read is left out, and said; the rest goes in")
for cut in (50, 2000):
    broken = write(os.path.join(BASE, "bad2", f"cut{cut}.zip"), olds[z][:-cut])
    try:
        ae.change(broken, Edit(removes={"readme.txt"}))
        check(False, "damaged")
    except OSError:
        check(open(broken, "rb").read() == olds[z][:-cut], f"a damaged zip isn't made worse ({cut} bytes cut off)")
scrambled = bytearray(olds[z])
for n in range(200):
    bad = bytearray(olds[z])
    for _ in range(rng.randint(1, 6)):
        bad[rng.randrange(len(bad))] = rng.randrange(256)
    path = write(os.path.join(BASE, "bad3", "x.zip"), bytes(bad))
    archives._INDEXES.clear()
    try:
        ae.change(path, Edit(adds=ae.gather([tool], "")[0]))
    except (OSError, ValueError, struct.error) as exc:
        if not isinstance(exc, OSError):
            check(False, f"a damaged zip: {type(exc).__name__} {exc}")
        if open(path, "rb").read() != bytes(bad):
            check(False, "a damaged zip was changed")
check(not leftovers(os.path.join(BASE, "bad3")), "200 zips with damage here and there: changed properly, or refused and left alone")
os.chmod(os.path.join(BASE, "bad"), 0o500)
check(os.geteuid() == 0 or "may not write" in ae.why_not(z), "a folder that can't be written to: said beforehand")
os.chmod(os.path.join(BASE, "bad"), 0o700)
check("can only be read" in ae.why_not(write(os.path.join(BASE, "r", "x.rar"))) and ae.family("x.iso") == "" and ae.family("x.gz") == "", "rar, iso, a single .gz: can only be read")
os.symlink(z, os.path.join(BASE, "link.zip"))
ae.change(os.path.join(BASE, "link.zip"), Edit(adds=ae.gather([tool], "")[0]))
check(os.path.islink(os.path.join(BASE, "link.zip")) and "tool.sh" in content(z), "through a link to it: the real one is changed, the link stays a link")
os.chmod(z, 0o640)
ae.change(z, Edit(removes={"tool.sh"}))
check(os.stat(z).st_mode & 0o777 == 0o640, "its permissions stay")

# ======================================================================
print("in the app")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.services import trash  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.context_menu import build_background_menu, build_item_menu  # noqa: E402
from explorer.ui.drag import DropSession  # noqa: E402
from explorer.ui.models.file_model import paths_to_mime  # noqa: E402
from explorer.vfs.archive import archive_uri  # noqa: E402


def spin(cond=lambda: False, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    app.processEvents()
    return cond()


trash.use(trash.FreedesktopTrash(mounts=lambda: [("/dev/a", "/", "ext4")]))
ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()
spin(timeout=0.2)
c = ctx.commands
said, asked = [], []
dialogs.confirm = lambda *a, **k: (asked.append(a[2]), True)[1]
dialogs.show_errors = lambda parent, title, errors: said.append((title, errors))
D = os.path.join(BASE, "ui")
box = make_zip(os.path.join(D, "box.zip"))
tab = c.active_tab()
idle = lambda: not tab._loading and not ctx.jobs.running()      # noqa: E731
names = lambda: sorted(e.name for e in tab.listing.visible)      # noqa: E731
U = lambda inner="": archive_uri(box, inner)      # noqa: E731
tab.navigate(U("docs"))
check(spin(lambda: idle() and names() == ["a.txt", "deep", "naïve.txt"]), "an archive, open like a folder")
check(tab.place_bar.isVisible() and "Drop or paste" in tab.place_bar.label.text(), "...says that files can be dropped or pasted into it")


class Event:
    """A drag's event: just what is asked of it."""

    def __init__(self, keys=Qt.KeyboardModifier.NoModifier):
        self.keys = keys

    def buttons(self): return Qt.MouseButton.LeftButton                         # noqa: E704
    def modifiers(self): return self.keys                                       # noqa: E704
    def possibleActions(self): return Qt.DropAction.CopyAction | Qt.DropAction.MoveAction     # noqa: E704, N802
    def setDropAction(self, action): pass                                       # noqa: E704, N802
    def accept(self): pass                                                      # noqa: E704
    def ignore(self): pass                                                      # noqa: E704


SHIFT = Qt.KeyboardModifier.ShiftModifier
CTRL = Qt.KeyboardModifier.ControlModifier
mine = write(os.path.join(D, "mine.txt"), "mine")
session = DropSession(ctx, paths_to_mime([mine]))
plan = session.aim(Event(), U("docs"))
check(plan.op == "copy" and session.describe(U("docs"), plan).startswith("Copy “mine.txt” to “docs”"), "files dragged over it: the hint says they are copied in")
session.drop(Event(), U("docs"))
check(spin(lambda: idle() and "mine.txt" in names()) and os.path.exists(mine), "dropped: they are in it")
check(spin(lambda: [e.name for e in tab.selected_entries()] == ["mine.txt"]), "...and selected")
sound(box)
write(mine, "mine, newer")
answers = iter([("rename", False), ("overwrite", False), ("skip", False)])
dialogs.ask_conflict = lambda parent, src, dst: (asked.append((src.name, src.size, dst.size)), next(answers))[1]
c.copy([mine])
c.paste(U("docs"))
check(spin(lambda: idle() and "mine (2).txt" in names()) and asked[-1] == ("mine.txt", 11, 4), "pasted where it is already: you are asked; both kept")
c.paste(U("docs"))
check(spin(lambda: idle() and content(box)["docs/mine.txt"] == b"mine, newer"), "...or replaced")
c.paste(U("docs"))
spin(idle)
check(len(names()) == 5, "...or skipped")
goes = write(os.path.join(D, "goes", "in.txt"), "goes in")
session = DropSession(ctx, paths_to_mime([os.path.dirname(goes)]))
check(session.aim(Event(SHIFT), U()).op == "move", "with Shift: moved")
session.drop(Event(SHIFT), U())
check(spin(lambda: idle() and not os.path.exists(goes)) and content(box)["goes/in.txt"] == b"goes in", "...in the archive, then gone from where it was")
check([i.name for i in trash.items()] == ["goes"], "...to the trash")
c.cut([U("docs/deep")])
tab.navigate(D)
spin(lambda: tab.path == D and idle())
c.paste()
check(spin(lambda: os.path.exists(os.path.join(D, "deep", "b.txt")) and idle() and "docs/deep/b.txt" not in content(box)), "cut from it and pasted into a folder: out of the archive, into the folder")
tab.navigate(U("docs"))
spin(lambda: tab.path == U("docs") and idle())
session = DropSession(ctx, paths_to_mime([U("docs/a.txt")]))
check((session.aim(Event(), U()).op, session.aim(Event(CTRL), U()).op, session.aim(Event(), U("docs")).op) == ("move", "copy", None), "dragged to another folder of the same archive: moved; with Ctrl copied")
session.drop(Event(), U())
check(spin(lambda: idle() and "a.txt" not in names()) and content(box)["a.txt"] == b"aaa", "...done")
c.duplicate([U("readme.txt")])
check(spin(lambda: idle() and "readme (2).txt" in content(box)), "duplicated (Ctrl+D)")
c.rename_to(tab, U("docs/mine.txt"), "renamed.txt")
check(spin(lambda: idle() and "renamed.txt" in names() and "mine.txt" not in names()), "renamed (F2)")
c.rename_to(tab, U("docs/renamed.txt"), "mine (2).txt")
check(spin(lambda: said and "already" in said[-1][1][0]) and "renamed.txt" in names(), "...never onto another")
dialogs.ask_string = lambda *a, **k: "Made here"
c.new_folder(tab)
check(spin(lambda: idle() and "Made here" in names()), "a new folder in it")
dialogs.ask_string = lambda *a, **k: "blank.txt"
c.new_file(tab)
check(spin(lambda: idle() and "blank.txt" in names()), "a new empty file in it")
asked.clear()
c.delete([U("docs/blank.txt"), U("docs/Made here")])
check(spin(lambda: idle() and "Made here" not in names()) and "cannot be undone" in asked[0], "Delete: asks, and takes them out")
menu = [a.text() for a in build_item_menu(ctx, tab, [e for e in tab.listing.visible if e.name == "renamed.txt"]).actions()]
check({"Cut", "Rename", "Delete from the archive", "Duplicate", "Extract…"} <= set(menu) and "Pin to top" in menu, "the right-click menu has it all")
check({"Paste", "New folder…", "Add files…"} <= {a.text() for a in build_background_menu(ctx, tab).actions()}, "...the empty space's, too")
inner = make_zip(os.path.join(D, "other.zip"))
c.start_transfer([archive_uri(inner, "readme.txt")], U("docs"), move=False)
check(spin(lambda: idle() and "readme.txt" in names()), "from one archive into another")
c.start_transfer([box], U(), move=False)
check(spin(lambda: said and "itself" in said[-1][1][0]), "not into itself")
sound(box)
check(not leftovers(D), "nothing left behind")
rar = write(os.path.join(D, "old.rar"), b"Rar!")
check(DropSession(ctx, paths_to_mime([mine])).aim(Event(), archive_uri(rar)).op is None, "onto a rar: it says that it can only be read")
second = main.panel_area.split_panel(main.panel_area.active_panel, "right").active_tab
second.navigate(U("docs"))
spin(lambda: second.path == U("docs") and not second._loading)
c.delete([U("docs/readme.txt")])
check(spin(lambda: "readme.txt" not in [e.name for e in second.listing.visible] and "readme.txt" not in names()), "the same archive open twice: both follow")
if SEVEN and shutil.which("zip"):
    locked = os.path.join(D, "locked.zip")
    subprocess.run(["zip", "-qr", "-P", "secret", locked, "."], cwd=work, check=True)
    typed = iter(["wrong", "secret"])
    dialogs.ask_string = lambda *a, **k: (asked.append(a[2]), next(typed))[1]
    c.start_transfer([mine], archive_uri(locked), move=False)
    check(spin(lambda: "mine.txt" in {m.name for m in archives.read_index(locked).members.values()}, 15) and "isn't the password" in asked[-1], "one with a password: it is asked for, until it fits")
ctx.runner.shutdown()

print("\nARCHIVE EDITING TESTS PASSED")
main.close()
sys.stdout.flush()
os._exit(0)
