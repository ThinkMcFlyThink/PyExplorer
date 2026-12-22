"""
Tests for Duplicates (services/duplicates.py, ui/duplicates/).

    python tests/test_duplicates.py

1. Folders: matches climb to their parents while those are at least 90 % alike; parents that
   aren't alike enough but hold several matches group them; three copies are one group around a
   centre, listed on their own when one copy is outside a bigger match; a copy inside itself and
   copies side by side in one folder; ignored files (Thumbs.db) don't sink a match; content mode
   finds renamed files; checksums catch files that only look the same.
2. Files: three passes (same size, first and last 64 KB, full checksum); hard links, cloud-only
   files, hidden files, types, folders left out; which copy to keep.
3. Merging: what each copy has, the rules (newest, largest, the kept copy's, all, the one you
   click), picks and folders left out, the steps; carrying them out (forced, on files of its own)
   copies with a check and trashes nothing if a copy fails.
4. The test build: nothing that changes files runs - not from the services, not from any button.
5. In the interface: it opens (a window by default), lists the matches with why they stop where
   they do, a click opens the Merge page (cards, rules, table, the panel for one file, the Show
   filter, the treemap in the theme's colours), the Files page ticks all but one copy.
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
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-dup-")

from explorer.core import transfer_model as tm  # noqa: E402
from explorer.core.connections import Connections  # noqa: E402
from explorer.core.events import EventBus  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402
from explorer.core.tasks import JobManager, UIDispatcher  # noqa: E402
from explorer.core.changes import DELETE, NEW, OVERWRITE, kind_of  # noqa: E402
from explorer.services import duplicates as dup  # noqa: E402
from explorer.services import hashing, old_versions  # noqa: E402
from explorer.services.disk_usage import Scan  # noqa: E402
from explorer.services.merging import LETTERS, MergePlan  # noqa: E402
from explorer.services.transfer_engine import TransferEngine  # noqa: E402
from explorer.vfs.registry import VfsRegistry  # noqa: E402
from explorer.vfs.sftp import CredentialsProvider  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


class Now:
    """A task runner that does the work at once."""
    @staticmethod
    def submit(fn, *args, pool="", on_error=None, **kwargs):
        fn(*args, **kwargs)


_bus = EventBus()
vfs = VfsRegistry(Connections(JsonStore(os.path.join(os.environ["PYEXPLORER_CONFIG_DIR"], "c.json"))),
                  CredentialsProvider())
engine = TransferEngine(vfs, Now, JobManager(UIDispatcher(lambda ms, fn: None), _bus), tm.TransferLog(None),
                        lambda: {"verify": True, "algorithm": "blake2b"}, None, lambda folders: None,
                        lambda kind, items, *more: None, lambda event, t: None)
bin_dir = tempfile.mkdtemp(prefix="pyx-dup-bin-")
trashed = []


def to_bin(path):
    """A trash of its own: the item really leaves (as the real trash makes it)."""
    trashed.append(path)
    shutil.move(path, os.path.join(bin_dir, f"{len(trashed)}-{os.path.basename(path)}"))


old_versions.trash = SimpleNamespace(put=to_bin, has_trash=lambda path: True)


old = old_versions.OldVersions(vfs)


def carry_out(plan, force=True):
    """The copy engine does it, as the app does with changes switched on."""
    trashed.clear()
    return dup.carry_out(engine, "merge", "a test", [bin_dir], plan, force)


def refused(what, error=dup.ChangesDisabled):
    try:
        what()
    except error as exc:
        return str(exc) or True
    return ""


def steps_of(plan):
    return [(kind_of(f), f.src, f.dst) for f in plan.files() if not f.is_dir or f.action == "remove"]


def make_layout(root: str) -> None:
    """Folders like a real disk with backups: Projects (and a third Website), Photos whose parents
    differ, a copy inside itself, two copies side by side, and duplicate files."""
    rnd = random.Random(7)
    blobs = {}

    def f(rel, size, seed=None):
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        key = seed if seed is not None else rel.split("/")[-1] + str(size)
        if key not in blobs:
            blobs[key] = rnd.randbytes(size)
        with open(path, "wb") as fh:
            fh.write(blobs[key])

    def site(base, extra=(), drop=(), change=()):
        files = {"pages/index.html": 30000, "pages/about.html": 20000, "pages/contact.php": 15000,
                 "css/site.css": 25000, "js/app.js": 60000, "img/logo.png": 90000}
        for i in range(12):
            files[f"pages/blog/post{i}.html"] = 40000 + i
        for rel, size in files.items():
            if rel not in drop:
                f(f"{base}/{rel}", size, seed=(rel + "x") if rel in change else rel)
        for rel, size in extra:
            f(f"{base}/{rel}", size)

    for base in ("D/Projects", "E/Backup/Projects"):
        site(f"{base}/Website", change=("js/app.js",) if base.startswith("E") else ())
        for i in range(10):
            f(f"{base}/Shop/item{i}.dat", 70000 + i)
        for i in range(8):
            f(f"{base}/Blog/b{i}.dat", 50000 + i)
    site("D/Old PC/Website", drop=("pages/contact.php",), extra=(("drafts/ideas.md", 12000),))
    f("D/Projects/notes.txt", 9000)
    for base in ("D/Photos", "E/Backup/Photos"):
        for i in range(20):
            f(f"{base}/2023 Italy/IMG_{i:04}.jpg", 100000 + i)
        for i in range(15 if base.startswith("D") else 12):
            f(f"{base}/Wedding/W_{i:03}.jpg", 80000 + i)
        for i in range(10):
            if not (base.startswith("E") and i == 9):
                f(f"{base}/Holiday 2019/H_{i:03}.jpg", 90000 + i)
    for i in range(10):
        f(f"D/Photos/2021 Lake/L{i}.jpg", 120000 + i)
        f(f"E/Backup/Photos/Scans/S{i}.jpg", 110000 + i)
    f("D/Photos/2023 Italy/Thumbs.db", 9000, seed="t1")
    f("E/Backup/Photos/2023 Italy/Thumbs.db", 8000, seed="t2")
    for i in range(10):
        f(f"D/Documents/Recipes/r{i}.pdf", 30000 + i)
        f(f"D/Documents/Recipes/backup/Recipes/r{i}.pdf", 30000 + i)
    for i in range(6):
        f(f"D/Downloads/Fonts/font{i}.ttf", 40000 + i)
        f(f"D/Downloads/Fonts (1)/font{i}.ttf", 40000 + i)
    f("D/Downloads/Setup.exe", 300000, seed="setup")
    f("D/Installers/Setup.exe", 300000, seed="setup")
    f("D/Installers/Setup (1).exe", 300000, seed="setup")
    f("D/Downloads/same-size-a.bin", 300000, seed="other1")
    f("D/Downloads/same-size-b.bin", 300000, seed="other2")


def snapshot(root: str) -> dict:
    """Every file under root: (size, mtime) - to show nothing changed."""
    out = {}
    for folder, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(folder, name)
            st = os.stat(p)
            out[p] = (st.st_size, st.st_mtime_ns)
    return out


root = tempfile.mkdtemp(prefix="pyx-dup-data-")
make_layout(root)
D, E = os.path.join(root, "D"), os.path.join(root, "E")


def roots():
    return [Scan(D).run().root, Scan(E).run().root]


def rel(p):
    return os.path.relpath(p, root).replace(os.sep, "/")


def by_name(result, name, kind=None):
    return next(m for m in result.walk() if m.name == name and (kind is None or m.kind == kind))


# ======================================================================
print("folders: the biggest matches")
opts = dup.FolderOptions(min_folder=50_000)
result = dup.find_folder_matches(roots(), opts)
top = {m.name: m for m in result.matches}
check(set(top) == {"Photos", "Projects", "Website", "Recipes", "Fonts"}, f"the top rows: {sorted(top)}")
projects = top["Projects"]
check(projects.kind == "contained" and projects.folded >= 2 and projects.similarity > 0.99,
      "Projects: climbed from the matching folders inside it (Shop, Blog) - its parents are under 90 %")
check(not any(m.name in ("Shop", "Blog") for m in result.walk()), "...which are folded into it, not listed")
photos = top["Photos"]
check(photos.kind == "shared" and 0.5 < photos.similarity < 0.8 and
      sorted(k.name for k in photos.children) == ["2023 Italy", "Holiday 2019", "Wedding"],
      "Photos: the parents are only 59 % alike, so they group the three matches inside them")
italy = by_name(result, "2023 Italy")
check(italy.kind == "ignoring" and italy.similarity == 1.0, "a different Thumbs.db doesn't sink a match ('same, ignoring')")
check(by_name(result, "Wedding").kind == "contained", "all of one inside the other: 'contained'")
website = top["Website"]
check(len(website.members) == 3 and website.note.startswith("also:2:"),
      "three copies of Website are one row; two of them are also inside the Projects match")
check(sorted(rel(p) for p in website.paths) == ["D/Old PC/Website", "D/Projects/Website",
                                               "E/Backup/Projects/Website"], "...the three copies")
check(website.can_free < sum(m.size for m in website.members) - min(m.size for m in website.members),
      "what merging frees isn't counted twice (a copy inside the Projects match counts there)")
recipes = top["Recipes"]
check(recipes.kind == "inside" and rel(recipes.members[1].path) == "D/Documents/Recipes/backup/Recipes",
      "a copy inside itself: the outer folder first, the inner copy second")
fonts = top["Fonts"]
check(fonts.kind == "identical" and fonts.note == "same", "copies side by side in one folder: no climbing")
check(result.matches == sorted(result.matches, key=lambda m: (m.can_free, m.size), reverse=True),
      "biggest saving first")

check(not any(m.name == "pages" for m in result.walk()), "Website's sub-folders are folded into it (96 % alike)")
strict = dup.find_folder_matches(roots(), dup.FolderOptions(min_folder=50_000, climb=1.0))
pages = next((m for m in strict.walk() if m.name == "pages"), None)
check(pages is not None and pages.parent is not None and pages.parent.name == "Website",
      "climbing only at 100 %: they are listed, inside the Website row")
check(by_name(strict, "Projects").folded >= 2, "...while all of one inside the other still climbs (Projects)")
loose = dup.find_folder_matches(roots(), dup.FolderOptions(min_folder=50_000, group_parents=False))
check(not any(m.kind == "shared" for m in loose.walk()), "grouping by parents can be turned off")
small = dup.find_folder_matches(roots(), dup.FolderOptions(min_folder=10 * 1024 * 1024))
check(not small.matches, "folders smaller than 'Folders over' are left out")

print("folders: copies are never one inside the other")
nest = tempfile.mkdtemp(prefix="pyx-dup-nest-")
blobs = {n: random.Random(ord(n)).randbytes(200_000 + ord(n)) for n in "abcd"}
for n in "abcd":                       # CV holds only CVs; each Work holds CV's files AND a CVs folder
    for where in ("OneDrive/CV/CVs", "ow/-Backup/2019-10-27/Work", "ow/-Backup/2019-10-27/Work/CVs",
                  "ow/-Backup/Downloads/Work", "ow/-Backup/Downloads/Work/CVs"):
        os.makedirs(os.path.join(nest, where), exist_ok=True)
        with open(os.path.join(nest, where, n), "wb") as fh:
            fh.write(blobs[n])
nested_result = dup.find_folder_matches([Scan(nest).run().root], dup.FolderOptions(min_folder=100_000))


def one_in_other(m):
    return any(a != b and b.startswith(a + os.sep) for a in m.paths for b in m.paths)


check(nested_result.matches and not any(one_in_other(m) for m in nested_result.walk() if m.kind != "inside"),
      "no group of copies has one copy inside another (CV and CV/CVs with two Work folders)")
check(all(m.similarity >= 0.5 for m in nested_result.walk()),
      "...and no group is less alike, file by file, than it should be")
kinds = {(m.kind, tuple(sorted(os.path.relpath(p, nest) for p in m.paths))) for m in nested_result.walk()}
check(("identical", ("ow/-Backup/2019-10-27", "ow/-Backup/Downloads")) in kinds and
      ("identical", ("OneDrive/CV/CVs", "ow/-Backup/2019-10-27/Work/CVs", "ow/-Backup/Downloads/Work/CVs")) in kinds,
      f"the real copies are still found: {sorted(kinds)}")
check(MergePlan.read([os.path.join(nest, "OneDrive/CV"), os.path.join(nest, "OneDrive/CV/CVs")]).nested() == [(0, 1)],
      "a merge of nested copies is refused (B is inside A)")
cvs = MergePlan.read([os.path.join(nest, "OneDrive/CV"), os.path.join(nest, "ow/-Backup/Downloads/Work")])
check("nothing was done" in refused(lambda: cvs.plan(0, into=os.path.join(cvs.roots[1], "Together"), old=old), OSError),
      "...and so is copying into a folder that goes to the trash afterwards")

print("folders: only the outermost rows at the top")
lib = tempfile.mkdtemp(prefix="pyx-dup-lib-")
sides = ("documents/Calibre", "Downloads/Calibre Library")
seed = iter(range(1000))


def book(rel_folder, both=True, side=0):
    n = next(seed)                                               # (sizes of its own: matched by name and size)
    data = [random.Random(n * 2 + i).randbytes(60_000 + n * 2 + i) for i in range(2)]
    for s in (sides if both else sides[side:side + 1]):
        folder = os.path.join(lib, s, *rel_folder.split("/"))
        os.makedirs(folder, exist_ok=True)
        for name, blob in zip(("book.epub", "cover.jpg"), data):
            with open(os.path.join(folder, name), "wb") as fh:
                fh.write(blob)


for author in ("Lee Child", "Jim Butcher"):                     # whole authors match (the libraries don't)
    for title in ("One", "Two", "Three"):
        book(f"{author}/{title}")
for author in ("Brian Jacques", "Terry Goodkind"):              # books match; the authors only partly
    for title in ("Redwall", "Mossflower"):
        book(f"{author}/{title}")
    book(f"{author}/Only here", both=False, side=0)
    book(f"{author}/Only there", both=False, side=1)
book("Extra A", both=False, side=0)
book("Extra B", both=False, side=1)
lib_result = dup.find_folder_matches([Scan(lib).run().root], dup.FolderOptions(min_folder=100_000))
check([m.name for m in lib_result.matches] == ["Calibre"] and lib_result.matches[0].kind == "shared",
      f"one row at the top: the libraries ({[(m.kind, m.name) for m in lib_result.matches]})")
calibre = lib_result.matches[0]
inner = {k.name: k for k in calibre.children}
check(set(inner) == {"Lee Child", "Jim Butcher", "Brian Jacques", "Terry Goodkind"} and
      inner["Brian Jacques"].kind == "shared" and len(inner["Brian Jacques"].children) == 2,
      "a pair of authors that only partly match is a row inside it, with its matching books inside that "
      "(was: a second row at the top, Calibre/Brian Jacques)")
check(calibre.note == "shared:2:6:2", f"...and the libraries' row says so ({calibre.note})")
check(calibre.can_free == sum(k.can_free for k in calibre.children) and
      inner["Brian Jacques"].can_free == sum(k.can_free for k in inner["Brian Jacques"].children) > 0,
      "what merging frees adds up from below")

print("folders: content")
pair = tempfile.mkdtemp(prefix="pyx-dup-pair-")
for side in ("X", "Y"):
    for i in range(10):
        name = f"photo{i}.jpg" if not (side == "Y" and i == 0) else "renamed.jpg"
        os.makedirs(os.path.join(pair, side), exist_ok=True)
        with open(os.path.join(pair, side, name), "wb") as fh:
            fh.write(random.Random(i).randbytes(60000 + i))
pair_root = Scan(pair).run().root
by_names = dup.find_folder_matches([pair_root], dup.FolderOptions(min_folder=1000))
files = dup.find_duplicate_files([pair_root], dup.FileOptions(min_size=1, hidden=True, links_count=True))
content = {c.path: g.digest for g in files.groups for c in g.copies}
by_content = dup.find_folder_matches([pair_root], dup.FolderOptions(min_folder=1000, content=content))
check(by_names.matches[0].similarity < 1.0 and by_content.matches[0].similarity == 1.0 and
      by_content.matches[0].checked == "content", "by content, a renamed file still matches")
with open(os.path.join(pair, "Y", "photo3.jpg"), "r+b") as fh:          # same size, other bytes
    fh.seek(100)
    fh.write(b"changed!")
m = dup.find_folder_matches([Scan(pair).run().root], dup.FolderOptions(min_folder=1000)).matches[0]
before = m.similarity
dup.verify_match(m)
check(m.checked == "differs" and m.similarity < before, "Verify with checksums finds a file that only looks the same")

# ======================================================================
print("files: three passes")
seen = []
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=200_000), progress=lambda p: seen.append(p.stage))
groups = {tuple(sorted(rel(c.path) for c in g.copies)) for g in res.groups}
check(groups == {("D/Downloads/Setup.exe", "D/Installers/Setup (1).exe", "D/Installers/Setup.exe")},
      f"three copies of Setup.exe, whatever their names; same size but other bytes is not a match {groups}")
check(res.progress.candidates == 5 and res.progress.after_part == 3,
      "pass 1 keeps the five files of one size, pass 2 the three that start and end alike")
check(seen and seen[-1] == 4 and 2 in seen and 3 in seen, "progress through the passes")
mid = tempfile.mkdtemp(prefix="pyx-dup-mid-")
base = random.Random(3).randbytes(400_000)
for name, middle in (("a.bin", b"A"), ("b.bin", b"B")):
    with open(os.path.join(mid, name), "wb") as fh:
        fh.write(base[:200_000] + middle + base[200_001:])
res = dup.find_duplicate_files([Scan(mid).run().root], dup.FileOptions(min_size=1))
check(res.progress.after_part == 2 and not res.groups, "files alike at both ends but not in the middle: pass 3 tells")
os.link(os.path.join(D, "Downloads", "Setup.exe"), os.path.join(D, "Downloads", "Setup-link.exe"))
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=200_000))
g = res.groups[0]
links = [c for c in g.copies if c.link_of]
check(len(links) == 1 and g.wasted == 2 * 300000 and res.progress.links == 1,
      "a hard link to a copy is listed but frees nothing")
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=200_000, links_count=True))
check(res.groups[0].wasted == 3 * 300000, "...unless hard links count")
os.remove(os.path.join(D, "Downloads", "Setup-link.exe"))
many = tempfile.mkdtemp(prefix="pyx-dup-links-")
for name, middle in (("one.bin", b"A"), ("two.bin", b"A"), ("other.bin", b"B"), ("alone.bin", b"C")):
    with open(os.path.join(many, name), "wb") as fh:
        fh.write(base[:200_000] + middle + base[200_001:])
for n in range(300):
    for name in ("one", "two", "other", "alone"):
        os.link(os.path.join(many, name + ".bin"), os.path.join(many, f"{name}-{n:03}.bin"))
res = dup.find_duplicate_files([Scan(many).run().root], dup.FileOptions(min_size=1))
names = [c.name for c in res.groups[0].copies]
check(len(res.groups) == 1 and len(names) == 602 and all(name.startswith(("one", "two")) for name in names) and res.groups[0].wasted == 400_000 and
      res.progress.links == 1200, f"hundreds of hard links: with the files they are links of, and nowhere else ({len(names)})")
first = next(c for c in res.groups[0].copies if not c.link_of)
res.forget({first.path})
real = [c for c in res.groups[0].copies if not c.link_of]
check(len(real) == 2 and {c.link_of for c in res.groups[0].copies} == {"", *(c.path for c in real)}, "one of the two goes: a link of it is the file now, and the others are links of that")
shutil.rmtree(many)
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=200_000, skip_below=[os.path.join(D, "Installers")]))
check(not res.groups, "folders left out (the duplicate folders already listed)")
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=1, kind="image"))
check(res.groups and all(c.name.endswith((".jpg", ".png")) for g in res.groups for c in g.copies), "only one type")
real_state = dup.cloud.state_from_stat
dup.cloud.state_from_stat = lambda st: dup.cloud.ONLINE if st.st_size == 300000 else dup.cloud.NONE
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=200_000))
check(not res.groups and res.progress.skipped_cloud == 5, "cloud-only files are never read (it would download them)")
dup.cloud.state_from_stat = real_state
hidden = os.path.join(D, "Downloads", ".hidden-setup.exe")
shutil.copy(os.path.join(D, "Downloads", "Setup.exe"), hidden)
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=200_000))
check(all(c.path != hidden for g in res.groups for c in g.copies), "hidden files are left out...")
res = dup.find_duplicate_files(roots(), dup.FileOptions(min_size=200_000, hidden=True))
check(any(c.path == hidden for g in res.groups for c in g.copies), "...unless asked for")
os.remove(hidden)
g = dup.FileGroup(10, b"x", [dup.FileCopy("/a/long/path/f", "/a/long/path", "f", 10, 300.0),
                             dup.FileCopy("/b/f", "/b", "f", 10, 100.0), dup.FileCopy("/c/x/f", "/c/x", "f", 10, 200.0)])
check(dup.keep_one(g, "oldest").path == "/b/f" and dup.keep_one(g, "newest").path == "/a/long/path/f" and
      dup.keep_one(g, "shortest").path == "/b/f" and dup.keep_one(g, "first").path == "/a/long/path/f",
      "which copy to keep: oldest, newest, shortest path, first found")
check(dup.keep_one(g, "oldest", prefer=["/c"]).path == "/c/x/f", "...a copy in an 'always keep' folder first")

# ======================================================================
print("merging copies of a folder")
copies = [os.path.join(D, "Old PC", "Website"), os.path.join(D, "Projects", "Website"),
          os.path.join(E, "Backup", "Projects", "Website")]
plan = MergePlan.read(copies)
plan.check_contents(full=True)
files = {e.rel.replace(os.sep, "/"): e for e in plan.files()}
check(plan.count == 3 and "drafts/ideas.md" in files and files["drafts/ideas.md"].present == [0],
      "the copies side by side: each file and which copies have it")
app = files["js/app.js"]
check(len({v.digest for v in app.versions}) == 2, "app.js: A and B the same, C different (by checksum)")
with open(app.versions[0].path, "r+b") as fh:                                  # A's: other bytes, the newest
    fh.write(b"edited in A")
os.utime(app.versions[0].path, (time.time() + 100, time.time() + 100))
with open(app.versions[2].path, "ab") as fh:                                   # C's is the largest
    fh.write(b"x" * 5000)
plan = MergePlan.read(copies)
plan.check_contents(full=True)
files = {e.rel.replace(os.sep, "/"): e for e in plan.files()}
app = files["js/app.js"]
t = 1                                                     # merge into B
check(plan.decide(app, t, "newest").keep == [0] and "Replace B's version with A's (newest)" == plan.decide(app, t, "newest").result,
      "the newest version wins (B's version is replaced with A's)")
check(plan.decide(app, t, "largest").keep == [2], "...or the largest")
check(plan.decide(app, t, "target").keep == [1], "...or the kept copy's")
check(sorted(plan.decide(app, t, "all").keep) == [0, 1, 2], "...or all of them, renamed")
waiting = plan.decide(app, t, "manual")
check(waiting.waiting and waiting.keep == [], "...or the one you click: it waits")
check(plan.decide(app, t, "manual", {app.rel: [2]}).keep == [2] and plan.decide(app, t, "newest", {app.rel: [2]}).own,
      "a pick overrules the rule")
both = plan.decide(app, t, "newest", {app.rel: [1, 2]})
check(both.keep == [1, 2] and "also keep C's as app (C).js" in both.result, "two versions kept: the second is renamed 'app (C).js'")
check(plan.extra_name(app, 2, "date").startswith("app (") and plan.extra_name(app, 2, "folder").startswith(
    os.path.join("Other versions", "C")), "...or by date, or in 'Other versions'")
ideas = files["drafts/ideas.md"]
check(plan.decide(ideas, t).kind == "copy" and plan.decide(ideas, t).keep == [0], "only in A: copied in from A")
drafts = next(e for e in plan.top.walk() if e.name == "drafts")
check(plan.decide(ideas, t, picks={drafts.rel: []}).kind == "out", "leaving a folder out leaves out what is in it")
same = files["pages/about.html"]
check(plan.decide(same, t).kind == "same", "the same everywhere: already there")
todo = plan.plan(t, "newest", old=old)
steps = steps_of(todo)
check(steps[-2:] == [(DELETE, copies[0], ""), (DELETE, copies[2], "")] and
      (OVERWRITE, app.versions[0].path, app.versions[1].path) in steps and
      (NEW, ideas.versions[0].path, os.path.join(copies[1], "drafts", "ideas.md")) in steps,
      f"the plan: copies first, the other copies of the folder to the trash last {steps}")
check([(f.rel, f.dst) for f in todo.files() if f.action == "mkdir"] == [("drafts", os.path.join(copies[1], "drafts"))],
      "...a folder B doesn't have is made for what goes into it, and no other")
extras = [f.rel for f in plan.plan(t, "all", "folder", old=old).files() if f.dst]
check(os.path.join("js", "Other versions", "C") in extras and os.path.join("js", "Other versions", "C", "app.js") in extras,
      f"...every version kept, in folders for them {extras}")
cov = plan.coverage()
check(len(cov) == 3 and all(0 < c <= 1 for c in cov) and plan.suggested() in (1, 2),
      "each copy's share of everything; the most complete one is suggested")

print("carrying it out (forced, on copies of its own)")
work = tempfile.mkdtemp(prefix="pyx-dup-merge-")
mine = []
for i, c in enumerate(copies):
    target = os.path.join(work, f"copy{i}")
    shutil.copytree(c, target)
    mine.append(target)
p2 = MergePlan.read(mine)
p2.check_contents(full=True)
check("switched off" in refused(lambda: carry_out(p2.plan(1, old=old), force=False)) and not trashed and os.path.exists(mine[0]),
      "the test build refuses to merge")


def again():
    """The copies as they were, compared anew."""
    for i, c in enumerate(copies):
        shutil.rmtree(mine[i], ignore_errors=True)
        shutil.copytree(c, mine[i])
    plan = MergePlan.read(mine)
    plan.check_contents(full=True)
    return plan


def merge(plan):
    return carry_out(plan.plan(1, "newest", old=old))


p2 = again()
changed = os.path.join(mine[2], "js", "app.js")
with open(changed, "ab") as fh:
    fh.write(b"one more line")
t = merge(p2)
check(trashed[-1:] == [mine[0]] and os.path.exists(changed) and t.failed == 1 and
      "was changed in the meantime" in next(f.error for f in t.files if f.src == mine[2]),
      "a copy that was changed since it was compared doesn't go to the trash")
p2 = again()
os.remove(os.path.join(mine[0], "drafts", "ideas.md"))
t = merge(p2)
check(t.failed == 1 and not [p for p in trashed if p in mine] and
      all(f.state == tm.SKIPPED for f in t.files if f.action == "remove"), "a copy that fails: no folder goes to the trash")
p2 = again()
t = merge(p2)
merged_app = hashing.full_hash(os.path.join(mine[1], "js", "app.js"))
check(t.ok and os.path.exists(os.path.join(mine[1], "drafts", "ideas.md")) and
      merged_app == hashing.full_hash(os.path.join(copies[0], "js", "app.js")) and
      trashed == [os.path.join(mine[1], "js", "app.js"), mine[0], mine[2]] and
      not os.path.exists(mine[0]) and not os.path.exists(mine[2]),
      f"merged: what B lacked is copied in, A's newer app.js replaces B's, A and C go to the trash {t.message} {trashed}")
check({f.state for f in t.files} == {tm.VERIFIED, tm.REMOVED}, "every copy is verified, like any copy made in the app")
p2 = again()
new = os.path.join(work, "Together")
t = carry_out(p2.plan(1, "newest", into=new, old=old))
check(t.ok and trashed == mine and os.path.exists(os.path.join(new, "js", "app.js")),
      f"merged into a new folder: all the copies go to the trash {t.message} {[f.error for f in t.files if f.error]}")
extra = [os.path.join(work, n) for n in ("one.txt", "two.txt")]
for path in extra:
    with open(path, "w") as fh:
        fh.write("the same")
twins = [dup.FileCopy(path, work, os.path.basename(path), 8, os.path.getmtime(path)) for path in extra]
with open(extra[1], "w") as fh:
    fh.write("not any more")
t = carry_out(dup.trash_plan(old, twins))
check(trashed == extra[:1] and os.path.exists(extra[1]), "duplicate files to the trash: not one that was changed since")
check(refused(lambda: carry_out(dup.trash_plan(old, twins), force=False)) and refused(lambda: dup.execute_hard_links([("a", "b")])) and
      dup.CHANGES_ENABLED is False, "trashing and hard links are refused too: changes are off in this build")

print("comparing without reading everything; checksums find renamed and moved files")
cmp_root = tempfile.mkdtemp(prefix="pyx-dup-cmp-")
T, S, S2 = (os.path.join(cmp_root, n) for n in ("Kept", "Other", "Third"))
rng = random.Random(11)


def put(folder, rel_path, data, when=1_700_000_000):
    path = os.path.join(folder, *rel_path.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    os.utime(path, (when, when))
    return path


same, redated, report, logo, unique = (rng.randbytes(n) for n in (70_001, 300_002, 90_003, 40_004, 55_005))
edited_a, edited_b = rng.randbytes(200_006), rng.randbytes(200_006)
put(T, "same.txt", same)
put(S, "same.txt", same)                                                 # same size, same date
put(T, "redated.bin", redated)
put(S, "redated.bin", redated, when=1_700_090_000)                       # same bytes, another date
put(T, "edited.bin", edited_a)
put(S, "edited.bin", edited_b, when=1_700_090_000)                       # same size, other bytes
put(T, "report-final.pdf", report)
put(S, "report.pdf", report)                                             # renamed
put(T, "img/logo.png", logo)
put(S, "assets/logo.png", logo)                                          # moved
put(S, "unique.bin", unique)                                             # a size nothing else has
twin = rng.randbytes(33_007)
put(S, "x-one.dat", twin)
put(S2, "x-two.dat", twin)                                               # in two copies, not in the kept one
read_sample, read_full = [], []
real_partial, real_full = hashing.partial_hash, hashing.full_hash


def counting_partial(path, size):
    read_sample.append(os.path.basename(path))
    return real_partial(path, size)


def counting_full(path, *a, **k):
    read_full.append(os.path.basename(path))
    return real_full(path, *a, **k)


hashing.partial_hash, hashing.full_hash = counting_partial, counting_full
hashing.forget_checksums()
cp = MergePlan.read([T, S, S2])
cp.check_contents()
cf = {e.rel.replace(os.sep, "/"): e for e in cp.files()}
check(sorted(set(read_sample)) == ["edited.bin", "redated.bin"] and not read_full,
      "the quick check reads only a 64 KB sample, only of files whose dates differ")
check(cp.decide(cf["same.txt"], 0).kind == "same" and cp.decide(cf["redated.bin"], 0).kind == "same" and
      cp.decide(cf["edited.bin"], 0).kind == "diff", "same size and date: the same; the sample tells an edited file")
check(cp.level == "quick" and cp.assumed_same() == 2 and cp.decide(cf["report.pdf"], 0).kind == "copy",
      "...taken as the same without checksums; a renamed file isn't known yet")
check(cf["same.txt"].comparison() == ("probably identical (same size and date)", False) and
      cf["redated.bin"].comparison() == ("probably identical (start and end match)", False) and
      cf["edited.bin"].comparison() == ("different (start or end)", True),
      "each file says how it was compared, and whether that is sure")
read_sample.clear()
cp.check_contents(full=True)
check("unique.bin" not in read_sample + read_full, "the full check never reads a file of a size nothing else has")
check({"same.txt", "redated.bin", "report.pdf", "report-final.pdf", "logo.png"} <= set(read_full),
      "...and checksums every file in more than one copy, and every file with a twin of its size")
d = cp.decide(cf["report.pdf"], 0)
check(d.kind == "moved" and d.keep == [] and "as report-final.pdf (renamed)" in d.result,
      f"a renamed file is found: not copied in again ({d.result})")
d = cp.decide(cf["assets/logo.png"], 0)
check(d.kind == "moved" and "(moved)" in d.result, f"a moved file too ({d.result})")
one, two = cp.decide(cf["x-one.dat"], 0), cp.decide(cf["x-two.dat"], 0)
check(sorted([one.kind, two.kind]) == ["copy", "moved"] and "which is copied in" in (one.result + two.result),
      "the same file in two other copies under two names: copied in once")
copied = [os.path.basename(src) for kind, src, _dst in steps_of(cp.plan(0)) if kind == NEW]
check("report.pdf" not in copied and "logo.png" not in copied and len({"x-one.dat", "x-two.dat"} & set(copied)) == 1
      and "unique.bin" in copied, f"the steps copy in only what the kept copy really lacks {copied}")
check(cp.decide(cf["report.pdf"], 0, picks={cf["report.pdf"].rel: [1]}).kind == "copy",
      "a renamed file can still be copied in, if you tick it")
check(cp.level == "full" and cp.moved(0) == 3 and cp.assumed_same() == 0, "checked by checksum: nothing assumed")
check(cf["same.txt"].comparison() == ("identical (checksum)", True) and cf["edited.bin"].comparison()[1],
      "...and every file in more than one copy is sure")
three = tempfile.mkdtemp(prefix="pyx-dup-three-")
body = rng.randbytes(120_000)
put(os.path.join(three, "A"), "doc.bin", body)
put(os.path.join(three, "B"), "doc.bin", body, when=1_700_000_500)
put(os.path.join(three, "C"), "doc.bin", body + b"more")
tp = MergePlan.read([os.path.join(three, n) for n in "ABC"])
tp.check_contents(full=True)
doc = next(tp.files())
ids = doc.content_ids()
check(ids[0] == ids[1] != ids[2] and doc.comparison() == ("different (checksum)", True),
      "two copies the same size and one bigger: the two are checksummed, and found the same")
read_full.clear()
again = MergePlan.read([T, S, S2])
again.check_contents(full=True)
check(not read_full, "checksums are remembered: the same files aren't read again")
hashing.partial_hash, hashing.full_hash = real_partial, real_full

# ======================================================================
print("in the interface")
from PySide6.QtCore import QModelIndex, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

app_qt = QApplication.instance() or QApplication(sys.argv)
from explorer.app import build_context  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.duplicates.changes import ChangesDialog  # noqa: E402

ctx = build_context(app_qt)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 800)
main.show()
ctx.settings.set("duplicates.min_folder_mb", 0)
ctx.settings.set("duplicates.files_min_mb", 0)
told = []
dialogs.info = lambda parent, title, message: told.append((title, message))
dialogs.confirm = lambda *a, **k: True                       # (it must not even ask: changes are off)


def spin(cond=lambda: False, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app_qt.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app_qt.processEvents()
    return cond()


def titles_over_numbers(view):
    """Is each column's title at the edge its text is at?"""
    model, role = view.model(), Qt.ItemDataRole.TextAlignmentRole
    at_right = [[bool(int(getattr(value, "value", value) or 0) & Qt.AlignmentFlag.AlignRight.value) for value in values] for values in
                ([model.headerData(c, Qt.Orientation.Horizontal, role) for c in range(model.columnCount())],
                 [model.index(0, c).data(role) for c in range(model.columnCount())])]
    return at_right[0] == at_right[1] and any(at_right[0])


