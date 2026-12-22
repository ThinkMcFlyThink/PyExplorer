"""
Tests for archives (services/archives.py and vfs/archive.py).

    python tests/test_archives.py

1. Every format is made, listed and read back byte for byte: zip, tar, tar.gz,
   tar.xz, tar.bz2, single .gz, and with 7-Zip installed 7z (solid), RAR-free.
2. The extract plan previews exactly what happens: new items, folders merged,
   conflicts replaced / skipped / kept as "name (2)", and "ask" asks.
3. Names that point outside the destination ("../x", "/etc/x") are never written.
4. Creating archives: levels, exclusions, hidden files, 7z with a password
   (and the names hidden), split volumes; a cancelled archive leaves nothing.
5. An archive is a folder: archive:// paths list, stat, read, join, parent and
   breadcrumbs, and are read-only.
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from explorer.core.events import Topics  # noqa: E402
from explorer.core.tasks import Cancelled, CancelToken  # noqa: E402
from explorer.core.changes import DECIDE, NEW, OVERWRITE, SKIP  # noqa: E402
from explorer.services import archives as ar  # noqa: E402
from explorer.services import extracting as ex  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


work = tempfile.mkdtemp(prefix="pyx-arch-")
src = os.path.join(work, "project")
FILES = {
    "readme.txt": b"hello\n",
    "docs/guide.md": b"# Guide\n" * 50,
    "docs/img/logo.bin": os.urandom(300_000),
    "src/main.py": b"print('hi')\n",
    ".hidden": b"secret",
    "build/out.tmp": b"tmp",
}
for rel, data in FILES.items():
    path = os.path.join(src, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
os.makedirs(os.path.join(src, "empty"))

SEVEN = ar.seven_zip()
formats = ["zip", "tar", "tar.gz", "tar.xz", "tar.bz2"] + (["7z"] if SEVEN else [])

print("formats")
check(ar.kind_of("a.ZIP") == "zip" and ar.kind_of("a.tar.gz") == "tar" and ar.kind_of("a.tgz") == "tar"
      and ar.kind_of("a.gz") == "stream" and ar.kind_of("a.txt") == "", "file names map to the right reader")
check(ar.opens_as_folder("x.zip") and ar.opens_as_folder("x.tar.xz") and not ar.opens_as_folder("x.docx")
      and not ar.opens_as_folder("x.txt"), "zip/tar open like folders; docx keeps opening in its app")
check(ar.stem("photos.tar.gz") == "photos" and ar.stem("notes.zip") == "notes", "folder names for 'extract to'")
check(ar.clean_name("./a/../b") is None and ar.clean_name("/etc/passwd") == "etc/passwd"
      and ar.clean_name("C:/x") is None and ar.clean_name("a\\b") == "a/b", "unsafe names are cleaned or refused")

made = {}
for fmt in formats:
    target = os.path.join(work, "project" + ar.FORMATS[fmt][1])
    result = ar.create([src], target, ar.CreateOptions(fmt=fmt, level=5))
    made[fmt] = target
    check(os.path.isfile(target) and not result.errors and result.files == len(FILES),
          f"{fmt}: made with {result.files} files")
    index = ar.read_index(target)
    names = {m.name for m in index.members.values() if not m.is_dir}
    check(names == {"project/" + r for r in FILES}, f"{fmt}: lists every file")
    check(index.members["project/empty"].is_dir, f"{fmt}: keeps the empty folder")
    check([m.basename for m in index.list("project")] and index.members["project/docs/img"].is_dir,
          f"{fmt}: folders inside folders")
    for rel, data in FILES.items():
        with ar.open_member(target, "project/" + rel) as fh:
            got = fh.read()
        if got != data:
            raise AssertionError(f"{fmt}: {rel} read back wrong ({len(got)} bytes)")
    check(True, f"{fmt}: every file reads back byte for byte")

single = os.path.join(work, "notes.txt.gz")
import gzip  # noqa: E402
with gzip.open(single, "wb") as fh:
    fh.write(b"line\n" * 1000)
gz_index = ar.read_index(single)
check([m.name for m in gz_index.list("")] == ["notes.txt"] and gz_index.members["notes.txt"].size == 5000,
      "a single .gz is a folder with one file (its real size)")
with ar.open_member(single, "notes.txt") as fh:
    check(fh.read() == b"line\n" * 1000, "...which reads back")

print("extracting: plan = result")
zpath = made["zip"]
index = ar.read_index(zpath)
dest = os.path.join(work, "out")
plan = ex.plan_extract(index, dest)
check(all(i.status == NEW for i in plan.items) and plan.conflicts == 0, "into an empty folder: all new")
res = ex.extract(plan)
check(res.files == len(FILES) and not res.errors and res.created == [os.path.join(dest, "project")],
      "extracted, and the top-level folder is reported")
for rel, data in FILES.items():
    with open(os.path.join(dest, "project", *rel.split("/")), "rb") as fh:
        assert fh.read() == data, rel
check(os.path.isdir(os.path.join(dest, "project", "empty")), "every file and the empty folder are there")
with open(os.path.join(dest, "project", "readme.txt"), "wb") as fh:
    fh.write(b"changed")
for policy, expected, expect in ((ex.LEAVE, SKIP, b"changed"), (ex.REPLACE, OVERWRITE, b"hello\n")):
    plan = ex.plan_extract(index, dest, policy=policy)
    check(sum(1 for i in plan.items if i.member.is_dir and not i.status) >= 3 and plan.conflicts == len(FILES) and
          plan.counts() == {expected: len(FILES)}, f"{policy}: folders that exist stay, every file conflicts")
    ex.extract(plan)
    with open(os.path.join(dest, "project", "readme.txt"), "rb") as fh:
        check(fh.read() == expect, f"{policy}: the existing file is {'kept' if policy == ex.LEAVE else 'replaced'}")
plan = ex.plan_extract(index, dest, policy=ex.RENAME)
renamed = [i.rel for i in plan.items if i.renamed and i.status == NEW]
check("project/readme (2).txt" in renamed and "project/docs/img/logo (2).bin" in renamed,
      "keep both: each conflict gets a free name, shown in the plan")
ex.extract(plan)
check(os.path.isfile(os.path.join(dest, "project", "readme (2).txt")), "...and that is the name used")
asked = []
plan = ex.plan_extract(index, dest, policy=ex.ASK)
ex.extract(plan, ask=lambda item: (asked.append(item.rel), ("skip", True))[1])
check(len(asked) == 1, "ask: asked once, 'apply to all' answers the rest")
part = ex.plan_extract(index, os.path.join(work, "part"), roots=["project/docs"], base="project")
check(sorted(i.rel for i in part.items) == ["docs", "docs/guide.md", "docs/img", "docs/img/logo.bin"],
      "extracting a folder from inside the archive leaves its parents out")
ex.extract(part)
check(os.path.isfile(os.path.join(work, "part", "docs", "img", "logo.bin")), "...and extracts it")
if SEVEN:
    seven_out = os.path.join(work, "out7")
    plan = ex.plan_extract(ar.read_index(made["7z"]), seven_out)
    res = ex.extract(plan)
    check(res.files == len(FILES) and not res.errors and not any(n.startswith(".pyexplorer-extract")
                                                                   for n in os.listdir(seven_out)),
          "7z: extracted via 7-Zip, its working folder removed")
    with open(os.path.join(seven_out, "project", "docs", "img", "logo.bin"), "rb") as fh:
        check(fh.read() == FILES["docs/img/logo.bin"], "7z: contents are right")
    plan = ex.plan_extract(ar.read_index(made["7z"]), seven_out, roots=["project/src"], base="project",
                           policy=ex.RENAME)
    ex.extract(plan)
    check(os.path.isfile(os.path.join(seven_out, "src", "main.py")), "7z: a folder from inside, on its own")
tgz_out = os.path.join(work, "outtgz")
ex.extract(ex.plan_extract(ar.read_index(made["tar.gz"]), tgz_out))
check(len([f for _r, _d, fs in os.walk(tgz_out) for f in fs]) == len(FILES), "tar.gz: extracted in one pass")

print("unsafe archives")
evil = os.path.join(work, "evil.zip")
with zipfile.ZipFile(evil, "w") as zf:
    zf.writestr("../escaped.txt", b"x")
    zf.writestr("/abs.txt", b"y")
    zf.writestr("ok.txt", b"z")
evil_index = ar.read_index(evil)
check(sorted(evil_index.members) == ["abs.txt", "ok.txt"], "'../' names are dropped, '/x' becomes 'x'")
ex.extract(ex.plan_extract(evil_index, os.path.join(work, "evil")))
check(not os.path.exists(os.path.join(work, "escaped.txt")), "nothing is written outside the destination")
evil_tar = os.path.join(work, "evil.tar")
with tarfile.open(evil_tar, "w") as tf:
    info = tarfile.TarInfo("../../escaped2.txt")
    info.size = 1
    tf.addfile(info, io.BytesIO(b"x"))
    link = tarfile.TarInfo("link")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    tf.addfile(link)
check(not ar.read_index(evil_tar).members, "tar: '../' names and links are not offered")

print("creating")
opts = ar.CreateOptions(fmt="zip", level=9, exclude=["*.tmp", "build"], include_hidden=False)
small = os.path.join(work, "small.zip")
res = ar.create([src], small, opts)
names = set(zipfile.ZipFile(small).namelist())
check("project/build/out.tmp" not in names and "project/.hidden" not in names and "project/readme.txt" in names,
      "exclusions and hidden files are left out")
stored = os.path.join(work, "stored.zip")
ar.create([src], stored, ar.CreateOptions(fmt="zip", level=0))
check(all(i.compress_type == zipfile.ZIP_STORED for i in zipfile.ZipFile(stored).infolist()), "level 0 stores")
check(os.path.getsize(small) < os.path.getsize(stored), "level 9 compresses")
seen = []
token = CancelToken()


def stop_half_way(done, total, name):
    seen.append(done)
    if done > total / 3:
        token.cancel()


try:
    ar.create([src], os.path.join(work, "cancelled.tar.gz"), ar.CreateOptions(fmt="tar.gz"), token, stop_half_way)
    check(False, "cancelling stops")
except Cancelled:
    pass
check(not [n for n in os.listdir(work) if n.startswith("cancelled")], "a cancelled archive leaves nothing behind")
check(seen and seen == sorted(seen), "progress only goes forward")
if SEVEN:
    locked = os.path.join(work, "locked.7z")
    ar.create([src], locked, ar.CreateOptions(fmt="7z", password="pw", encrypt_names=True))
    try:
        ar.read_index(locked)
        check(False, "names are hidden")
    except OSError as exc:
        check("password" in str(exc), "7z with hidden names: listing says it needs the password")
    locked_zip = os.path.join(work, "locked.zip")
    ar.create([src], locked_zip, ar.CreateOptions(fmt="zip", password="pw"))
    li = ar.read_index(locked_zip)
    check(li.encrypted, "zip with a password: its files are marked encrypted")
    out = os.path.join(work, "unlocked")
    res = ex.extract(ex.plan_extract(li, out), password="pw")
    with open(os.path.join(out, "project", "readme.txt"), "rb") as fh:
        check(fh.read() == b"hello\n" and not res.errors, "...and extract with it (AES, through 7-Zip)")
    vol = os.path.join(work, "split.7z")
    res = ar.create([src], vol, ar.CreateOptions(fmt="7z", level=0, split_mb=1))
    check(len(res.created) >= 1 and res.created[0].endswith(".7z.001"), f"split into {len(res.created)} volume(s)")
    check(not [n for n in os.listdir(work) if n.startswith(".pyexplorer-pack")], "7-Zip's working folder is removed")

print("an archive is a folder (archive://)")
from explorer.vfs.archive import ArchiveFileSystem, archive_uri, split_uri  # noqa: E402

fs = ArchiveFileSystem()
root = archive_uri(zpath)
check(split_uri(root) == (zpath, "") and split_uri(root + "project/docs") == (zpath, "project/docs"),
      "archive:// paths split into the file and the path inside")
check([e.name for e in fs.list_dir(root)] == ["project"], "the root lists the top level")
docs = fs.join(fs.join(root, "project"), "docs")
listing = {e.name: e for e in fs.list_dir(docs)}
check(set(listing) == {"guide.md", "img"} and listing["img"].is_dir and listing["guide.md"].size == 400,
      "a folder inside lists its files and folders with sizes")
check(fs.parent(docs) == fs.join(root, "project") and fs.parent(root) == os.path.dirname(zpath),
      "Up from the archive's top goes to the folder holding it")
check(fs.basename(root) == "project.zip" and fs.basename(docs) == "docs", "names")
crumbs = fs.breadcrumbs(docs)
check([c[0] for c in crumbs[-3:]] == ["project.zip", "project", "docs"] and crumbs[-4][1] == work,
      "breadcrumbs: the folders on disk, then the archive, then inside it")
with fs.open_read(fs.join(docs, "guide.md")) as fh:
    check(fh.read() == FILES["docs/guide.md"], "files read through the file system")
check(fs.stat(docs).is_dir and fs.exists(docs) and not fs.exists(fs.join(docs, "nope")), "stat and exists")
for name, call in (("mkdir", lambda: fs.mkdir(fs.join(docs, "x"))), ("write", lambda: fs.open_write(docs + "/y")),
                   ("delete", lambda: fs.remove_file(fs.join(docs, "guide.md")))):
    try:
        call()
        check(False, f"{name} refused")
    except OSError as exc:
        check("extract it first" in str(exc), f"{name}, file by file: refused (changes are made all at once: test_archive_edit.py)")
weird = os.path.join(work, "odd!folder")
os.makedirs(weird)
shutil.copy(zpath, os.path.join(weird, "x.zip"))
odd = archive_uri(os.path.join(weird, "x.zip"))
check(split_uri(odd + "project")[0] == os.path.join(weird, "x.zip"), "a '!' in a folder name doesn't confuse it")

# ---------------------------------------------------------------------------
print("in the interface")
import time  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-arch-cfg-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-arch-share-")      # (what is undone goes to this trash, not to yours)
from PySide6.QtCore import QModelIndex, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.ui import dialogs  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1100, 700)
main.show()


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app.processEvents()
    return cond()


here = tempfile.mkdtemp(prefix="pyx-arch-ui-")
zip_here = os.path.join(here, "project.zip")
shutil.copy(zpath, zip_here)
tab = ctx.commands.active_tab()
tab.navigate(here)
spin(lambda: tab.path == here and not tab._loading)
entry = next(e for e in tab.listing.visible if e.name == "project.zip")
tab.on_view_activate([entry], False)
root_uri = archive_uri(zip_here)
check(spin(lambda: tab.path == root_uri and not tab._loading and tab.listing.total == 1),
      "double-click on a zip opens it like a folder")
check([c for c, _p in tab.breadcrumb.crumbs][-1] == "project.zip", "the address bar shows the archive as a step")
check(tab.title == "project.zip" and not tab.icon.isNull(), "the tab is named after the archive")
tab.navigate(fs.join(fs.join(root_uri, "project"), "docs"))
spin(lambda: not tab._loading and tab.listing.total == 2)
check(sorted(e.name for e in tab.listing.visible) == ["guide.md", "img"], "folders inside open too")
tab.go_up()
tab.go_up()
check(spin(lambda: tab.path == root_uri and not tab._loading), "Up goes back to the archive's top")
tab.go_up()
check(spin(lambda: tab.path == here and not tab._loading), "...and Up again leaves it")
check(spin(lambda: [e.path for e in tab.selected_entries()] == [zip_here]), "...selecting the archive file")
tab.navigate(os.path.join(zip_here, "project", "src"))
check(spin(lambda: tab.path == fs.join(fs.join(root_uri, "project"), "src") and not tab._loading
           and tab.listing.total == 1), "typing /…/project.zip/project/src in the address bar goes inside")
check(ctx.remote_opener.resolve(fs.join(tab.path, "main.py"), True).kind == "download",
      "a file inside opens from a temporary copy")
messages = []
unsub = ctx.bus.subscribe(Topics.STATUS_MESSAGE, lambda text, **_: messages.append(text))
real_ask = dialogs.ask_string
dialogs.ask_string = lambda *a, **k: "x"
ctx.commands.new_folder(tab)
dialogs.ask_string = real_ask
check(spin(lambda: fs.exists(fs.join(tab.path, "x")) and not tab._loading and tab.listing.total == 2),
      "a new folder inside an archive (more in tests/test_archive_edit.py)")
ctx.commands.open_rename([fs.join(tab.path, "x"), fs.join(tab.path, "main.py")])
check(any("extract it first" in m for m in messages), "what can't be done in one is refused, with a reason")
from explorer.ui.context_menu import build_background_menu, build_item_menu  # noqa: E402
inside = [e for e in tab.listing.visible]
labels = [a.text() for a in build_item_menu(ctx, tab, inside).actions()]
check({"Extract…", "Cut", "Delete from the archive"} <= set(labels) and "Move to trash" not in labels,
      f"right-click inside an archive: Extract…, Cut, Delete from the archive {labels}")
labels = [a.text() for a in build_background_menu(ctx, tab).actions()]
check({"Extract everything…", "Paste", "Add files…"} <= set(labels), "...and on the background")
mime = tab.qmodel.mimeData([tab.qmodel.index(0, 0)])
check("text/plain" not in mime.formats() and mime.hasUrls(),
      "dragged files carry links, not their paths as text (mail apps attach)")

from explorer.ui import system_clipboard  # noqa: E402
inside_file = fs.join(tab.path, "main.py")
ctx.commands.copy([inside_file])
check(system_clipboard.get_files() == ([inside_file], False), "Copy inside an archive: PyExplorer pastes from it")
clip = QApplication.clipboard().mimeData()
check(clip._local is None if hasattr(clip, "_local") else True, "...without extracting anything for itself")
urls = clip.urls()
check(len(urls) == 1 and urls[0].isLocalFile() and open(urls[0].toLocalFile(), "rb").read() == FILES["src/main.py"],
      "another app asking for the files gets a real, extracted file")
drag = tab.qmodel.mimeData([tab.qmodel.index(0, 0)])
check(drag.hasUrls() and "text/plain" not in drag.formats(), "dragging out of an archive offers files (made on drop)")

print("copying out of an archive")
out_dir = tempfile.mkdtemp(prefix="pyx-arch-copy-")
ctx.commands.start_transfer([fs.join(fs.join(root_uri, "project"), "docs")], out_dir, move=False)
check(spin(lambda: ctx.transfer_log.transfers and not ctx.transfer_log.transfers[-1].active, 20),
      "a folder copied out with the transfer window")
t = ctx.transfer_log.transfers[-1]
with open(os.path.join(out_dir, "docs", "img", "logo.bin"), "rb") as fh:
    check(fh.read() == FILES["docs/img/logo.bin"] and t.ok, "...verified, byte for byte")
if ctx.transfer_ui.window is not None:
    ctx.transfer_ui.window.hide()

print("the Extract dialog")
from explorer.ui.extract_dialog import ExtractDialog  # noqa: E402
os.makedirs(os.path.join(here, "keep"))
dlg = ExtractDialog(ctx, zip_here, None, "", here)
dlg.show()
check(spin(lambda: dlg.what is not None and dlg.bar.button.isEnabled()), "the plan is ready")
check(not dlg.into_check.isChecked(), "one folder at the top: no extra folder proposed")
view, model = dlg.view, dlg.view.model
check(view.list.header().sectionsMovable() and view.list.header().contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu,
      "its columns can be moved and chosen, as in every list (ui/columns.py)")


def rows(parent=QModelIndex()):
    """{name: what happens} of the rows in ``parent``."""
    return {model.index(r, 0, parent).data(): model.index(r, 2, parent).data() for r in range(model.rowCount(parent))}


def row(*way):
    at = QModelIndex()
    for name in way:
        at = next(model.index(r, 0, at) for r in range(model.rowCount(at)) if model.index(r, 0, at).data() == name)
    return at


top = rows()
ALL_NEW = len(FILES) + 2                                       # (and two empty folders: "empty", and "src/x" from before)
check(list(top) == ["keep", "project", "project.zip"], f"it shows the folder as it will be, folders first {top}")
check(top["project"].startswith("+ New · ") and f"{ALL_NEW} new" in top["project"] and rows(row("project"))["readme.txt"] == "+ New",
      f"new items are marked, with what is inside {top['project']}")
check(top["keep"] == top["project.zip"] == "Already here", "existing items too")
check(view.counts == {NEW: ALL_NEW} and dlg.bar.button.text() == f"Run {ALL_NEW} changes" and "free" in
      dlg.bar.summary.text(), f"what it comes to: {dlg.bar.summary.text()!r}")
os.makedirs(os.path.join(here, "project", "docs"))
for name in ("readme.txt", os.path.join("docs", "guide.md")):
    with open(os.path.join(here, "project", name), "w") as fh:
        fh.write("mine")
dlg.policy.setCurrentIndex(dlg.policy.findData(ex.RENAME))
check(spin(lambda: dlg.what is not None and dlg.what.policy == ex.RENAME), "another choice for files that exist...")
readme = row("project", "readme.txt")
check(readme.siblingAtColumn(1).data() == "readme (2).txt" and "is there already" in readme.siblingAtColumn(2).data(),
      f"...keep both: the new one's name is shown {readme.siblingAtColumn(1).data()}")
dlg.policy.setCurrentIndex(dlg.policy.findData(ex.ASK))
check(spin(lambda: dlg.what is not None and dlg.what.policy == ex.ASK) and view.counts[DECIDE] == 2 and
      "2 to decide" in rows()["project"], f"...ask: they are still to be decided {rows()['project']}")
check(view.filter.buttons[DECIDE].isEnabled() and not view.filter.buttons[OVERWRITE].isEnabled(), "...counted on the buttons")
view.filter.buttons[DECIDE].click()
check(set(rows()) == {"project"} and set(rows(row("project"))) == {"docs", "readme.txt"} and view.list.isExpanded(row("project", "docs")),
      "a click on one shows only those, in their folders")
view.filter.buttons["all"].click()
dlg.policy.setCurrentIndex(dlg.policy.findData(ex.REPLACE))
check(spin(lambda: dlg.what is not None and dlg.what.policy == ex.REPLACE) and view.counts[OVERWRITE] == 2 and
      row("project", "readme.txt").siblingAtColumn(2).data() == "↻ Overwrite", "...overwrite them")
dlg.into_check.setChecked(True)
dlg.into_name.setText("unpacked")
check(spin(lambda: dlg.what is not None and dlg.what.dest.endswith("unpacked") and dlg.bar.button.isEnabled()) and
      rows()["unpacked"].startswith("+ New") and set(rows(row("unpacked"))) == {"project"}, "into a new folder: shown in it")
got = []
dlg.chosen.connect(lambda what, pw: got.append(what))
dlg.bar.button.click()
check(got and got[0].dest == os.path.join(here, "unpacked"), "Run hands over what it showed")
t = ctx.archive_ops.run_extract(got[0])
check(t in ctx.transfer_log.transfers and spin(lambda: not t.active, 10) and t.ok and t.kind == "extract",
      f"it is a transfer like any other {t.message} {[f.error for f in t.files if f.error]}")
with open(os.path.join(here, "unpacked", "project", "readme.txt"), "rb") as fh:
    check(fh.read() == FILES["readme.txt"] and t.progress == 1.0 and t.done_bytes == sum(map(len, FILES.values())), "...all of it is there")
check(spin(lambda: ctx.history.records() and ctx.history.records()[0].kind == "extract"), "...and the History tab has it")
record = ctx.history.records()[0]
done = []
ctx.commands.undo_history([record.id], on_done=lambda: done.append(1))
check(spin(lambda: bool(done), 10) and not os.path.exists(os.path.join(here, "unpacked")) and record.undone,
      f"...and undoes it: the new folder is gone, in one piece {[it for it in record.items if not it.get('undone')]}")
check(open(os.path.join(here, "project", "readme.txt")).read() == "mine", "...nothing else was touched")
shutil.rmtree(os.path.join(here, "project"))

print("extract here / compress")
ctx.archive_ops.extract_here([zip_here])
check(spin(lambda: os.path.isfile(os.path.join(here, "project", "readme.txt")), 10),
      "Extract here: an archive with one folder goes right next to it")
asked = []
real_conflict = dialogs.ask_conflict
dialogs.ask_conflict = lambda parent, src, dst: (asked.append(dst.name), ("skip", True))[1]
ctx.archive_ops.extract_here([zip_here])
check(spin(lambda: bool(asked), 10) and len(asked) == 1, "again: asks about the first file that exists (for all)")
dialogs.ask_conflict = real_conflict
rec = ctx.compress_ui.start([os.path.join(here, "project")], os.path.join(here, "again.zip"),
                            ar.CreateOptions(fmt="zip"), show=False)
check(spin(lambda: rec.state == "done", 15) and os.path.isfile(os.path.join(here, "again.zip")),
      "Compress makes the archive in the background")
check({m.name for m in ar.read_index(os.path.join(here, "again.zip")).members.values() if not m.is_dir}
      == {"project/" + r for r in FILES}, "...with everything in it")
ctx.compress_ui.show([os.path.join(here, "project")])
panel = ctx.compress_ui.panel
check(panel.sources == [os.path.join(here, "project")] and panel.name_edit.text() == "project"
      and panel.folder_edit.text() == here, "the Compress panel opens with the items, a name and a folder")
check(spin(lambda: "files" in panel.estimate.text()), "...and counts them")
panel.mode_btn.click()
spin(timeout=0.3)
check(ctx.compress_ui.tab is not None and getattr(ctx.compress_ui.tab, "KIND", "") == "compress",
      "'Open as tab' moves it into a Compress tab")
panel.mode_btn.click()
spin(timeout=0.3)
check(ctx.compress_ui.tab is None, "...and back into its window")
ctx.compress_ui.window.hide()
unsub()

shutil.rmtree(work, ignore_errors=True)
shutil.rmtree(here, ignore_errors=True)
shutil.rmtree(out_dir, ignore_errors=True)
print("\nARCHIVE TESTS PASSED")
