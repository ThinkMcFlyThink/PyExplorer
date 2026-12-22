"""
Tests for Sync (services/sync/, ui/sync/).

    python tests/test_sync.py

1. Two-way: the first time nothing is deleted and differing files are asked about; after that what
   was changed, deleted, renamed or moved in one folder happens in the other; a file changed in both
   is asked about (or the newest is used).
2. What must never happen: deletions because another stick is plugged in, a folder isn't there, can't be
   read or was put back from a backup; overwriting or deleting what changed since it was compared;
   a copy that failed in one of three folders looking deleted in the others.
3. Mirror and update, content instead of dates, capitals, links, names left out, choices.
4. Where replaced and deleted files go: the trash, a hidden folder, a folder of your choice, nowhere.
5. In the interface.
"""
from __future__ import annotations

import os
import random
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-sync-")

from explorer.core import transfer_model as tm  # noqa: E402
from explorer.core.connections import Connections  # noqa: E402
from explorer.core.events import EventBus  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402
from explorer.core.tasks import Cancelled, CancelToken, JobManager, UIDispatcher  # noqa: E402
from explorer.services import hashing, old_versions  # noqa: E402
from explorer.services.lineup import Side  # noqa: E402
from explorer.services.old_versions import OldVersions  # noqa: E402
from explorer.services.sync import compare, memory  # noqa: E402
from explorer.services.sync.compare import LEAVE, read  # noqa: E402
from explorer.services.sync.memory import MARKER, Memories  # noqa: E402
from explorer.services.sync.model import SavedSyncs, SyncSetup, problem_with, short_names  # noqa: E402
from explorer.services.sync.work import STALE, Work  # noqa: E402
from explorer.services.transfer_engine import TransferEngine  # noqa: E402
from explorer.vfs.registry import VfsRegistry  # noqa: E402
from explorer.vfs.sftp import CredentialsProvider  # noqa: E402

cfg = os.environ["PYEXPLORER_CONFIG_DIR"]


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


class Now:
    """A task runner that does the work at once."""
    @staticmethod
    def submit(fn, *args, pool="", on_error=None, **kwargs):
        fn(*args, **kwargs)


bus = EventBus()
vfs = VfsRegistry(Connections(JsonStore(os.path.join(cfg, "c.json"))), CredentialsProvider())
options = {"verify": True, "algorithm": "blake2b"}
engine = TransferEngine(vfs, Now, JobManager(UIDispatcher(lambda ms, fn: None), bus), tm.TransferLog(None),
                        lambda: dict(options), None, lambda folders: None, lambda kind, items, *more: None, lambda event, t: None)
memories = Memories(os.path.join(cfg, "sync"))
bin_dir = tempfile.mkdtemp(prefix="pyx-sync-bin-")
trashed = []


def to_bin(path):
    trashed.append(path)
    shutil.move(path, os.path.join(bin_dir, f"{len(trashed)}-{os.path.basename(path)}"))


old_versions.trash = SimpleNamespace(put=to_bin, has_trash=lambda path: True)
T0 = 1_750_000_000                                           # (a date for the files: long before now)
rng = random.Random(5)


class Pair:
    """Folders of its own to synchronise: A, B (and C)."""

    def __init__(self, n=2, **setup):
        self.top = tempfile.mkdtemp(prefix="pyx-sync-")
        self.roots = [os.path.join(self.top, letter, "Work") for letter in "ABC"[:n]]
        for root in self.roots:
            os.makedirs(root)
        self.setup = SyncSetup(list(self.roots), **setup)
        self.t = None

    def path(self, where):                                   # "A/docs/x.txt"
        return os.path.join(self.roots["ABC".index(where[0])], *where.split("/")[1:])

    def put(self, where, data, when=T0):
        path = self.path(where)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data.encode() if isinstance(data, str) else data)
        os.utime(path, (when, when))
        return path

    def get(self, where):
        with open(self.path(where), "rb") as fh:
            return fh.read().decode("latin-1")

    def has(self, where):
        return os.path.lexists(self.path(where))

    def remove(self, where):
        path = self.path(where)
        shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)

    def rename(self, where, to):
        os.makedirs(os.path.dirname(self.path(to)), exist_ok=True)
        os.rename(self.path(where), self.path(to))

    def compare(self, token=None):
        self.found = read(self.setup, [Side(vfs.resolve(r), r) for r in self.roots], memories, token)
        return self.found

    def kinds(self):
        """{what: kind} of everything that isn't the same."""
        return {i.rel: i.kind for i in self.found.top.walk() if i.kind != "same" and i.rel}

    def item(self, rel):
        return next(i for i in self.found.top.walk() if i.rel == rel)

    def sync(self, compare_first=True):
        if compare_first:
            self.compare()
        trashed.clear()
        work = Work(self.found, OldVersions(vfs, self.setup.old, self.setup.old_folder, engine.copy_to), memories)
        self.t = engine.start_plan("sync", self.setup.title, self.roots, work.plan)
        return self.t

    def files(self, letter):
        root = self.roots["ABC".index(letter)]
        return sorted(os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/")
                      for d, _s, fs in os.walk(root) for f in fs if f != MARKER)

    def alike(self):
        """Do all of them hold the same files, with the same contents?"""
        first = self.files("A")
        return all(self.files(letter) == first and all(self.get(f"{letter}/{f}") == self.get(f"A/{f}") for f in first)
                   for letter in "ABC"[1:len(self.roots)])


def big(n=200_000):
    return rng.randbytes(n)


print("the first time")
p = Pair()
p.put("A/both.txt", "the same")
p.put("B/both.txt", "the same")
p.put("A/docs/plan.txt", "in A")
p.put("B/notes/idea.txt", "in B")
p.put("A/differs.txt", "A's", T0 + 100)
p.put("B/differs.txt", "B's version")
os.makedirs(p.path("A/empty"))
p.compare()
check(p.kinds() == {"docs": "new", "docs/plan.txt": "new", "notes": "new", "notes/idea.txt": "new", "differs.txt": "decide",
                    "empty": "new"}, f"what is in one folder only is new; what differs is asked about {p.kinds()}")
check(p.found.counts["new"] == 3 and p.found.counts["decide"] == 1 and p.found.counts["same"] == 1 and
      p.found.counts["delete"] == 0, f"...and counted: files, and folders with nothing in them {p.found.counts}")
check("haven't been synchronised yet" in p.item("differs.txt").why, "...and it says why it asks")
check(not os.path.exists(p.path("A/" + MARKER)), "comparing leaves nothing in the folders")
t = p.sync()
check(t.ok and t.kind == "sync" and {f.state for f in t.files} == {tm.VERIFIED}, f"carried out, every copy verified {t.message}")
check(p.has("B/docs/plan.txt") and p.has("A/notes/idea.txt") and os.path.isdir(p.path("B/empty")), "each has what the other had")
check(os.path.getmtime(p.path("B/docs/plan.txt")) == T0, "...with its date")
check(p.get("A/differs.txt") == "A's" and p.get("B/differs.txt") == "B's version", "what wasn't decided is left as it is")
check(not trashed, "the first sync deletes nothing")
check(p.kinds() == {"differs.txt": "decide"}, f"what is shown is brought up to date without reading again {p.kinds()}")
p.compare()
check(p.found.memory.sure and p.kinds() == {"differs.txt": "decide"}, "compared again: nothing else is left to do")
p.found.choose([p.item("differs.txt")], 0)
check(p.item("differs.txt").kind == "overwrite" and p.found.totals[1].overwrite == 1 and p.found.counts["decide"] == 0,
      "a version chosen: it replaces the other")