untouched = snapshot(root)
ctx.commands.open_duplicates([D, E])
check(spin(lambda: ctx.utilities.windows and ctx.utilities.windows[-1].tab is not None),
      "Duplicates opens in a window of its own (the default)")
window = ctx.utilities.windows[-1]
tab = window.tab
window.resize(1400, 900)
check(spin(lambda: tab.folder_result is not None, 30), "it reads the places and finds the matching folders")
tree = tab.folders.tree
texts = {tree.topLevelItem(i).text(1): tree.topLevelItem(i) for i in range(tree.topLevelItemCount())}
check(set(texts) == {"Photos", "Projects", "Website", "Recipes", "Fonts"}, f"one row per match: {sorted(texts)}")
check(titles_over_numbers(tree), "the titles of sizes and numbers are above them, at the right")
from explorer.ui.duplicates.folders_page import NOTE_ROLE  # noqa: E402

notes = {k: v.data(2, NOTE_ROLE) for k, v in texts.items()}
check("Includes" in notes["Projects"] and "also part of the “Projects” match" in notes["Website"] and
      "same folder" in notes["Fonts"] and "Remove the nested copy" in notes["Recipes"],
      "each row says why it is where it is (climbed, also inside another, side by side, inside itself)")
website_rows = [texts["Website"].child(i).text(1) for i in range(texts["Website"].childCount())]
check(website_rows[:3] == ["A", "B", "C"] and texts["Photos"].childCount() == 3,
      "three copies are listed under their row (A, B, C); the shared parents hold their matches")
