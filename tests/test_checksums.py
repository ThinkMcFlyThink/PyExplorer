"""
Tests for checksum files: services/checksums.py against the system's own sha256sum and md5sum, lists in every format
it reads, what a hostile list could try, and the Checksums utility.

    python tests/test_checksums.py
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-sums-cfg-")
BASE = os.path.realpath(tempfile.mkdtemp(prefix="pyx-sums-"))
os.environ["XDG_DATA_HOME"] = os.path.join(BASE, "share")

from explorer.core.tasks import Cancelled, CancelToken  # noqa: E402
from explorer.services import checksums as cs  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def write(path: str, data="x") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data.encode() if isinstance(data, str) else data)
    return path


def refused(fn, *args) -> bool:
    try:
        fn(*args)
    except ValueError:
        return True
    return False


fs, token = LocalFileSystem(), CancelToken()
ROOT = os.path.join(BASE, "Photos")
NAMES = ["b.txt", "a 10.txt", "a 9.txt", "2024/Summer/IMG 1.JPG", "2024/ümlaut €.txt", "back\\slash", "new\nline.txt", ".hidden", "-n", " lead", "empty"]
for n, name in enumerate(NAMES):
    write(os.path.join(ROOT, name), b"" if name == "empty" else os.urandom(1000 * n + 7))
write(os.path.join(ROOT, "big.bin"), os.urandom(3 * 1024 * 1024 + 5))
os.symlink("/etc/hostname", os.path.join(ROOT, "link"))
os.symlink(BASE, os.path.join(ROOT, "link to folder"))

print("making a list")
files = cs.gather(fs, [ROOT], token)
check(files.base == ROOT and len(files.rows) == len(NAMES) + 1 and files.links == 2, "all files in the folder and below; links are left out")
names = [r.name for r in files.rows]
check(names.index("a 9.txt") < names.index("a 10.txt") < names.index("b.txt"), "in the order people would list them")
read = cs.Meter()
cs.work_out(fs, files.rows, "sha256", token, None, read.add)
check(all(r.digest == hashlib.sha256(open(r.path, "rb").read()).hexdigest() for r in files.rows) and
      read.done == sum(r.size for r in files.rows), "each one's checksum, and every byte counted")
target = cs.default_name(fs, [ROOT], files, "sha256")
check(target == os.path.join(ROOT, "Photos.sha256"), "kept in the folder itself, so that it goes along with it")
cs.write_list(target, files.rows)
for algorithm, tool in (("sha256", "sha256sum"), ("md5", "md5sum"), ("sha1", "sha1sum"), ("sha512", "sha512sum"), ("blake2b", "b2sum")):
    if not shutil.which(tool):
        print(f"  --  no {tool} here: not compared")
        continue
    cs.work_out(fs, files.rows, algorithm, token)
    ours = os.path.join(BASE, "list" + cs.ALGORITHMS[algorithm].ext)
    cs.write_list(ours, files.rows)
    done = subprocess.run([tool, "--strict", "-c", ours], cwd=ROOT, capture_output=True)
    if done.returncode:
        check(False, f"{tool}: {done.stderr.decode()} {done.stdout.decode()[-300:]}")
    theirs = subprocess.run([tool, "--", *names], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8", "surrogateescape")
    if cs.parse_list(theirs, "x" + cs.ALGORITHMS[algorithm].ext).entries != cs.parse_list(cs.list_text(files.rows), ours).entries:
        check(False, f"a list by {tool} isn't read the same")
check(True, "sha256sum, md5sum, sha1sum, sha512sum and b2sum agree with ours, and we with theirs - odd names too")

print("stopped on the way")
many = [os.path.join(ROOT, "many", f"{n:03}.bin") for n in range(200)]
for path in many:
    write(path, b"x" * 1000)


def rows_for():
    return [cs.Row(os.path.basename(path), path) for path in many]


class After:
    """A token: cancelled once it was asked so many times."""

    def __init__(self, count):
        self.left = count

    def check(self):
        self.left -= 1
        if self.left < 0:
            raise Cancelled()

    @property
    def cancelled(self):
        return self.left < 0


rows, settled = rows_for(), []
try:
    cs.work_out(fs, rows, "blake2b", After(60), settle=settled.append)
    stopped = False
except Cancelled:
    stopped = True
check(stopped and 0 < len(settled) < 100 and {r.state for r in rows} <= {cs.DONE, cs.WAITING}, f"cancelled: every thread stops, none goes on with the rest ({len(settled)} of 200)")
rows, settled = rows_for(), []


def trouble(row):
    settled.append(row)
    if len(settled) == 20:
        raise ValueError("a mistake")


try:
    cs.work_out(fs, rows, "blake2b", token, settle=trouble)
    said = ""
except ValueError as exc:
    said = str(exc)
check(said == "a mistake" and len(settled) < 60, f"something goes wrong in one of them: the others stop too, and it is told ({len(settled)})")
rows, settled = rows_for(), []
cs.work_out(fs, rows, "blake2b", token, settle=settled.append)
check(len(settled) == 200 and {r.state for r in rows} == {cs.DONE} and len({r.digest for r in rows}) == 1, "left alone: all of them, each once")
shutil.rmtree(os.path.join(ROOT, "many"))

print("checking a list")


def checked(path=target, outside=False):
    listed = cs.read_list(fs, path)
    files = cs.rows_of(fs, path, listed, outside)
    cs.verify(fs, files, listed.algorithm, token)
    files.rows += cs.not_listed(fs, path, files, token)
    return {r.name: r.state for r in files.rows}


result = checked()
check(set(result.values()) == {cs.SAME} and len(result) == len(NAMES) + 1, "nothing changed: all the same, and the list itself doesn't count")
write(os.path.join(ROOT, "b.txt"), "something else")
os.remove(os.path.join(ROOT, "a 9.txt"))
write(os.path.join(ROOT, "2024", "new.txt"))
os.chmod(os.path.join(ROOT, "empty"), 0)
result = checked()
check((result["b.txt"], result["a 9.txt"], result["2024/new.txt"], result["big.bin"]) == (cs.CHANGED, cs.MISSING, cs.EXTRA, cs.SAME),
      "one changed, one gone, one added: each is told apart")
check(os.geteuid() == 0 or result["empty"] == cs.UNREAD, "...and one that can't be read")
os.chmod(os.path.join(ROOT, "empty"), 0o644)
data = bytearray(open(os.path.join(ROOT, "big.bin"), "rb").read())
data[2_000_000] ^= 1
st = os.stat(os.path.join(ROOT, "big.bin"))
write(os.path.join(ROOT, "big.bin"), bytes(data))
os.utime(os.path.join(ROOT, "big.bin"), ns=(st.st_atime_ns, st.st_mtime_ns))
check(checked()["big.bin"] == cs.CHANGED, "a single bit in 3 MB, with the same size and date: noticed")

print("lists by others")
one = write(os.path.join(BASE, "dl", "x.iso"), "hello")
H = {a: cs.hasher(a) for a in ("sha256", "md5", "sha1", "crc32")}
for h in H.values():
    h.update(b"hello")
H = {a: h.hexdigest() for a, h in H.items()}
for name, text in (("SHA256SUMS", f"{H['sha256']} *x.iso\n"), ("x.iso.sha256", H["sha256"].upper() + "\n"), ("CHECKSUMS.txt", f"# made by us\nSHA256 (x.iso) = {H['sha256']}\n"),
                   ("x.md5", f"; comment\r\n{H['md5']}  x.iso\r\n"), ("md5sums.txt", f"MD5 (x.iso) = {H['md5']}\n"), ("x.sfv", f"; sfv\nx.iso {H['crc32'].upper()}\n"),
                   ("wrong name.md5", f"{H['sha1']}  ./x.iso\n")):
    path = write(os.path.join(BASE, "dl", name), text)
    result = checked(path)
    if list(result.values()) != [cs.SAME]:
        check(False, f"{name}: {result}")
    os.remove(path)
check(True, "GNU, BSD, .sfv, only the checksum, capitals, comments, the wrong ending: all understood")
path = write(os.path.join(BASE, "dl", "w.sha256"), ("\ufeff" + f"{H['sha256']}  x.iso\r\n").encode("utf-8"))
check(checked(path)["x.iso"] == cs.SAME, "a mark at the start, as Windows' Notepad leaves it")
check(refused(cs.parse_list, "just text\nand more", "a.sha256") and refused(cs.parse_list, "", "a.md5"), "no checksums in it: said")
check([cs.is_list(n) for n in ("a.sha256", "SHA256SUMS", "md5sum.txt", "Fedora-sha256", "notes.txt", "photo.jpg", "sha.txt")] ==
      [True, True, True, True, False, False, False], "which files are lists")
check(cs.same_checksum("not one") is None and cs.same_checksum(" ".join(H["md5"][i:i + 4] for i in range(0, 32, 4))) == H["md5"], "a pasted one, however it is written")

print("a list that means harm")
secret = write(os.path.join(BASE, "secret.txt"), "hello")
bad = write(os.path.join(BASE, "dl", "bad.sha256"), "".join(f"{H['sha256']}  {n}\n" for n in (
    "../secret.txt", secret, "/dev/zero", "sub/../../secret.txt", "//evil/share/x", "C:\\x", "\\\\evil\\share\\x")))
began = time.monotonic()
result = checked(bad)
check(time.monotonic() - began < 3 and cs.SAME not in result.values() and
      all(s in (cs.OUTSIDE, cs.MISSING) for n, s in result.items() if n != "x.iso" and not n.endswith(".sha256")), f"nothing outside its own folder is read {result}")
os.remove(bad)
fifo = os.path.join(BASE, "dl", "pipe")
os.mkfifo(fifo)
os.symlink("/dev/zero", os.path.join(BASE, "dl", "endless"))
bad = write(os.path.join(BASE, "dl", "bad.sha256"), f"{H['sha256']}  pipe\n{H['sha256']}  endless\n")
result = checked(bad)
check(result["pipe"] == cs.UNREAD and result["endless"] == cs.UNREAD, "things that never end aren't read: a pipe, a link to /dev/zero")
for p in (fifo, os.path.join(BASE, "dl", "endless"), bad):
    os.remove(p)
elsewhere = write(os.path.join(BASE, "lists", "mine.sha256"), f"{H['sha256']}  {secret}\n{H['sha256']}  ../dl/x.iso\n")
check(set(checked(elsewhere).values()) == {cs.OUTSIDE} and set(checked(elsewhere, outside=True).values()) == {cs.SAME}, "unless you say so")
stopped = CancelToken()
stopped.cancel()
try:
    cs.work_out(fs, cs.gather(fs, [ROOT], token).rows, "md5", stopped)
    check(False, "cancelled")
except Cancelled:
    check(True, "cancelling stops it")

# ======================================================================
print("the Checksums utility")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.context_menu import build_item_menu  # noqa: E402


def spin(cond=lambda: False, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    app.processEvents()
    return cond()


ctx = build_context(app)
ctx.main.restore(None)
ctx.dispatcher.start()
ctx.main.show()
spin(timeout=0.2)
c = ctx.commands
asked = []
dialogs.confirm = lambda *a, **k: (asked.append(a[2]), True)[1]
dialogs.show_errors = lambda parent, title, errors: asked.append(errors)
os.remove(target)
FRESH = os.path.join(BASE, "Music")
for name in ("1.mp3", "2.mp3", "live/3.mp3"):
    write(os.path.join(FRESH, name), os.urandom(5000))
c.open_checksums([FRESH])
check(spin(lambda: ctx.utilities.windows), "it opens in a window of its own")
t = ctx.utilities.windows[-1].tab
ready = lambda: t.files is not None and not t._scanning      # noqa: E731
check(spin(ready) and t.model.rowCount() == 3 and t.save_btn.isEnabled(), "a folder: every file in it is read at once")
row = [t.model.data(t.model.index(2, k)) for k in range(5)]
check(row[:3] == ["✓", "live/3.mp3", "4.9 KB"] and len(row[4]) == 64, f"file, size and checksum {row[:4]}")
t.save_btn.click()
saved = os.path.join(FRESH, "Music.sha256")
check(os.path.exists(saved) and subprocess.run(["sha256sum", "-c", saved], cwd=FRESH, capture_output=True).returncode == 0, "Save the list: in the folder, good for sha256sum")
check(spin(lambda: ctx.history.records() and ctx.history.records()[0].source == "Checksums"), "it is in the History (undo removes it)")
digest = hashlib.sha256(open(os.path.join(FRESH, "2.mp3"), "rb").read()).hexdigest()
t.compare.setText(f"SHA-256: {digest.upper()}")
check(t.verdict.text() == "✓ The same as 2.mp3", "a checksum from a web page: it says which file has it")
t.compare.setText("0" * 64)
check(t.verdict.text().startswith("✗ None"), "...or that none has")
t.compare.setText(hashlib.md5(open(os.path.join(FRESH, "1.mp3"), "rb").read()).hexdigest())
check(spin(lambda: ready() and t.verdict.text() == "✓ The same as 1.mp3") and t.algorithm == "md5", "one of another kind: worked out anew, the same way")
ctx.utilities.close_all()

tab = c.active_tab()
tab.navigate(FRESH)
spin(lambda: tab.path == FRESH and not tab._loading)
entry = next(e for e in tab.listing.visible if e.name == "Music.sha256")
check("Verify the checksums in it" in [a.text() for a in build_item_menu(ctx, tab, [entry]).actions()], "right-click a list: verify it")
write(os.path.join(FRESH, "1.mp3"), "broken")
write(os.path.join(FRESH, "4.mp3"), "added")
os.remove(os.path.join(FRESH, "live", "3.mp3"))
c.open_checksums([saved])
spin(lambda: ctx.utilities.windows)
t = ctx.utilities.windows[-1].tab
check(spin(ready) and t.verdict.text().startswith("✗ Not everything"), "a list: checked at once")
check("1 the same · 1 changed · 1 missing · 1 not in the list" in t.header.subtitle_label.text(), f"...and summed up: {t.header.subtitle_label.text()}")
t.filters.chosen.emit("problems")
check(t.model.rowCount() == 2, "Show: Problems")
t.filters.chosen.emit("extra")
check(t.model.rowCount() == 1 and t.model.data(t.model.index(0, 1)) == "4.mp3", "Show: Not in the list")
t.filters.chosen.emit("all")
check(not t.save_btn.isVisible() and t.new_btn.isVisible(), "a new list can be made from here")
t.new_btn.click()
check(spin(lambda: ready() and not t.list_path and t.model.rowCount() == 4), "...of all that is there now")
state = t.get_state()
t.mode_btn.click()
check(spin(lambda: getattr(c.active_tab(), "KIND", "") == "checksums"), "it can be a tab, too")
state = c.active_tab().get_state()
check(state["paths"] == [FRESH], "which comes back with the session")
c.active_tab().panel.close_tab(c.active_tab())
write(os.path.join(FRESH, "odd.sha256"), "no list at all")
c.open_checksums([os.path.join(FRESH, "odd.sha256")])
spin(lambda: ctx.utilities.windows)
t = ctx.utilities.windows[-1].tab
check(spin(lambda: "no checksums in it" in t.header.subtitle_label.text()), "a file that only looks like a list: said")
ctx.utilities.close_all()
c.open_checksums([os.path.join(FRESH, "1.mp3"), os.path.join(FRESH, "2.mp3")])
spin(lambda: ctx.utilities.windows)
t = ctx.utilities.windows[-1].tab
spin(ready)
other = os.path.join(BASE, "lists", "two.md5")
t.save(other)
check(open(other).read().count(FRESH) == 2, "kept somewhere else, it says where the files are")
check(isinstance(t.model.data(t.model.index(0, 4), Qt.ItemDataRole.ToolTipRole), str), "the whole checksum in the tooltip")
ctx.utilities.close_all()

print("\nCHECKSUM TESTS PASSED")
ctx.main.close()
sys.stdout.flush()
os._exit(0)