t = p.sync(compare_first=False)
check(t.ok and p.get("B/differs.txt") == "A's" and trashed == [p.path("B/differs.txt")] and p.alike(),
      "...whose old version goes to the trash")

print("after that: what was done in one folder is done in the other")
p = Pair()
photo, film, song = big(), big(300_001), big(150_003)
for side in "AB":
    for name, data in (("keep.txt", "keep"), ("edit.txt", "old text"), ("gone.txt", "bye"), ("photos/a.jpg", photo),
                       ("film.mkv", film), ("music/song.mp3", song), ("old/one.txt", "1"), ("old/sub/two.txt", "2")):
        p.put(f"{side}/{name}", data)
p.sync()
check(p.t.ok and not p.t.files and p.found.memory.sure, "folders that are the same already: only their state is noted")
now = time.time()
p.put("A/edit.txt", "new text from A", now)
p.put("B/new.txt", "new in B", now)
p.remove("B/gone.txt")
p.rename("A/photos/a.jpg", "A/photos/beach.jpg")
p.rename("A/film.mkv", "A/films/film.mkv")
p.remove("A/old")
p.compare()
kinds = p.kinds()
check(kinds["edit.txt"] == "overwrite" and p.item("edit.txt").acts == ["", "overwrite"], "changed in A: replaced in B")
check(kinds["new.txt"] == "new" and p.item("new.txt").acts == ["new", ""], "new in B: copied to A")
check(kinds["gone.txt"] == "delete" and p.item("gone.txt").acts == ["delete", ""], "deleted in B: deleted in A")
check(kinds["photos/beach.jpg"] == "rename" and p.item("photos/beach.jpg").was is p.item("photos/a.jpg") and
      "photos/a.jpg" not in kinds, "renamed in A: renamed in B, not copied")
check(kinds["films/film.mkv"] == "rename" and p.item("films/film.mkv").acts == ["", "rename"], "moved to another folder: too")
check(kinds["old"] == "delete" and kinds["old/sub/two.txt"] == "delete", "a folder deleted in A goes from B, with what is in it")
c, totals = p.found.counts, p.found.totals
check((c["new"], c["overwrite"], c["rename"], c["delete"]) == (1, 1, 2, 3) and totals[1].delete == 2 and totals[0].delete == 1
      and totals[1].copy == len("new text from A"), f"the figures {c}")
check(p.item("photos").sums == [[0, 0], [1, 0], [0]] and p.found.top.sums == [[1, 1], [3, 2], [0]],
      f"...and those of each folder {p.item('photos').sums} {p.found.top.sums}")
t = p.sync(compare_first=False)
check(t.ok and p.alike() and not p.has("B/old") and p.has("B/photos/beach.jpg"), f"carried out {[f.error for f in t.files if f.error]}")
check(sorted(trashed) == sorted([p.path("B/edit.txt"), p.path("A/gone.txt"), p.path("B/old")]),
      f"the old version and what was deleted are in the trash, a folder in one piece {trashed}")
check(t.done_bytes == len("new text from A") + len("new in B"), "renamed files weren't copied")
last = [f.action for f in t.files]
check(last.index("remove") > max(n for n, a in enumerate(last) if a in ("file", "rename")), "deletions come last")
p.compare()
check(not p.kinds(), "compared again: all the same")

print("changed in both")
p = Pair()
for name in ("x.txt", "y.txt", "z.txt", "same.txt"):
    p.put(f"A/{name}", "before")
    p.put(f"B/{name}", "before")
p.sync()
p.put("A/x.txt", "A's change", T0 + 5000)
p.put("B/x.txt", "B's other change", T0 + 9000)
p.put("A/y.txt", "changed in A", T0 + 5000)
p.remove("B/y.txt")
p.put("A/same.txt", "the same edit", T0 + 5000)
p.put("B/same.txt", "the same edit", T0 + 5000)
p.compare()
check(p.kinds() == {"x.txt": "decide", "y.txt": "decide"}, f"asked about, if not the same change {p.kinds()}")
check(p.item("x.txt").why == "Changed in A and B" and p.item("y.txt").why == "Changed in A, deleted in B", "...saying what happened")
p.setup.rule = "newest"
p.found.decide_again()
check(p.item("x.txt").acts == ["overwrite", ""] and p.item("y.txt").acts == ["", "new"], "...or the newest version is used")
p.setup.rule = "ask"
p.found.decide_again()
p.found.choose([p.item("y.txt")], 1)
check(p.item("y.txt").acts == ["delete", ""], "B's version of a file it doesn't have: deleted in the others")
p.found.choose([p.item("y.txt")], None)
check(p.item("y.txt").kind == "decide", "a choice can be taken back")
p.found.choose([p.item("x.txt"), p.item("y.txt")], LEAVE)
t = p.sync(compare_first=False)
check(not t.files and p.get("A/x.txt") == "A's change", "left alone: nothing is done")
p.compare()
check(p.kinds() == {"x.txt": "decide", "y.txt": "decide"}, "...and it is asked about again the next time")
p.put("A/z.txt", "B'fore", T0 + 1)
p.compare()
check("z.txt" not in p.kinds(), "a date that differs by a second or two is the same date (FAT drives keep no better)")

print("what must never happen")
LocalFS = type(vfs.local)


def filled(n=2, **setup):
    """A pair that was synchronised once."""
    p = Pair(n, **setup)
    for side in "ABC"[:n]:
        for name in ("one.txt", "two.txt", "docs/three.txt", "docs/four.txt"):
            p.put(f"{side}/{name}", f"text of {name}")
    p.sync()
    return p


p = filled()
shutil.move(p.roots[1], p.roots[1] + " (the stick)")
os.makedirs(p.roots[1])                                      # another, empty stick at the same place
p.compare()
check(not p.found.memory.sure and p.found.totals[0].delete == 0 and p.found.counts["new"] == 4,
      "another stick at the same place: its files weren't deleted, they were never there")
shutil.rmtree(p.roots[1])
shutil.move(p.roots[1] + " (the stick)", p.roots[1])
p.remove("B/one.txt")
p.compare()
check(p.found.memory.sure and p.item("one.txt").acts == ["delete", ""], "...and the right one is still known when it is back")
backup = p.roots[1] + " (backup)"
shutil.copytree(p.roots[1], backup)
p.sync()
p.put("A/later.txt", "made after the backup")
p.sync()
shutil.rmtree(p.roots[1])
shutil.move(backup, p.roots[1])
p.compare()
check(not p.found.memory.sure and p.kinds() == {"later.txt": "new"},
      f"a folder put back from a backup: what came after it isn't taken for deleted {p.kinds()}")
p = filled()
half = p.roots[1] + " (half of it)"
shutil.copytree(p.roots[1], half)
os.remove(os.path.join(half, "one.txt"))
shutil.rmtree(os.path.join(half, "docs"))
shutil.rmtree(p.roots[1])
shutil.move(half, p.roots[1])                                # (a copy of the folder, broken off: the note came along)
p.compare()
real_number = memory._number
if real_number(Side(vfs.local, p.roots[1])) is not None:
    check(not p.found.memory.sure and p.found.counts["delete"] == 0 and p.found.counts["new"] == 3,
          f"a copy of a synchronised folder isn't that folder: what it lacks wasn't deleted {p.kinds()}")