check("merging could free" in tab.folders.summary.text(), f"the summary: {tab.folders.summary.text()}")

tab.open_match(texts["Website"].data(0, Qt.ItemDataRole.UserRole + 1))
merge = tab.merge
check(spin(lambda: merge.plan is not None and merge.plan.checked, 20) and tab.stack.currentIndex() == 1,
      "a click opens the Merge page, which reads the copies and checks their contents")
check(len(merge.cards) == 3 and merge.cards[merge.target]["keep"].text() == "Merging into this copy",
      "a card per copy; the suggested one is kept")
model = merge.model


def find(name, parent=QModelIndex()):
    for r in range(model.rowCount(parent)):
        idx = model.index(r, 0, parent)
        e = model.entry(idx)
        if e.name == name:
            return idx
        hit = find(name, idx)
        if hit is not None:
            return hit
    return None


merge.filters.chosen.emit("all")
check(merge.view_filter == "all" and find("about.html") is not None, "Show: All lists every file")
merge.filters.chosen.emit("changes")
check(find("about.html") is None and find("app.js") is not None, "Show: Changes hides what is the same")
merge.set_target(1)
idx = find("app.js")
e = model.entry(idx)
newest = merge.decision(e).keep
check(newest == [0], "app.js: A's version is kept (the newest)")
merge._clicked(model.index(idx.row(), 3, idx.parent()))
check(merge.decision(model.entry(find("app.js"))).keep == [2] and "Replace B's version with C's" in
      merge.decision(model.entry(find("app.js"))).result, "a click on C's version keeps that one instead")