else:
    print("  (skipped: the disk of the temporary folder gives folders no lasting number)")
shutil.rmtree(p.roots[1])
try:
    p.compare()
    check(False, "a folder that isn't there")
except OSError:
    check(True, "a folder that isn't there at all: nothing is compared")

p = filled()
p.remove("A/one.txt")
real_list = os.scandir


def no_docs(path="."):
    if str(path) == p.path("B/docs"):
        raise PermissionError(13, "Permission denied")
    return real_list(path)


os.scandir = no_docs
p.compare()
os.scandir = real_list
check(p.kinds() == {"one.txt": "delete", "docs": "skip", "docs/three.txt": "skip", "docs/four.txt": "skip"} and
      "Permission denied" in p.item("docs/four.txt").why and len(p.found.unread) == 1,
      f"a folder that can't be read: what is in it is left alone, and it says why {p.kinds()}")
p.sync(compare_first=False)
p.compare()
check(p.found.memory.sure and not p.kinds() and p.alike(), "...and nothing about it is forgotten")
p.remove("A/docs/three.txt")                                 # (deleted while B's folder can't be read)
os.scandir = no_docs
p.put("A/one more.txt", "x")
p.sync()
os.scandir = real_list
p.compare()
check(p.kinds() == {"docs/three.txt": "delete"}, f"...also what was deleted in it meanwhile {p.kinds()}")

from explorer.services import lineup  # noqa: E402
real_device = lineup._device
lineup._device = lambda path: -5                             # (every folder inside looks like another drive)
p = filled()
check(p.item("docs").kind == "skip" and "Another drive is mounted" in p.item("docs").why and p.found.files == 2,
      "another drive mounted inside isn't entered: unplugged, its files would look deleted")
lineup._device = real_device

p = filled()
p.put("A/one.txt", "new in A", T0 + 500)
p.remove("A/two.txt")
p.remove("A/docs")
p.compare()
p.put("B/one.txt", "just changed in B", T0 + 900)
p.sync(compare_first=False)
bad = [f for f in p.t.files if f.error]
check(p.get("B/one.txt") == "just changed in B" and "changed in the meantime" in bad[0].error,
      "a file that changed after it was compared isn't replaced")
check(p.has("B/two.txt") and p.has("B/docs/four.txt") and not trashed and all(f.state == tm.SKIPPED for f in bad[1:]),
      "...and when something went wrong, nothing is deleted")
p.compare()
check(p.kinds()["one.txt"] == "decide" and p.kinds()["two.txt"] == "delete", "...it all comes up again")
p.found.choose([p.item("one.txt")], 1)
p.put("B/docs/brand new.txt", "made while you were looking")
p.put("B/two.txt", "touched", T0 + 900)
p.sync(compare_first=False)
check(p.has("B/docs/brand new.txt") and p.has("B/docs/four.txt") and p.get("B/two.txt") == "touched" and p.t.failed == 2,
      f"a file, or anything in a folder, that changed before it is deleted: it stays {[f.error for f in p.t.files if f.error]}")
p.sync()
check(p.get("A/docs/brand new.txt") == "made while you were looking" and not p.has("A/docs/four.txt") and
      not p.has("B/docs/four.txt"), "...and the next time what was deleted goes, and the new file is copied")

p = filled(3)
p.put("A/new.txt", "for B and C")
real_new = LocalFS.open_new


def not_in_c(self, path, private=False):
    if "/C/" in path and "new.txt" in path:
        raise OSError(5, "Input/output error")
    return real_new(self, path, private)


LocalFS.open_new = not_in_c
p.sync()
LocalFS.open_new = real_new
check(p.has("B/new.txt") and not p.has("C/new.txt") and p.t.failed == 1, "three folders, and a copy to the third one fails")
check(p.item("new.txt").acts == ["", "", "new"], f"it is still to be copied there {p.item('new.txt').acts}")
p.found.decide_again()
check(p.item("new.txt").acts == ["", "", "new"], "...worked out again too")
p.compare()
check(p.found.memory.sure and p.item("new.txt").acts == ["", "", "new"],
      f"compared again as well: it was never in C, so it wasn't deleted from it {p.item('new.txt').acts}")
p.sync()
check(p.alike(), "...the next sync brings it there")
p.remove("C/new.txt")
p.sync()
check(not p.has("A/new.txt") and not p.has("B/new.txt") and len(trashed) == 2, "deleted in one of three: deleted in the two others")

p = filled()
p.remove("B/one.txt")
p.put("A/two.txt", "changed", T0 + 100)
p.compare()
token = CancelToken()
real_begin = engine._begin


def cancelled_at_once(t, opts, title, make):
    def then(transfer):
        plan = make(transfer)
        transfer.job.token.cancel()
        return plan
    return real_begin(t, opts, title, then)


engine._begin = cancelled_at_once
p.sync(compare_first=False)
engine._begin = real_begin
check(p.t.state == tm.CANCELLED and p.has("A/one.txt") and p.get("B/two.txt") == "text of two.txt", "cancelled: nothing was done")
p.compare()
check(p.kinds() == {"one.txt": "delete", "two.txt": "overwrite"}, "...and all of it comes up again")

p = filled()
real_write = memory.write_marker


def read_only(side, *rest):
    if side.root == p.roots[1]:
        raise PermissionError(13, "Permission denied")
    return real_write(side, *rest)


memory.write_marker = read_only
p.put("A/more.txt", "more")
p.sync()
memory.write_marker = real_write
check("Permission denied" in p.found.memory.trouble and p.has("B/more.txt"), "no note can be left in a folder: it says so")
p.remove("A/more.txt")
p.compare()
check(p.item("more.txt").kind == "new", "...and the next time doesn't claim to know what was deleted")

with open(p.path("A/" + MARKER), "w") as fh:
    fh.write("not what PyExplorer wrote")
p.compare()
check(not p.found.memory.sure and p.found.counts["delete"] == 0, "a broken note in a folder: the same")
p = filled()
where = memories._path(p.found.memory.id)
with open(where, "wb") as fh:
    fh.write(b"\x1f\x8bbroken")
p.remove("A/one.txt")
p.compare()
check(not p.found.memory.sure and p.item("one.txt").kind == "new", "a broken memory: the same")

p = filled()
p.compare()
p.setup.folders.reverse()
p.roots.reverse()
p.remove("A/one.txt")                                        # (A is now what was B)
p.compare()
check(p.found.memory.sure and p.item("one.txt").acts == ["", "delete"], "the folders given in another order are known all the same")
for folders, words in ((["/a", "/a"], "are the same folder"), (["/a/b", "/a"], "A is inside B"), (["/a"], "at least two")):
    check(words in problem_with(folders), f"refused: {folders}")
link = os.path.join(p.top, "link")
os.symlink(p.roots[0], link)
try:
    read(SyncSetup([p.roots[0], link]), [Side(vfs.local, p.roots[0]), Side(vfs.local, link)], memories)
    check(False, "the same folder through a link")
except ValueError as exc:
    check("same folder" in str(exc), "...also when one of them is reached through a link")
token = CancelToken()
token.cancel()
try:
    p.compare(token)
    check(False, "cancelled")
except Cancelled:
    check(True, "comparing can be cancelled")

print("undone, and folders that are in two syncs")


def part(p, letters):
    """Two of its three folders, as a sync of their own."""
    q = Pair.__new__(Pair)
    q.top, q.t, q.roots = p.top, None, [p.roots["ABC".index(letter)] for letter in letters]
    q.setup = SyncSetup(list(q.roots))
    return q


p = Pair(3)
for side in "ABC":
    p.put(f"{side}/keep.txt", "keep")
ab, ac, again = part(p, "AB"), part(p, "AC"), part(p, "AB")
ab.sync()
ac.sync()
p.put("B/new.txt", "new in B")
recorded = []
engine._record, really_record = lambda kind, items, *more: recorded.append((items, more)), engine._record
ab.sync()
engine._record = really_record
ac.sync()
check(p.has("A/new.txt") and p.has("C/new.txt") and ab.found.memory.sure and ac.found.memory.sure, "a new file in B: to A by one sync, and from there to C by another")
ab.compare()
items, about = recorded[0][0], next(more for more in recorded[0][1] if isinstance(more, dict))
afterwards = memories.undoing(about, items)
p.remove("A/new.txt")                                        # (what undoing does with it: tests/test_plans.py)
afterwards([])
check(not memories.still(ab.found.memory), "the first one is undone: what was compared before that isn't how it is any more")
try:
    Work(ab.found, OldVersions(vfs), memories).plan()
    said = ""
except OSError as exc:
    said = str(exc)
check(said == STALE, f"...and isn't carried out: {said}")
ab.compare()
check(ab.item("new.txt").acts == ["new", ""], "compared again: the file is new in B, as it was before")
ac.compare()
check(ac.item("new.txt").acts == ["new", ""], "...and new in C for the other sync: it doesn't look deleted in A, or C would lose it")
ab.compare()
again.sync()
try:
    Work(ab.found, OldVersions(vfs), memories).plan()
    said = ""
except OSError as exc:
    said = str(exc)
check(said == STALE and p.has("A/new.txt"), "the folders were synchronised elsewhere since they were compared: this comparison isn't used either")

print("mirror and update")
p = Pair(mode="mirror", source=0)
p.put("A/both.txt", "A's", T0)
p.put("B/both.txt", "B's newer one", T0 + 900)
p.put("A/sub/new.txt", "new")
p.put("B/only here.txt", "only in B")
p.put("B/more/x.txt", "x")
film = big()
p.put("A/films/film.mkv", film)
p.put("B/film old.mkv", film)                                # (the same file, under another name)
p.compare()
check(p.item("both.txt").acts == ["", "overwrite"] and p.found.totals[1].older == 1, "mirror: B gets A's version, though its own is newer")
check(p.kinds()["only here.txt"] == "delete" and p.kinds()["more"] == "delete", "...and what only B has goes")
check(p.item("films/film.mkv").kind == "rename" and p.item("film old.mkv").into is p.item("films/film.mkv"),
      "...a file it has under another name is renamed, without any memory (looked inside: the same)")
check(p.found.much_goes(1) == "" and p.found.much_goes(0) == "", "a few deletions are nothing out of the ordinary")
p.sync(compare_first=False)
check(p.t.ok and p.alike() and not p.has("A/" + MARKER) and not p.has("B/" + MARKER), "mirrored; no note is left in the folders")
twin = big(1000)
p.put("B/made by hand.bin", twin)
p.put("A/another.bin", big(1000))                            # (the same size and date, something else in it)
p.compare()
check(p.kinds() == {"made by hand.bin": "delete", "another.bin": "new"}, "size and date aren't enough to call it renamed")
for name in os.listdir(p.roots[0]):
    p.remove("A/" + name)
p.compare()
check(p.found.much_goes(1) == "4 of the 4 files in B", f"an empty source would delete everything: that is asked about {p.found.much_goes(1)}")

p = Pair(mode="update", source=1)
p.put("B/newer.txt", "new", T0 + 900)
p.put("A/newer.txt", "old")
p.put("B/older.txt", "old")
p.put("A/older.txt", "newer", T0 + 900)
p.put("B/fresh/f.txt", "f")
p.put("A/only here.txt", "only in A")
p.put("A/unclear.txt", "this")
p.put("B/unclear.txt", "or that")
p.compare()
check(p.kinds() == {"newer.txt": "overwrite", "older.txt": "skip", "fresh": "new", "fresh/f.txt": "new", "only here.txt": "skip",
                    "unclear.txt": "skip"}, f"update, from B: only new and newer files {p.kinds()}")
check(p.item("older.txt").why == "The one in A is newer" and "Only in A" in p.item("only here.txt").why and
      "same date" in p.item("unclear.txt").why, "...and why the others are left alone")
p.found.choose([p.item("only here.txt")], 0)
check(p.item("only here.txt").acts == ["", "new"], "...but you can choose one all the same")
p.sync(compare_first=False)
check(p.t.ok and p.get("A/newer.txt") == "new" and p.get("B/only here.txt") == "only in A" and p.get("A/older.txt") == "newer",
      "updated")

print("by content; capitals, links and other things that are left alone")
p = Pair(compare="content")
p.put("A/redated.txt", "the same text")
p.put("B/redated.txt", "the same text", T0 + 5000)
p.put("A/damaged.bin", b"12345678")
p.put("B/damaged.bin", b"12345xyz")
p.compare()
check(p.kinds() == {"damaged.bin": "decide"}, f"by content: another date isn't a difference, other bytes are {p.kinds()}")
p.setup.compare = "date"
p.compare()
check(p.kinds() == {"redated.txt": "decide"} and p.found.alike == 1, "by size and date it is the other way round (and it says that "
      "content would tell)")
p = filled(compare="content")
p.put("B/two.txt", "text of tw0.txt")
hashing.forget_checksums()                                   # (another day: a file isn't read twice while it looks unchanged)
p.compare()
check(p.item("two.txt").kind == "decide" and "though its size and date" in p.item("two.txt").why, "bytes that changed by themselves")

p = Pair()
p.put("A/Report.txt", "1")
p.put("B/report.txt", "1")
p.put("A/a:b.txt", "colon")
p.put("A/what?/x.txt", "x")
p.put("A/dir/file.txt", "x")
p.put("B/dir", "a file")
os.symlink("Report.txt", p.path("A/link"))
p.put("A/Thumbs.db", "t")
p.put("A/logs/today.log", "l")
p.put("B/logs/old.log", "l")
p.put("A/~$open.docx", "lock")
p.put("A/.Report.txt.1a2b3c4d.part", "ours")
p.setup.leave_out += ["logs/"]
real_system = compare._system
compare._system = lambda side: "vfat"                        # as if both were on sticks
p.compare()
kinds = p.kinds()
check("Report.txt" not in kinds and "report.txt" not in kinds, "Report.txt and report.txt: one file, where a drive can't tell them apart")
check(kinds["a:b.txt"] == kinds["what?"] == kinds["what?/x.txt"] == "skip" and "Names can't contain :" in p.item("a:b.txt").why,
      f"names a stick can't hold are left alone {p.item('what?/x.txt').why}")