cell = model.index(find("app.js").row(), 3, find("app.js").parent()).data(Qt.ItemDataRole.UserRole + 1)
check(cell[1], "...and its cell is outlined as kept")
merge.open_panel(model.entry(find("app.js")))
panel = merge.panel
check(panel.isVisible() and [r[0].isChecked() for r in panel.rows] == [False, False, True],
      "a click on a name opens the panel: a tick box per copy")
centre, middle = panel.geometry().center(), merge.rect().center()
check(abs(centre.x() - middle.x()) <= 2 and abs(centre.y() - middle.y()) <= 2, "it opens in the middle of the page")
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QFrame, QHeaderView  # noqa: E402

title = panel.findChild(QFrame, "MergePanelTitle")
start = panel.pos()
QTest.mousePress(title, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(30, 10))
QTest.mouseMove(title, QPoint(30 - 120, 10 + 40))
QTest.mouseRelease(title, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(30 - 120, 10 + 40))
check(panel.pos() == start + QPoint(-120, 40), f"drag its title to move it ({start} -> {panel.pos()})")
moved_to = panel.pos()
merge.open_panel(model.entry(find("app.js")))
check(panel.pos() == moved_to, "...and it stays there for the next file")
th = merge.table.header()
check(all(th.sectionResizeMode(i) == QHeaderView.ResizeMode.Interactive for i in range(th.count())) and
      th.isFirstSectionMovable(), "every column of the table can be resized (Result too), and Name can be moved")