p.put("B/one hour.txt", "h", T0 + 3600)
p.put("A/one hour.txt", "h")
p.compare()
check("one hour.txt" not in p.kinds(), "FAT: an hour apart is the clocks having changed")
p.put("A/REPORT.txt", "2")
p.compare()
check([k for r, k in p.kinds().items() if r.lower() == "report.txt"] == ["skip", "skip"],
      f"two names in A that B can't tell apart: both are left alone {p.kinds()}")
compare._system = real_system
p.compare()
kinds = p.kinds()
check(kinds["Report.txt"] == kinds["report.txt"] == kinds["REPORT.txt"] == "new", "where they can be told apart they are three files")
check([i.kind for i in p.found.top.walk() if i.rel.startswith("dir")] == ["skip"] * 3 and "a folder in another" in p.item("dir").why,
      "a file in one folder and a folder in the other: left alone, with what is in it")
check(kinds["link"] == "skip" and "link in A" in p.item("link").why, "links are left alone")
check(kinds["logs"] == kinds["Thumbs.db"] == kinds["~$open.docx"] == "out" and "logs/today.log" not in kinds, "names on the list are left out")
check(not any(".part" in rel for rel in kinds), "our own temporary files don't show at all")
p.sync(compare_first=False)
check(p.t.ok and not p.has("B/Thumbs.db") and p.has("A/logs/today.log") and p.has("B/a:b.txt") and not p.has("B/link"), "...and stay where they are")
p.remove("A/dir")
p.remove("B/dir")
p.sync()
p.put("B/Report.txt", "now")
os.remove(p.path("A/Report.txt"))
os.makedirs(p.path("A/Report.txt"))
p.compare()
check({p.item("Report.txt").kind} == {"skip"}, "a file became a folder: left alone")

print("choices")
p = filled()
for n in range(5):
    p.put(f"A/mine/{n}.txt", str(n))
p.put("A/docs/three.txt", "changed", T0 + 500)
p.rename("A/one.txt", "A/uno.txt")
p.compare()
p.found.choose([p.item("mine")], LEAVE)
check({k for r, k in p.kinds().items() if r.startswith("mine")} == {"skip"} and p.found.counts["new"] == 0,
      "a folder left alone: everything in it")
p.found.choose([p.item("mine/3.txt")], None)
check(p.item("mine/3.txt").kind == "new" and p.item("mine").acts == ["", "new"] and p.found.counts["new"] == 1,
      "...but for one file: its folder is made for it")
p.found.choose([p.item("uno.txt")], LEAVE)
check(p.item("uno.txt").kind == p.item("one.txt").kind == "skip", "a renamed file left alone: under both its names")
p.found.choose([p.item("uno.txt")], None)
check(p.item("uno.txt").kind == "rename" and p.found.counts["rename"] == 1, "...and back")
p.found.choose([p.item("uno.txt")], 1)
check(p.item("one.txt").kind == "rename" and p.item("one.txt").acts == ["rename", ""] and p.item("one.txt").was is p.item("uno.txt"),
      "B's version of a renamed file: A gets the old name back")
before = [list(map(list, p.found.top.sums)), dict(p.found.counts), p.found.totals[1].copy]
p.found.choose([p.item("docs/three.txt")], 1)
check(p.item("docs/three.txt").acts == ["overwrite", ""] and p.found.totals[0].older == 1, "the older version, if you say so")
p.found.choose([p.item("docs/three.txt")], None)
check(before == [list(map(list, p.found.top.sums)), dict(p.found.counts), p.found.totals[1].copy], "the figures are what they were")
p.sync(compare_first=False)
check(p.t.ok and p.files("B") == ["docs/four.txt", "docs/three.txt", "mine/3.txt", "one.txt", "two.txt"] and p.has("A/one.txt"),
      f"carried out as chosen {p.files('B')}")

print("where replaced and deleted files go")
import ctypes  # noqa: E402

from explorer.services import trash  # noqa: E402
kinds_of_drive = {"C:\\": 3, "E:\\": 2, "Z:\\": 4}               # (as Windows says: built in, a stick, a network drive)
ctypes.windll = SimpleNamespace(kernel32=SimpleNamespace(GetDriveTypeW=lambda root: kinds_of_drive.get(root, 1)))
real_split, real_abs = os.path.splitdrive, os.path.abspath
trash.IS_WINDOWS, os.path.splitdrive, os.path.abspath = True, lambda path: (path[:2], path[2:]), lambda path: path
answers = [trash.has_trash(path) for path in ("C:\\Work", "E:\\Work", "Z:\\Work", "\\\\nas\\Work")]
trash.IS_WINDOWS, os.path.splitdrive, os.path.abspath = False, real_split, real_abs
del ctypes.windll
check(answers == [True, False, False, False] and trash.has_trash("/media/stick"),
      f"Windows has a Recycle Bin on built-in drives only (simulated) {answers}")
old_versions.trash.has_trash = lambda path: False                  # (a stick on Windows, a network drive)
p = filled()
p.put("A/one.txt", "changed", T0 + 500)
p.remove("A/docs")
p.sync()
bins = p.path("B/" + old_versions.BIN)
kept = sorted(os.path.relpath(os.path.join(d, f), bins).split(os.sep, 1)[1] for d, _s, fs in os.walk(bins) for f in fs)
check(p.t.ok and not trashed and kept == ["docs/four.txt", "docs/three.txt", "one.txt"], f"no trash there: a hidden folder by date {kept}")
p.compare()
check(not p.kinds(), "...which takes no part in the next sync")
old_versions.trash.has_trash = lambda path: True
p = filled(old="folder")
p.setup.old_folder = tempfile.mkdtemp(prefix="pyx-sync-old-")
p.put("A/one.txt", "changed", T0 + 500)
p.remove("A/docs")
p.sync()
kept = sorted(os.path.relpath(os.path.join(d, f), p.setup.old_folder) for d, _s, fs in os.walk(p.setup.old_folder) for f in fs)
check(p.t.ok and len(kept) == 3 and kept[2].startswith("Work/one (") and not p.has("B/docs"), f"a folder of your choice, with the date {kept}")
p = filled(old="none")
p.put("A/one.txt", "changed", T0 + 500)
p.remove("A/docs")
p.sync()
check(p.t.ok and p.alike() and not trashed and not p.has("B/docs") and p.get("B/one.txt") == "changed", "nowhere: they are gone")

print("a server")
from local_sftp import LocalSftp, paramiko  # noqa: E402
if paramiko is None:
    print("  (skipped: paramiko isn't installed)")
else:
    server = LocalSftp()
    real_resolve = vfs.resolve
    vfs.resolve = lambda path: server.fs if path.startswith("sftp://") else real_resolve(path)
    for server.dates in (True, False):
        how = "a server" if server.dates else "one that doesn't keep dates"
        p = Pair()
        here = list(p.roots)
        p.roots[1] = server.prefix + here[1]
        p.path = lambda where, here=here: os.path.join(here["AB".index(where[0])], *where.split("/")[1:])
        p.files = lambda letter, here=here: sorted(
            os.path.relpath(os.path.join(d, f), here["AB".index(letter)]) for d, _s, fs in os.walk(here["AB".index(letter)])
            for f in fs if f != MARKER and old_versions.BIN not in d)
        p.put("A/docs/one.txt", "one")
        p.put("A/film.mkv", film)
        p.put("B/there.txt", "there")
        p.sync()
        check(p.t.ok and p.alike() and not p.kinds(), f"{how}: copied both ways {[f.error for f in p.t.files if f.error]}")
        p.compare()
        check(p.found.memory.sure and not p.kinds(), f"{how}: compared again, all the same {p.kinds()}")
        p.rename("A/film.mkv", "A/films/holiday.mkv")
        p.put("A/docs/one.txt", "one, changed", time.time())
        p.remove("B/there.txt")
        p.compare()
        check(p.kinds() == {"films": "new", "films/holiday.mkv": "rename", "docs/one.txt": "overwrite", "there.txt": "delete"},
              f"{how}: what changed is found, a renamed file too {p.kinds()}")
        p.sync(compare_first=False)
        check(p.t.ok and p.alike() and trashed == [p.path("A/there.txt")] and p.has("B/" + old_versions.BIN),
              f"{how}: carried out; the old version is in a hidden folder there {[f.error for f in p.t.files if f.error]}")
        p.compare()
        check(not p.kinds(), f"{how}: all the same")
    vfs.resolve = real_resolve
    server.close()