panel.rows[0][0].click()
check(sorted(merge.decision(model.entry(find("app.js"))).keep) == [0, 2], "ticking a second version keeps both")
check(panel.reset.isEnabled(), "...and Back to the rule is there")
panel.reset.click()
check(merge.decision(model.entry(find("app.js"))).keep == [0] and not panel.reset.isEnabled(), "Back to the rule")
merge.rule.setCurrentIndex(merge.rule.findData("manual"))
merge._rule_changed()
check(not merge.merge_btn.isEnabled() and "Choose" in merge.merge_btn.text(), "the one I click: Merge waits for picks")
merge.rule.setCurrentIndex(merge.rule.findData("newest"))
merge._rule_changed()
on = merge.treemap.isVisible()
merge.map_btn.click()
check(merge.treemap.isVisible() != on, "the treemap can be hidden (and shown again)")
merge.map_btn.click()
spin(timeout=0.2)
merge.treemap.repaint()
check(any(b.item is not None and not b.folder for b in merge.treemap._blocks), "the treemap shows the merged folder")
ctx.theme.apply("light")
spin(timeout=0.2)
check(merge.colours["copy"] == ctx.theme.palette["accent"], "its colours are the theme's (they follow a change)")
ctx.theme.apply("dark")
spin(timeout=0.2)
check(merge.colours["copy"] == ctx.theme.palette["accent"], "...back to the dark theme")


def shown_plan(ask):
    """The plan that is shown after ``ask()``: (its dialog, {name or whole path: what is said of it})."""
    ask()
    dialog = next(d for d in tab.findChildren(ChangesDialog) if d.isVisible())
    check(spin(lambda: dialog.plan is not None or "Working" not in dialog.bar.summary.text(), 10), "(the plan is worked out)")
    said = {}

    def walk(parent=QModelIndex()):
        for r in range(dialog.view.model.rowCount(parent)):
            at = dialog.view.model.index(r, 0, parent)
            said[at.data()] = at.siblingAtColumn(2).data()
            walk(at)
    walk()
    return dialog, said