print("saved syncs")
store = JsonStore(os.path.join(cfg, "syncs.json"))
saved = SavedSyncs(store)
mine = SyncSetup(["/home/a/Work", "/media/stick/Work"], mode="mirror", name="Work", old="none")
saved.put(mine)
saved.note(mine.id, {"when": 5, "text": "3 files", "ok": True})
again = SavedSyncs(store)
check(len(again.syncs) == 1 and again.get(mine.id).mode == "mirror" and again.get(mine.id).last["text"] == "3 files", "kept, with how it went")
mine.name = "Work to stick"
again.put(mine)
check([s.name for s in SavedSyncs(store).syncs] == ["Work to stick"], "rename")
again.remove(mine.id)
check(not SavedSyncs(store).syncs, "forgotten")
check(short_names(["D:\\Work", "\\\\nas\\backup\\Work"]) == ["Work (D:)", "Work (backup)"] and
      SyncSetup(["/a/Photos", "/b/Copy"], mode="update", source=0).title == "Photos → Copy", "what they are called")
check(SyncSetup.from_dict({"folders": ["/a", 5]}) is None and SyncSetup.from_dict({"folders": ["/a", "/b"], "mode": "?", "source": 7,
      "new in a later version": 1}).mode == "two", "a file written by hand, or by another version, is no trouble")

# ======================================================================
print("in the interface")
from PySide6.QtCore import QModelIndex, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
from explorer.app import build_context  # noqa: E402
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.core.settings import Settings  # noqa: E402
from explorer.ui import context_menu, dialogs  # noqa: E402
from explorer.ui.context_menu import build_item_menu  # noqa: E402
from explorer.ui.sync import look  # noqa: E402
from explorer.ui.sync import tab as sync_tab  # noqa: E402
from explorer.ui.sync.review import ReviewDialog  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1400, 860)
main.show()
NONE, CTRL = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier
LEFT_BUTTON = Qt.MouseButton.LeftButton
said = []
dialogs.info = lambda parent, title, message: said.append(title)