def closed(dialog):
    dialog.reject()
    dialog.deleteLater()
    app_qt.sendPostedEvents(None, 52)                          # (deleted now: the next one is found by its class)


asked, said = shown_plan(merge.merge_btn.click)
kept_at, others = merge.plan.roots[merge.target], [r for i, r in enumerate(merge.plan.roots) if i != merge.target]
check(f"Into {kept_at}" in said and all("with all that is in it" in said[r] for r in others) and
      any(words.startswith("+ New: from ") for words in said.values()), f"Merge shows what it will do, file by file {said}")
check(asked.view.counts[DELETE] == len(others) and "assumed identical" in asked.note.text(),
      "...the other copies to the trash, and what isn't sure yet")
check(not asked.bar.button.isEnabled() and "test build" in asked.bar.summary.text(), "...but it can't be run in this build")
closed(asked)
check(snapshot(root) == untouched, "...and nothing has changed")
merge.back.emit()
check(tab.stack.currentIndex() == 0, "Cancel goes back to the list")

hashing.forget_checksums()
cmp_plain = snapshot(cmp_root)
tab.merge.open(None, [T, S, S2], "Kept ×3")
tab.stack.setCurrentIndex(1)
check(spin(lambda: merge.plan is not None and merge.plan.level == "quick" and merge._check_token is None),
      "opened: compared by size and date at once")
merge.set_target(0)
check(merge.checksum_btn.isEnabled() and "assumed identical" in merge.compared.text(),
      f"it says how the files were compared, and offers checksums ({merge.compared.text()})")
asked, said = shown_plan(merge.merge_btn.click)
verify = next(b for b in asked.findChildren(QPushButton) if b.text() == "Verify with checksums")
check("verified with checksums before anything is merged" in asked.note.text(), "Merge says that it checksums first")
verify.click()
asked.deleteLater()
app_qt.sendPostedEvents(None, 52)
check(spin(lambda: merge.plan.level == "full" and merge._check_token is None, 20), "...does so")
asked, said = shown_plan(lambda: spin(lambda: any(d.isVisible() for d in tab.findChildren(ChangesDialog)), 5))
check(asked.note.isHidden() and not [b for b in asked.findChildren(QPushButton) if b.text() == "Verify with checksums"],
      "...and shows the plan again, sure this time")
closed(asked)
check(merge.compared.text().startswith("✓") and "3 renamed or moved" in merge.compared.text() and
      not merge.checksum_btn.isEnabled(), f"...done: {merge.compared.text()}")
result_text = merge.check_result.text()
check(merge.check_result.isVisible() and "Verified with checksums" in result_text and "⚑ 3 results changed" in result_text and
      "Of the 3 files that are in more than one copy, 2 are identical and 1 is different" in result_text and
      "renamed or moved" in result_text and merge.show_changed.isVisible(),
      f"it says what it found, and what it changed from the quick comparison: {result_text}")
merge.show_changed.click()
check(merge.view_filter == "changed" and find("report.pdf") is not None and find("same.txt") is None and
      not any(b.isChecked() for b in merge.filters.buttons.values()), "Show them: only what the checksum changed")
idx = find("report.pdf")
compared_col = merge.plan.count + 1
check(model.index(idx.row(), compared_col, idx.parent()).data().startswith("⚑"),
      "...each marked ⚑ in the Compared column")
merge.filters.chosen.emit("moved")
check(merge.filters.buttons["moved"].text() == "Renamed or moved 3" and find("report.pdf") is not None and
      find("same.txt") is None, "Show: Renamed or moved")
merge.open_panel(model.entry(find("report.pdf")))
check(not merge.panel.include.isChecked(), "its panel: not included (it is there already)")
merge.panel.include.click()
check(merge.decision(model.entry(find("report.pdf")) if find("report.pdf") else
                     next(e for e in merge.plan.files() if e.name == "report.pdf")).kind == "copy",
      "tick it to copy it in anyway")
check(snapshot(cmp_root) == cmp_plain, "comparing changed nothing")
from explorer.core.formatting import human_size  # noqa: E402

check(merge.size_texts(next(e for e in merge.plan.files() if e.name == "edited.bin"))[0] == human_size(200_006),
      "sizes are rounded when that tells them apart (or they are the same)...")
tie = tempfile.mkdtemp(prefix="pyx-dup-tie-")
put(os.path.join(tie, "A"), "clip.mov", rng.randbytes(2_730_000))
put(os.path.join(tie, "B"), "clip.mov", rng.randbytes(2_730_000), when=1_700_000_100)
put(os.path.join(tie, "A"), "film.mov", rng.randbytes(2_730_000))
put(os.path.join(tie, "B"), "film.mov", rng.randbytes(2_730_017), when=1_700_000_100)
tab.merge.open(None, [os.path.join(tie, "A"), os.path.join(tie, "B")], "tie")
check(spin(lambda: merge.plan is not None and merge.plan.checked and merge._check_token is None), "(a pair of copies)")
film = next(e for e in merge.plan.files() if e.name == "film.mov")
clip = next(e for e in merge.plan.files() if e.name == "clip.mov")
check(merge.size_texts(film) == {0: "2,730,000 B", 1: "2,730,017 B"} and merge.size_texts(clip)[0] == human_size(2_730_000),
      "...and to the byte when rounding would make two sizes look the same (2.6 MB both)")
merge.open_panel(clip)
texts = [r[2].text() for r in merge.panel.rows]
check(not any("largest" in t for t in texts) and "2,730,000 bytes" in texts[0] and "newest" in texts[1].splitlines()[-1],
      f"the panel: exact sizes, and 'largest' only when one is: {texts}")
merge.open_panel(film)
check("largest" in merge.panel.rows[1][2].text() and merge.panel.how.text().startswith("How it was compared: different"),
      "...and says how the file was compared")
merge.back.emit()

cvs = tempfile.mkdtemp(prefix="pyx-dup-cv-")
A_cv, B_cv = os.path.join(cvs, "CV"), os.path.join(cvs, "CVs")
for folder in (A_cv, B_cv):
    put(folder, "cv.pdf", b"c" * 90_000)
    put(folder, "letter.docx", b"l" * 40_000)
put(A_cv, "old/notes.txt", b"n" * 20_000)
put(B_cv, "Templates/one.dotx", b"1" * 30_000)
put(B_cv, "Templates/two.dotx", b"2" * 31_000)
put(B_cv, "extra.txt", b"x" * 25_000)
put(A_cv, "mine.txt", b"a" * 5_000, 1_700_100_000)                     # differs: A's is newer, and kept
put(B_cv, "mine.txt", b"b" * 5_000)
put(A_cv, "theirs.txt", b"a" * 6_000)                                  # differs: B's is newer
put(B_cv, "theirs.txt", b"b" * 6_000, 1_700_100_000)
tab.merge.open(None, [A_cv, B_cv], "CV")
tab.stack.setCurrentIndex(1)
check(spin(lambda: merge.plan is not None and merge.plan.checked and merge._check_token is None), "(CV and CVs)")
merge.set_target(0)
merge.treemap.resize(800, 300)
merge.treemap.repaint()
blocks = {b.item.name: b for b in merge.treemap._blocks if b.item is not None}
check(merge.map_title.text().startswith("A (CV) after merging"), f"the treemap says what it shows: {merge.map_title.text()}")
check({"cv.pdf", "letter.docx", "old", "Templates", "one.dotx", "two.dotx", "extra.txt"} <= set(blocks) and
      merge.folder_title(blocks["Templates"].item) == "Templates (new, from B)" and
      merge.folder_title(blocks["old"].item) == "old",
      "it shows CV after merging: B's Templates folder is new in it (and says so)")
check(merge.result_size(merge.plan.top) == 90_000 + 40_000 + 20_000 + 30_000 + 31_000 + 25_000 + 5_000 + 6_000,
      "...each file once, as big as the version kept")
extra = next(e for e in merge.plan.files() if e.name == "extra.txt")
merge.pick(extra, [])
merge.treemap.repaint()
check(not any(b.item is extra for b in merge.treemap._blocks), "a file left out isn't in it")
merge.set_target(1)
merge.treemap.repaint()
names = {b.item.name: b for b in merge.treemap._blocks if b.item is not None}
check(merge.map_title.text().startswith("B (CVs) after merging") and
      merge.folder_title(names["old"].item) == "old (new, from A)",
      "merging into B: the title names B's folder, and A's 'old' is the new one")

print("browsing the result")
merge.set_target(0)
merge.unpick(extra)
merge.views.setCurrentIndex(1)
check(spin(lambda: merge.preview_tab is not None and not merge.preview_tab._loading, 10),
      "Browse the result: a folder tab inside the merge view")
preview = merge.preview_tab


def shown():
    model = preview.qmodel
    return {model.entry(model.index(r, 0)).name: model.entry(model.index(r, 0)) for r in range(model.rowCount())}


check(spin(lambda: set(shown()) == {"old", "Templates", "cv.pdf", "letter.docx", "extra.txt", "mine.txt", "theirs.txt"}),
      f"it lists the merged folder: CV's files and folders, and what comes in from CVs {sorted(shown())}")
pal = merge.colours
inks = {name: (e.extra or {}).get("ink", "") for name, e in shown().items()}
check(inks["Templates"] == pal["accent"] and inks["extra.txt"] == pal["accent"] and not inks["cv.pdf"] and
      not inks["old"], "names are coloured by what happens: new and copied in, in the theme's accent")
words = {name: (e.extra or {}).get("status_text", "") for name, e in shown().items()}
check(inks["theirs.txt"] == inks["mine.txt"] == pal["warn"] and words["theirs.txt"] == "B's version, replacing A's" and
      words["mine.txt"] == "A's version kept (B's differs)",
      f"...files that differ in the copies too, even when the version kept is the one already there {words}")
names = [preview.qmodel.entry(preview.qmodel.index(r, 0)).name for r in range(preview.qmodel.rowCount())]
cell = preview.qmodel.cell(preview.qmodel.index(names.index("Templates"), 0))
check(cell[3].name() == pal["accent"], "...and the views draw them so")
preview.navigate(shown()["Templates"].path)
check(spin(lambda: set(shown()) == {"one.dotx", "two.dotx"} and not preview._loading), "open a folder: its files")
fs = ctx.vfs.resolve(preview.path)
with fs.open_read(shown()["one.dotx"].path) as fh:
    check(fh.read() == b"1" * 30_000, "a file opens as the version that would be kept (B's)")
try:
    fs.remove_file(shown()["one.dotx"].path)
    check(False, "read-only")
except PermissionError:
    check(os.path.exists(os.path.join(B_cv, "Templates", "one.dotx")), "nothing in it can be changed")
preview.navigate(merge._preview_uri)
spin(lambda: "extra.txt" in shown())
merge.pick(next(e for e in merge.plan.files() if e.name == "extra.txt"), [])
check(spin(lambda: "extra.txt" not in shown()), "it follows the plan: a file left out is gone from it")
merge.set_target(1)
check(spin(lambda: preview.breadcrumb.crumbs[0][0] == "CVs (B)"),
      f"its address bar names the folder merged into, at once when that changes ({preview.breadcrumb.crumbs})")
merge.set_target(0)
preview.navigate(merge._preview_uri + "Templates")
spin(lambda: not preview._loading)
merge.open(None, [T, S], "Kept")
check(spin(lambda: merge.plan is not None and merge.plan.checked and merge._check_token is None and
           preview.path == merge._preview_uri and preview.breadcrumb.crumbs[0][0] ==
           f"{os.path.basename(merge.plan.roots[merge.target])} ({LETTERS[merge.target]})"),
      f"another match: the preview starts at its top, under its name ({preview.path}, {preview.breadcrumb.crumbs})")
merge.views.setCurrentIndex(0)

print("sorting by a click on a header")
from explorer.ui.columns import sort_key  # noqa: E402

check(sorted(["2 GB", "900 KB", "1.2 MB", "10 B"], key=sort_key) == ["10 B", "900 KB", "1.2 MB", "2 GB"] and
      sorted(["file 10", "file 9", ""], key=sort_key) == ["file 9", "file 10", ""] and
      sorted(["98.9 %", "100 %", "12.5 %"], key=sort_key) == ["12.5 %", "98.9 %", "100 %"] and
      sorted(["1,286 of 1,840", "96 of 96"], key=sort_key) == ["96 of 96", "1,286 of 1,840"],
      "a cell sorts by what it means: sizes, names with numbers, percentages, counts; empty last")
merge.back.emit()
tree = tab.folders.tree
header = tree.header()


def top_texts(col):
    return [tree.topLevelItem(i).text(col) for i in range(tree.topLevelItemCount())]


header.sectionClicked.emit(1)                                         # Folder
check(top_texts(1) == sorted(top_texts(1), key=lambda t: t.casefold()) and
      header.sortIndicatorSection() == 1 and header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder,
      f"a click on Folder sorts the matches by name {top_texts(1)}")
header.sectionClicked.emit(1)
check(top_texts(1) == sorted(top_texts(1), key=lambda t: t.casefold(), reverse=True), "again: the other way")
header.sectionClicked.emit(5)                                         # Size
sizes = [tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole + 1).size for i in range(tree.topLevelItemCount())]
check(sizes == sorted(sizes), f"Size sorts by bytes, not by its text ({top_texts(5)})")
check(ctx.settings.get("lists.duplicates.folders")["sort"] == ["size", 0], "the sort is remembered")
tab._show_folders()
check(spin(lambda: [tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole + 1).size
                    for i in range(tree.topLevelItemCount())] == sorted(sizes)), "...and kept when the list fills again")
website_item = next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount()) if tree.topLevelItem(i).text(1) == "Website")
check(website_item.isExpanded() and [website_item.child(i).text(1) for i in range(3)] == ["A", "B", "C"],
      "open rows stay open; a match's copies stay A, B, C under it")
header.sectionClicked.emit(6)                                         # (back to biggest saving first)
header.sectionClicked.emit(6)
tab.open_match(by_name(tab.folder_result, "Website"))
check(spin(lambda: merge.plan is not None and merge.plan.checked and merge._check_token is None), "(Website again)")
merge.filters.chosen.emit("all")
mh = merge.table.header()
mh.sectionClicked.emit(0)
mh.sectionClicked.emit(0)
names = [model.entry(model.index(r, 0)).name for r in range(model.rowCount())]
check(names == sorted(names, key=lambda n: n.casefold(), reverse=True), f"the merge table sorts too (Name, Z to A) {names}")
merge.back.emit()

nested = os.path.join(D, "Documents", "Recipes", "backup", "Recipes")
asked, said = shown_plan(lambda: tab.remove_inner(by_name(tab.folder_result, "Recipes")))
check(said == {nested: "✕ Delete: with all that is in it"} and not asked.bar.button.isEnabled() and os.path.isdir(nested),
      f"Remove the inner copy: shown, not done {said}")
closed(asked)

tab.tabs.setCurrentIndex(1)
check(spin(lambda: tab.files_result is not None, 20), "the Files page looks for duplicate files")
files_page = tab.files
check(files_page.tree.topLevelItemCount() >= 1 and len(files_page.ticked()) >= 1, "groups, all but one copy ticked")
head = files_page.tree.topLevelItem(0)
kids = [head.child(i) for i in range(head.childCount())]
for k in kids:
    k.setCheckState(0, Qt.CheckState.Checked)
check(any(k.checkState(0) != Qt.CheckState.Checked for k in kids), "every group keeps at least one copy")
asked, said = shown_plan(files_page.trash_btn.click)
check(asked.view.counts[DELETE] == len(files_page.ticked()) and set(said.values()) == {"✕ Delete"} and
      not asked.bar.button.isEnabled() and snapshot(root) == untouched, f"Move to trash: shown, not done {said}")
with_changes, dup.CHANGES_ENABLED = dup.CHANGES_ENABLED, True
ran = []
tab.run_plan, really_run = lambda *what: ran.append(what), tab.run_plan
asked.update_run()
check(asked.bar.button.isEnabled() and asked.bar.button.text() == f"Run {len(files_page.ticked())} change" +
      ("s" if len(files_page.ticked()) != 1 else ""), f"with changes switched on it could be run ({asked.bar.button.text()})")
asked.bar.button.click()
check(len(ran) == 1 and ran[0][0] == "trash" and ran[0][3] is asked.plan, "...and what is shown is what is run")
tab.run_plan, dup.CHANGES_ENABLED = really_run, with_changes
closed(asked)