def spin(cond=lambda: False, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app.processEvents()
    return cond()


def settle():
    spin(timeout=0.05)


p = filled()
p.put("A/one.txt", "changed in A", T0 + 500)
p.put("B/new.txt", "new in B", T0 + 500)
p.put("A/docs/three.txt", "A's", T0 + 500)
p.put("B/docs/three.txt", "B's version", T0 + 900)
for n in range(60):
    p.put(f"A/many/{n:02}.txt", str(n))
before = (p.files("A"), p.files("B"))

folder_tab = ctx.commands.active_tab()
menu = build_item_menu(ctx, folder_tab, [FileEntry("A", p.roots[0], "", True), FileEntry("B", p.roots[1], "", True)])
action = next((a for a in menu.actions() if a.text() == "Synchronise these folders"), None)
check(action is not None, "two folders selected: 'Synchronise these folders' on their menu")
ctx.sync_memories = memories                                 # (what the tests above remembered)
action.trigger()
window = ctx.utilities.windows[-1]
tab = window.tab
check(tab.KIND == "sync" and window.isVisible() and window is not main and ctx.commands.active_tab() is folder_tab and
      main.panel_area.isVisible(), "Sync opens in a window of its own; the panels and their tabs are as they were")
check(spin(lambda: tab.found is not None), "it compares them at once")
rows = tab.sides.rows
names = [i.rel for i in rows.items]
check(names[:3] == ["docs", "docs/three.txt", "many"] and names[-2:] == ["new.txt", "one.txt"] and len(names) == 65,
      f"the changes, folders first {names[:3]} {names[-2:]}")
check(tab.filter.buttons["changes"].text() == "Changes 63" and tab.filter.buttons["decide"].text() == "To decide 1" and
      tab.filter.buttons["same"].text() == "The same 2", f"how many of each {[b.text() for b in tab.filter.buttons.values()]}")
check(tab.figures.text() == "A: 1 new      B: 60 new, 1 overwrite", f"what changes in each folder: {tab.figures.text()}")
check(tab.header.subtitle_label.text().startswith("65 files · compared: Today ") and "last synchronised: Today" in
      tab.header.subtitle_label.text(), f"how many, when they were compared and last the same: {tab.header.subtitle_label.text()}")
left, right = (pane.view for pane in tab.sides.panes)
strip = tab.sides.panes[1].strip


def row_of(rel):
    return next(n for n, i in enumerate(rows.items) if i.rel == rel)


def item_of(rel):
    return next(i for i in tab.found.top.walk() if i.rel == rel)


def click(view, rel, mods=NONE, button=LEFT_BUTTON, double=False):
    view.scrollTo(view.model().index(row_of(rel), 0))
    rect = view.visualRect(view.model().index(row_of(rel), 0))
    at = QPoint(rect.left() + 90, rect.center().y())
    QTest.mouseClick(view.viewport(), button, mods, at)
    if double:
        QTest.mouseDClick(view.viewport(), button, mods, at)
    settle()


def click_strip(rel):
    left.scrollTo(left.model().index(row_of(rel), 0))
    settle()
    y = right.visualRect(right.model().index(row_of(rel), 0)).center().y() + strip._top()
    QTest.mouseClick(strip, LEFT_BUTTON, NONE, QPoint(strip.width() // 2, y))
    settle()


print("  ...clicking")
click(right, "docs/three.txt")
check(item_of("docs/three.txt").acts == ["overwrite", ""] and not tab.decide_btn.isVisible(), "a click on B's version uses it everywhere")
click(left, "docs/three.txt")
check(item_of("docs/three.txt").acts == ["", "overwrite"], "...a click on A's that one")
click_strip("docs/three.txt")
check(item_of("docs/three.txt").kind == "skip" and "docs/three.txt" in [i.rel for i in rows.items], "a click on the arrow leaves it alone (still shown)")
click_strip("docs/three.txt")
check(item_of("docs/three.txt").kind == "decide" and tab.decide_btn.text() == "1 file to decide", "...another one undoes that")
opened = []
ctx.commands.open_file = lambda path, app=None: opened.append(path)
click(right, "one.txt", double=True)
check(opened == [p.path("B/one.txt")] and item_of("one.txt").choice is None and item_of("one.txt").acts == ["", "overwrite"],
      f"a double-click opens the file, and chooses nothing {opened} {item_of('one.txt').acts}")
click(left, "new.txt")
check(item_of("new.txt").acts == ["new", ""], "a click where the file isn't does nothing (deleting is on the menu)")
click(left, "one.txt")
click(left, "new.txt", CTRL)
check([i.rel for i in tab.sides.selected()] == ["new.txt", "one.txt"] and item_of("one.txt").choice is None and
      len(right.selectionModel().selectedRows()) == 2, "Ctrl+click selects, in every pane")


def menu_texts(number, rel, pick=None):
    """The menu on a line: its texts; ``pick``: trigger the one that starts like this."""
    shown = []

    class FakeMenu(context_menu.QMenu):
        def exec(self, _pos):
            shown.extend(a.text() for a in self.actions() if a.text())
            for a in self.actions():
                if pick and a.text().startswith(pick):
                    a.trigger()
    real, context_menu.QMenu = context_menu.QMenu, FakeMenu
    tab._menu(number, item_of(rel), QPoint(0, 0))
    context_menu.QMenu = real
    settle()
    return shown


texts = menu_texts(0, "new.txt", "Use A's version")
check(any(t == "Use A's version of 2 files in every folder (1 of them is not in A: deleted)" for t in texts) and
      item_of("new.txt").acts == ["", "delete"], f"the menu works on all that is selected {texts[:2]}")
menu_texts(0, "new.txt", "Undo")
check(item_of("new.txt").acts == ["new", ""] and item_of("one.txt").choice is None, "...and undoes")
click(left, "many")
check(len(rows.items) == 5 and left.model().rowCount() == right.model().rowCount() == 5, "a click on a folder closes it, in every pane")
click(left, "many")
click(left, "many/05.txt")
texts = menu_texts(0, "many", "Leave 60 files alone")
check(item_of("many/05.txt").kind == "skip" and tab.found.counts["new"] == 1, f"a folder's menu is about all that is in it {texts[:3]}")
menu_texts(0, "many", "Undo")
left.verticalScrollBar().setValue(300)
settle()
check(right.verticalScrollBar().value() == 300 == left.verticalScrollBar().value(), "the panes scroll together")
left.horizontalHeader().resizeSection(1, 120)
settle()
check(right.columnWidth(1) == 120, "...and their columns are as wide")
left.setFocus()
left.setCurrentIndex(left.model().index(row_of("docs/three.txt"), 0))
QTest.keyClick(left, Qt.Key.Key_Return)
settle()
check(item_of("docs/three.txt").choice == 0 and right.currentIndex().row() == row_of("docs/three.txt"), "Return uses the version of this pane")
QTest.mouseClick(left.horizontalHeader().viewport(), LEFT_BUTTON, NONE,
                 QPoint(left.horizontalHeader().sectionPosition(1) + 20, 8))
settle()
order = [i.rel for i in rows.items if i.rel.startswith("many/")]
check(order[0] == "many/00.txt" and [i.rel for i in rows.items][0] == "docs" and left.columns._sort is not None and right.columns._sort is None,
      "a click on a header sorts, the same in every pane")
left.columns.forget_sort()
tab.sides.sort_by(0, None)

tab.select_all()
check(len(tab.sides.selected()) == len(rows.items), "Ctrl+A selects all lines")

print("  ...showing")
tab._show("same")
check([i.rel for i in rows.items] == ["docs", "docs/four.txt", "two.txt"], "Show: the same")
tab._show("delete")
check(not rows.items and tab.idle.isVisible() and tab.idle_label.text() == "Nothing of this kind", "Show: something there is none of")
tab._show("changes")
check(not tab.idle.isVisible() and len(rows.items) == 65, "...and back")
image = left.viewport().grab().toImage()
pal = look.colours(ctx.theme.palette)
at = right.visualRect(right.model().index(row_of("many/05.txt"), 2))
right.scrollTo(right.model().index(row_of("many/05.txt"), 0))
settle()
at = right.visualRect(right.model().index(row_of("many/05.txt"), 2))
shade = right.viewport().grab().toImage().pixelColor(at.right() - 3, at.top() + 3)
check(shade == QColor(pal["new"]), f"new files are in the theme's accent {shade.name()} {pal['new']}")

print("  ...how, and where")
tab._set_mode("mirror")
check(spin(lambda: not tab.sides.locked) and item_of("new.txt").acts == ["", "delete"] and tab.sources.isVisible() and
      item_of("docs/three.txt").choice is None, "mirror: worked out anew, your choices are forgotten")
tab._set_source(1)
check(spin(lambda: not tab.sides.locked) and item_of("new.txt").acts == ["new", ""] and "A becomes an exact copy of B" in tab.explain.text(),
      f"...from B {tab.explain.text()}")


def looked_through(cls=ReviewDialog):
    """The dialog that shows what will happen, once it has worked it out."""
    dialog = cls(tab, ctx, tab.found)
    check(spin(lambda: dialog._ready), f"what will happen is worked out: {dialog.bar.summary.text()}")
    return dialog


def plan_rows(dialog):
    """Everything on its list, as it says it: [(how deep, name, what happens)]"""
    model, out = dialog.view.model, []

    def go(parent, depth):
        for n in range(model.rowCount(parent)):
            index = model.index(n, 0, parent)
            out.append((depth, index.data(), index.siblingAtColumn(2).data()))
            go(index, depth + 1)
    go(QModelIndex(), 0)
    return out


dialog = looked_through()
check(dialog.sure.isVisibleTo(dialog) and dialog.sure.text() == "Yes, delete 60 of the 64 files in A" and not dialog.bar.button.isEnabled(),
      f"deleting most of a folder needs a tick first: {dialog.sure.text()}")
dialog.sure.setChecked(True)
check(dialog.bar.button.isEnabled() and dialog.bar.button.text() == "Run 63 changes" and
      dialog.bar.summary.text().startswith("1 new, 2 overwrite, 60 delete"),
      f"...then it can start: {dialog.bar.button.text()}: {dialog.bar.summary.text()}")
lines = plan_rows(dialog)
check(lines[0] == (0, f"A   {p.roots[0]}", "1 new, 2 overwrite, 60 delete") and (1, "many", "✕ Delete: with the 60 files in it") in lines and
      (2, "three.txt", "↻ Overwrite") in lines and (1, "new.txt", "+ New") in lines,
      f"each folder with what happens in it, file by file; a folder that goes in one piece is one line {lines}")
dialog.old.setCurrentIndex(dialog.old.findData("none"))
check(spin(lambda: dialog._ready) and not any("in it" in what for _d, _n, what in plan_rows(dialog)) and
      sum(1 for _d, name, _w in plan_rows(dialog) if name.endswith(".txt")) == 63 and dialog.view.counts["delete"] == 60,
      "...file by file where they are deleted for good, and just as many")
dialog.setup.old_folder = p.path("B/docs")
dialog.old.setCurrentIndex(dialog.old.findData("folder"))
check(spin(lambda: dialog._ready) and not dialog.bar.button.isEnabled() and "is inside B" in dialog.bar.summary.text() and
      dialog.where.text() == p.path("B/docs"), "old versions can't go into one of the folders")
dialog.setup.old_folder = ""
dialog.old.setCurrentIndex(dialog.old.findData("trash"))
check(spin(lambda: dialog._ready) and dialog.bar.button.isEnabled(), "...back to the trash")
dialog.deleteLater()
tab._set_mode("two")
spin(lambda: not tab.sides.locked)
found = tab.found


def syncs():
    return [t for t in ctx.commands.all_tabs() if getattr(t, "KIND", "") == "sync"]


check(tab.mode_btn.text() == "Open as tab", "its window has the button every utility has")
tab.mode_btn.click()
settle()
check(tab.window() is main and ctx.commands.active_tab() is tab and folder_tab in tab.panel.tabs and not ctx.utilities.windows and
      tab.mode_btn.text() == "Open in a window", "'Open as tab': a tab like any other, next to the folders")
ctx.commands.duplicate_tab()
check(syncs() == [tab], "there is only one Sync")
tab.panel.activate(tab.panel.tab_widget.indexOf(folder_tab))
ctx.commands.open_sync()
check(ctx.commands.active_tab() is tab and tab.found is found and syncs() == [tab], "opened again: that tab, as it was")
tab.mode_btn.click()
settle()
check(tab.window() is not main and tab.window().isVisible() and tab not in main.panel_area.active_panel.tabs and tab.found is found,
      "'Open in a window': a window again, with what it had")
ctx.settings.set("utilities.sync", "tab")
other = Pair()
ctx.commands.open_sync(other.roots)
check(syncs() == [tab] and tab.window() is not main and tab.setup.folders == other.roots, "other folders: in the one that is open")
tab.window().close()
settle()
ctx.commands.open_sync(p.roots)
tab = ctx.commands.active_tab()
check(syncs() == [tab] and tab.window() is main, "Settings says a tab: it opens as one")
older = JsonStore(os.path.join(cfg, "older settings.json"))
older.save({"utilities": {"sync": "panels"}})
check(Settings(older).get("utilities.sync") == ctx.settings.default("utilities.sync") == "window",
      "a window is the default, also for who had it in place of the panels")
spin(lambda: tab.found is not None)
rows, strip = tab.sides.rows, tab.sides.panes[1].strip
left, right = (pane.view for pane in tab.sides.panes)
check(before == (p.files("A"), p.files("B")), "nothing has been changed so far")

print("  ...doing it")
old_versions.trash.has_trash = lambda path: True
trashed.clear()
click(left, "docs/three.txt")
asked = []


class Accept(ReviewDialog):
    def exec(self):
        spin(lambda: self._ready)
        asked.append(self.note.text())
        asked.append([what for _d, name, what in plan_rows(self) if name == "three.txt"])
        return QDialog.DialogCode.Accepted


sync_tab.ReviewDialog = Accept
tab.go_btn.click()
check(asked == ["Nothing is deleted. 1 newer file is replaced by an older version.", ["↻ Overwrite: with an older version"]],
      f"before it starts you see what happens {asked}")
check(tab._running and tab.bottom.currentWidget() is tab.foot and not tab.modes.isEnabled() and not tab.sides.may_choose(item_of("docs/four.txt")),
      "while it runs nothing can be chosen")
check(spin(lambda: not tab._running), "it runs in Transfers")
t = ctx.transfer_log.transfers[-1]
check(t.ok and t.kind == "sync" and p.alike() and t.file_count == 63, f"and makes them the same {t.message} {t.file_count}")
check(len(rows.items) == 65 and tab.foot.headline.text() == "✓ The folders are the same" and tab.run_filter.buttons["done"].text() == "Done 63" and
      tab.found.counts["same"] == 65, f"what was done stays on show; the comparison is up to date {tab.foot.headline.text()} {tab.found.counts}")
tab._leave_run()
tab._update()
check(not rows.items and tab.idle_label.text() == "The folders are the same", "...without reading the folders again")
from explorer.ui.transfers.panel import title_of  # noqa: E402
check(title_of(t).startswith("Synchronised Work (A) ⇄ Work (B)") and "63 copied" in t.outcome(), f"{title_of(t)}; {t.outcome()}")
ctx.transfer_ui.show(t)
settle()
check(ctx.transfer_ui.panel.files.rowCount() == len(t.files) and ctx.transfer_ui.panel.open_btn.text() == "Open folder", "Transfers lists all of it")
ctx.transfer_ui.window.hide()

print("  ...saved")
sync_tab.ask_name = lambda parent, setup: "My work"
tab._choose()
check(tab.stack.currentWidget() is tab.saved, "the page with the saved ones")
tab.saved.save_btn.click()
check([s.name for s in ctx.syncs.syncs] == ["My work"] and tab.saved.list.topLevelItemCount() == 1, "the open folders are saved")
dialogs.confirm = lambda *a, **k: True
tab.saved.save_btn.click()
check(len(ctx.syncs.syncs) == 1, "...under the same name again: the one there is replaced")
p.remove("B/two.txt")
tab.saved.open_btn.click()
check(spin(lambda: tab.found is not None and not tab._scanning) and item_of("two.txt").acts == ["delete", ""] and "My work" in tab.title,
      "opened: it compares, and knows what was deleted")
tab.synchronise()
spin(lambda: not tab._running)
check(not p.has("A/two.txt") and ctx.syncs.syncs[0].last["ok"] and ctx.syncs.syncs[0].last["text"] == "1 deleted, no problems",
      f"how it went is kept with it: {ctx.syncs.syncs[0].last['text']}")
gone = p.roots[1] + " (unplugged)"
os.rename(p.roots[1], gone)
tab.start()
check(spin(lambda: not tab._scanning) and tab.found is None and tab.idle_label.text().startswith("B isn't there"),
      f"a folder that isn't there: {tab.idle_label.text()}")
tab._choose()
check(spin(lambda: "(not there)" in tab.saved.list.topLevelItem(0).text(1)) and not tab.saved.open_btn.isEnabled(), "...is marked on the list of saved ones")
os.rename(gone, p.roots[1])
tab.saved.back.emit()

print("  ...folders")
q = Pair(3)
q.put("A/x.txt", "x")
q.put("C/y.txt", "y")
tab.set_folders(q.roots[:2])
check(tab.found is None and tab.start_btn.isEnabled() and len(tab.sides.panes) == 2, "other folders: compared when you say so")
tab.sides.add_wanted.disconnect()
tab.set_folders(q.roots)
tab.start_btn.click()
check(spin(lambda: tab.found is not None) and len(tab.sides.panes) == 3 and item_of("x.txt").acts == ["", "new", "new"] and
      item_of("y.txt").acts == ["new", "new", ""], "three folders")
check([look.between(item_of("y.txt"), i)[0] for i in (0, 1)] == ["←", "←"] and [look.between(item_of("x.txt"), i)[0] for i in (0, 1)] == ["→", "→"],
      "arrows from the version used, to each side")
tab.setup.leave_out = []
tab._leave_out_too("*.txt")
check(tab.found.counts["out"] == 2 and tab.found.counts["new"] == 0 and tab.ctx.settings.get("sync.leave_out") == ["*.txt"], "a name left out from the menu")
tab._remove_folder(1)
check(tab.setup.folders == [q.roots[0], q.roots[2]] and tab.found is None, "a folder taken out")
tab.set_folders([q.roots[0], os.path.join(q.roots[0], "sub")])
check(not tab.start_btn.isEnabled() and "B is inside A" in tab.idle_label.text(), "folders inside each other are refused, with the reason")
with open(os.path.join(cfg, "syncs.json"), encoding="utf-8") as fh:
    check("My work" in fh.read(), "the saved ones are in the configuration folder")
main.close()
settle()
print("\nSYNC TESTS PASSED")
sys.stdout.flush()
os._exit(0)