print("  ...the picture of the selected file")
import threading  # noqa: E402

from PySide6.QtGui import QColor, QImage  # noqa: E402

from explorer.ui.duplicates import files_page as page_module  # noqa: E402

pics = tempfile.mkdtemp(prefix="pyx-dup-pics-")
sky = QImage(900, 600, QImage.Format.Format_RGB32)
sky.fill(QColor("#2040c0"))
sky.save(os.path.join(pics, "sky.png"))
QImage(sky.scaled(300, 900)).save(os.path.join(pics, "tall.png"))
put(pics, "broken.png", b"not a picture")
put(pics, "words.txt", b"words")


def pictures(*names):
    copies = [dup.FileCopy(os.path.join(pics, name), pics, name, os.path.getsize(os.path.join(pics, name)), 5.0) for name in names]
    return dup.FileGroup(copies[0].size, names[0].encode(), copies)


def picture_shown():
    image = files_page.picture.pixmap().toImage()
    return image.width(), image.height()


where, real_maker, hold = [], page_module.make_thumbnail, threading.Event()


def watched(*args):
    where.append((threading.current_thread() is threading.main_thread(), os.path.basename(args[0])))
    hold.wait(5)
    return real_maker(*args)


page_module.make_thumbnail = watched
hold.set()
shutil.copy(os.path.join(pics, "sky.png"), os.path.join(pics, "sky again.png"))
files_page.show_result(dup.FilesResult([pictures("sky.png", "sky again.png"), pictures("tall.png"), pictures("broken.png"), pictures("words.txt")],
                                       dup.FilesProgress()))
heads = files_page.tree.heads()
files_page.tree.setCurrentItem(heads[0].child(0))
check(spin(lambda: picture_shown() == (260, 173)) and where == [(False, "sky.png")], f"made by a thread, as big as there is room {picture_shown()} {where}")
files_page.tree.setCurrentItem(heads[0].child(1))
check(picture_shown() == (260, 173) and len(where) == 1 and files_page.preview_name.text() == "sky again.png", "its copy: the same picture, not read again")
hold.clear()
files_page.tree.setCurrentItem(heads[1].child(0))
check(picture_shown() == (260, 173) and files_page.preview_name.text() == "tall.png", "another file: the last picture stays while its own is made...")
check(spin(lambda: picture_shown() == (64, 64)), "...or its type's icon, if that takes long")
hold.set()
check(spin(lambda: picture_shown()[1] == 200), f"...an upright one is as high as there is room {picture_shown()}")
files_page.tree.setCurrentItem(heads[2].child(0))
check(spin(lambda: picture_shown() == (64, 64)) and where[-1][1] == "broken.png", "a file with no picture in it: its type's icon")
made = len(where)
files_page.tree.setCurrentItem(heads[3].child(0))
check(picture_shown() == (64, 64) and len(where) == made, "a kind that has none: at once")
hold.clear()
files_page.tree.setCurrentItem(heads[1].child(0))
files_page.tree.setCurrentItem(heads[0].child(0))
hold.set()
check(spin(lambda: picture_shown() == (260, 173)) and not spin(lambda: picture_shown() != (260, 173), 0.4),
      "from one to the next quickly: the last one's picture")
files_page.tree.setCurrentItem(None)
check(files_page.picture.pixmap().isNull(), "nothing selected: none")
page_module.make_thumbnail = real_maker
files_page.show_result(tab.files_result)

print("  ...the list on its own")
from PySide6.QtWidgets import QTreeWidgetItemIterator  # noqa: E402

from explorer.ui.columns import manage_columns  # noqa: E402
from explorer.ui.duplicates.file_groups import NOTE, SIZE, FileGroups  # noqa: E402


def file_copy(way, size, when, link_of=""):
    path = os.path.join("/pics", *way.split("/"))
    return dup.FileCopy(path, os.path.dirname(path), os.path.basename(path), size, when, link_of and os.path.join("/pics", *link_of.split("/")))


groups = [dup.FileGroup(50, b"b", [file_copy("b/two.jpg", 50, 5.0), file_copy("b/one.jpg", 50, 6.0), file_copy("b/three.jpg", 50, 7.0)]),
          dup.FileGroup(900, b"a", [file_copy("a/x.jpg", 900, 1.0), file_copy("a/y.jpg", 900, 2.0), file_copy("a/x link.jpg", 900, 1.0, "a/x.jpg")])]
found = dup.FilesResult(groups, dup.FilesProgress())
listed = FileGroups(ctx)
manage_columns(listed, ctx, "test.groups", widths={0: 280}, stretch=1)
listed.resize(900, 500)
listed.show()
listed.show_groups(groups)


def rows():
    out, at = [], QTreeWidgetItemIterator(listed)
    while at.value() is not None:
        out.append(at.value().text(0))
        at += 1
    return out


check(rows() == ["two.jpg · 3 copies", "two.jpg", "one.jpg", "three.jpg", "x.jpg · 2 copies", "x.jpg", "y.jpg", "x link.jpg"], f"a heading for each group, its copies under it {rows()}")
check(titles_over_numbers(listed), "the title of the sizes is above them, at the right")
heads = listed.heads()
check(listed.tick(lambda head: [c.path for c in head.copies[1:]]) and [c.name for c in listed.ticked()] == ["one.jpg", "three.jpg", "y.jpg"],
      "ticked: all but one copy of each group; a hard link can't be")
check(not listed.tick(lambda head: [c.path for c in head.copies], heads[:1]) and [c.name for c in listed.ticked()] == ["one.jpg", "three.jpg", "y.jpg"],
      "all copies of a group asked for: one stays, the other groups keep their ticks")
check(heads[0].child(0).text(NOTE) == "Keep" and heads[0].child(1).text(NOTE) == "different name" and heads[1].child(2).text(NOTE).startswith("hard link"),
      "each says why it isn't ticked, or what is different")
clicked = []
listed.toggled.connect(lambda head, copy: clicked.append((head is heads[0], copy.name)))
heads[0].child(1).setCheckState(0, Qt.CheckState.Unchecked)
heads[1].child(2).setCheckState(0, Qt.CheckState.Checked)
check(clicked == [(True, "one.jpg")], "a click on a tick box is passed on, unless it is a hard link's")
listed.sortByColumn(SIZE, Qt.SortOrder.DescendingOrder)
check(rows()[0].startswith("x.jpg") and rows()[4].startswith("two.jpg · 3"), "sorted: the groups by size, their copies with them")
listed.sortByColumn(0, Qt.SortOrder.AscendingOrder)
check([c.name for c in heads[0].copies] == ["one.jpg", "three.jpg", "two.jpg"] and [c.name for c in listed.ticked()] == ["one.jpg", "three.jpg", "y.jpg"],
      "...by name, in the groups too, and the ticks stay")
found.forget({groups[0].copies[0].path, groups[1].copies[0].path})
listed.forget()
check(heads[0].childCount() == 2 and [c.name for c in heads[1].copies] == ["x link.jpg", "y.jpg"] and [c.name for c in listed.ticked()] == ["three.jpg", "y.jpg"],
      f"two copies are gone: their rows too, and in each group one is still kept {[c.name for c in listed.ticked()]}")
heir = heads[1].child(0)
check(bool(heir.flags() & Qt.ItemFlag.ItemIsUserCheckable) and heir.checkState(0) == Qt.CheckState.Unchecked, "a hard link that is the file now can be ticked")
found.forget({"/pics/a/y.jpg"})
listed.forget()
check(len(listed.heads()) == 1 and listed.heads()[0] is heads[0], "only one copy left: the group goes")
listed.close()

state = tab.get_state()
check(state["places"] == [D, E] and state["utility"] == "duplicates", "the places are saved with the session")
for view in (tab.folders.tree, tab.files.tree, merge.table):
    header = view.header()
    check(header.sectionsMovable() and header.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu,
          f"{view.objectName()}: columns can be moved and chosen like every list")
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.ui.context_menu import build_item_menu  # noqa: E402

folder_tab = main.panel_area.active_panel.active_tab
menu = build_item_menu(ctx, folder_tab, [FileEntry("D", D, "", True)])
check(any(a.text() == "Find duplicates" for a in menu.actions()), "right-click a folder: Find duplicates")
window.close()
shutil.rmtree(pics, ignore_errors=True)
shutil.rmtree(root, ignore_errors=True)
print("\nDUPLICATES TESTS PASSED")
