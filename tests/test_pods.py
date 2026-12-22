"""
Tests for Pods - folders of links (core/pods.py, services/pod_links.py).

    python tests/test_pods.py

1. Making a Pod: a folder with a hidden marker; PyExplorer knows it (and finds a
   Pod made elsewhere when it is opened).
2. Copying, pasting or dropping into a Pod makes LINKS: the originals stay where
   they are, and programs see the items (their contents read through the link).
3. Deleting a Pod removes the links only - the originals are untouched; anything
   saved straight into the Pod (not a link) is kept, with the Pod.
4. Deleting an item in a Pod removes that link only, even for a linked folder.
5. A Pod that is packed, or whose items are handed on to Checksums or copied to a folder of your choice, stands
   for the files themselves: an archive full of links would be empty on another computer.
6. In the interface: the Pod's own icon, "Pod" in the Type column, the link
   badge on its items, "Show the original", renaming keeps it a Pod.
"""
from __future__ import annotations

import os
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-pods-")

from explorer.core.events import EventBus  # noqa: E402
from explorer.core.pods import MARKER, Pods, is_marked, original, write_marker  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402
from explorer.services import archives, pod_links  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


root = tempfile.mkdtemp(prefix="pyx-pod-data-")
originals = os.path.join(root, "Originals")
os.makedirs(os.path.join(originals, "Holiday", "day1"))
for rel, text in (("notes.txt", "my notes"), ("Holiday/day1/photo.jpg", "jpeg bytes"), ("report.pdf", "pdf")):
    with open(os.path.join(originals, *rel.split("/")), "w") as fh:
        fh.write(text)


def originals_intact() -> bool:
    return (open(os.path.join(originals, "notes.txt")).read() == "my notes"
            and open(os.path.join(originals, "Holiday", "day1", "photo.jpg")).read() == "jpeg bytes"
            and os.path.isfile(os.path.join(originals, "report.pdf")))


print("making and filling a Pod")
pod = pod_links.create_pod(root, "Project")
check(os.path.isdir(pod) and os.path.isfile(os.path.join(pod, MARKER)), "a Pod is a folder with a hidden marker in it")
result = pod_links.add_to_pod(pod, [os.path.join(originals, "notes.txt"), os.path.join(originals, "Holiday")])
check(sorted(os.path.basename(p) for p in result.made) == ["Holiday", "notes.txt"] and not result.errors,
      "copying in makes a link for each item")
check(os.path.islink(os.path.join(pod, "notes.txt")) and os.path.islink(os.path.join(pod, "Holiday")),
      "...links, not copies")
check(open(os.path.join(pod, "notes.txt")).read() == "my notes"
      and os.listdir(os.path.join(pod, "Holiday", "day1")) == ["photo.jpg"], "programs see the items in the Pod")
check(originals_intact() and sorted(os.listdir(originals)) == ["Holiday", "notes.txt", "report.pdf"],
      "the originals are where they were")
again = pod_links.add_to_pod(pod, [os.path.join(originals, "notes.txt")])
check([os.path.basename(p) for p in again.made] == ["notes (2).txt"], "the same name twice gets a free name")
missing = pod_links.add_to_pod(pod, ["sftp://host/x", os.path.join(root, "nope")])
check(len(missing.errors) == 2 and not missing.made, "remote or missing items are refused, with a reason")

print("deleting")
fs = LocalFileSystem()
fs.remove_tree(os.path.join(pod, "Holiday"))
check(not os.path.lexists(os.path.join(pod, "Holiday")) and originals_intact(),
      "deleting a linked FOLDER in a Pod removes the link, not the folder's contents")
with open(os.path.join(pod, "saved here.txt"), "w") as fh:
    fh.write("not a link")
result = pod_links.remove_pod(pod)
check(originals_intact(), "deleting the Pod leaves every original untouched")
check(result.kept == [os.path.join(pod, "saved here.txt")] and os.path.isdir(pod)
      and not any(os.path.islink(os.path.join(pod, n)) for n in os.listdir(pod)),
      "the links are gone; a file saved straight into the Pod is kept, with the folder")
os.remove(os.path.join(pod, "saved here.txt"))
result = pod_links.remove_pod(pod)
check(not os.path.exists(pod) and not result.kept and originals_intact(), "an empty Pod goes entirely")

print("the list of Pods")
store = os.path.join(tempfile.mkdtemp(), "pods.json")
pods = Pods(JsonStore(store), EventBus())
pods.add(os.path.join(root, "A"))
check(pods.is_pod(os.path.join(root, "A") + os.sep) and not pods.is_pod(root), "known by path")
pods.renamed([(os.path.join(root, "A"), os.path.join(root, "B"))])
check(pods.is_pod(os.path.join(root, "B")) and not pods.is_pod(os.path.join(root, "A")), "a rename keeps it a Pod")
check(Pods(JsonStore(store), EventBus()).is_pod(os.path.join(root, "B")), "kept between sessions")
made_elsewhere = tempfile.mkdtemp()
check(not is_marked(made_elsewhere), "a folder like any other")
write_marker(made_elsewhere)
check(is_marked(made_elsewhere), "...and one with the marker, made elsewhere")

# ---------------------------------------------------------------------------
print("packed: the files, not the links")
packing = os.path.join(root, "Packing")
os.makedirs(os.path.join(packing, "far", "Album", "deep"))
for name, text in (("far/list.txt", "list"), ("far/Album/one.jpg", "one"), ("far/Album/deep/two.jpg", "two"), ("list.txt", "other")):
    with open(os.path.join(packing, *name.split("/")), "w") as fh:
        fh.write(text)
holder = os.path.join(packing, "Holder")
os.mkdir(holder)
collected = pod_links.create_pod(holder, "Collected")
pod_links.add_to_pod(collected, [os.path.join(packing, *n.split("/")) for n in ("far/list.txt", "list.txt", "far/Album")])
os.symlink(os.path.join(packing, "gone"), os.path.join(collected, "dead"))
with open(os.path.join(collected, "own.txt"), "w") as fh:
    fh.write("own")
WANTED = {"list.txt": "list", "list (2).txt": "other", "Album/one.jpg": "one", "Album/deep/two.jpg": "two", "own.txt": "own"}
kinds = [kind for kind in ("zip", "tar.gz", "tar", "7z") if not archives.FORMATS[kind][2] or archives.seven_zip()]


def packed(sources, kind, **options):
    """{name: its text} of an archive of ``sources``."""
    made = archives.create(sources, os.path.join(root, "made." + kind), archives.CreateOptions(fmt=kind, **options))
    assert not made.errors, made.errors
    index = archives.read_index(made.created[0])
    if kind.startswith("tar"):
        with tarfile.open(made.created[0]) as tf:
            assert all(m.isfile() or m.isdir() for m in tf), "a link in the archive"
    out = {}
    for m in index.members.values():
        if not m.is_dir:
            with archives.open_member(made.created[0], m.name) as fh:
                out[m.name] = fh.read().decode()
    return out


items = [os.path.join(collected, name) for name in ("list.txt", "list (2).txt", "Album", "own.txt")]
for kind in kinds:
    check(packed(items, kind) == WANTED, f"{kind}: what is in a Pod, picked there")
for kind in kinds:
    check(packed([holder], kind) == {f"Holder/Collected/{k}": v for k, v in WANTED.items()},
          f"{kind}: a folder with a Pod in it. What was a Pod is a folder there")
check(packed([collected], "zip", exclude=["*.jpg", "list (*"]) == {"Collected/list.txt": "list", "Collected/own.txt": "own"},
      "what is left out by its name is left out there too")
pod_links.add_to_pod(collected, [packing, holder])
round_trip = packed([collected], "zip")
check(round_trip["Collected/Packing/far/list.txt"] == "list" and "Collected/Packing/Holder/Collected/own.txt" in round_trip and
      len(round_trip) < 60, "a Pod that leads to the folder it is in: it ends")
try:
    archives.create([collected], os.path.join(root, "round.7z"), archives.CreateOptions(fmt="7z"))
    refused = ""
except OSError as exc:
    refused = str(exc)
check("round" in refused, "...and with 7-Zip, which would go round for ever, it isn't begun")
os.symlink("list.txt", os.path.join(packing, "far", "same.txt"))
archives.create([os.path.join(packing, "far")], os.path.join(root, "links.tar"), archives.CreateOptions(fmt="tar"))
with tarfile.open(os.path.join(root, "links.tar")) as tf:
    check(tf.getmember("far/same.txt").linkname == "list.txt", "a link in any other folder stays a link in a tar")
check(original(items[0]) == os.path.join(packing, "far", "list.txt") and original(items[3]) == items[3],
      "an item leads to its original; what was saved straight into the Pod is one itself")

# ---------------------------------------------------------------------------
print("in the interface")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.ui import dialogs  # noqa: E402

ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1100, 600)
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


work = os.path.join(root, "Work")
os.mkdir(work)
tab = ctx.commands.active_tab()
tab.navigate(work)
spin(lambda: tab.path == work and not tab._loading)
dialogs.ask_string = lambda *a, **k: "Project pod"
ctx.commands.new_pod(tab)
pod = os.path.join(work, "Project pod")
check(spin(lambda: ctx.pods.is_pod(pod) and any(e.path == pod for e in tab.listing.visible)),
      "Create new → Pod… makes one")
entry = next(e for e in tab.listing.visible if e.path == pod)
index = tab.qmodel.index_for_path(pod)
check(tab.qmodel.data(index.siblingAtColumn(tab.qmodel.columns.index("type")), Qt.ItemDataRole.DisplayRole)
      == "Pod (links)", "the Type column says Pod")
check(ctx.icons.folder_for(pod).cacheKey() != ctx.icons.folder().cacheKey(), "...and it has an icon of its own")
ctx.commands.start_transfer([os.path.join(originals, "report.pdf"), os.path.join(originals, "Holiday")], pod,
                            move=False)
check(spin(lambda: os.path.islink(os.path.join(pod, "report.pdf")) and os.path.islink(os.path.join(pod, "Holiday"))),
      "pasting into a Pod links instead of copying")
check(not ctx.transfer_log.transfers, "...no copy was made (no transfer)")
tab.navigate(pod)
check(spin(lambda: tab.path == pod and not tab._loading and tab.listing.total >= 2), "the Pod opens")
linked = next(e for e in tab.listing.visible if e.name == "report.pdf")
check(linked.is_link and (linked.extra or {}).get("link_target", "").endswith("report.pdf"),
      "its items are links, and know where they lead")
from explorer.ui.badges import badges_for  # noqa: E402
check([b.kind for b in badges_for(ctx, tab.qmodel, linked)] == ["link"], "they carry the link badge")
from explorer.ui.context_menu import build_item_menu  # noqa: E402
check("Show the original" in [a.text() for a in build_item_menu(ctx, tab, [linked]).actions()],
      "right-click: Show the original")
from PySide6.QtWidgets import QFileDialog  # noqa: E402
both = [os.path.join(pod, name) for name in ("report.pdf", "Holiday")]
ctx.commands.open_checksums(both)
sums = ctx.utilities.windows[-1].tab
check(spin(lambda: sums.files is not None and len(sums.files.rows) >= 2) and
      all(row.path.startswith(originals + os.sep) for row in sums.files.rows), "Checksums of a Pod's items: of the files they lead to")
ctx.utilities.windows[-1].close()
chosen = os.path.join(root, "Chosen")
os.mkdir(chosen)
QFileDialog.getExistingDirectory = lambda *a, **k: chosen
ctx.commands.transfer_to_a_folder(both)
check(spin(lambda: not ctx.transfer_log.active() and os.path.isdir(os.path.join(chosen, "Holiday")) and os.listdir(os.path.join(chosen, "Holiday"))) and
      not os.path.islink(os.path.join(chosen, "Holiday")) and os.path.isfile(os.path.join(chosen, "report.pdf")) and
      not os.path.islink(os.path.join(chosen, "report.pdf")) and originals_intact(), "Send to → Copy to a folder…: copies of the files")
ctx.commands.show_original(linked.path)
check(spin(lambda: tab.path == originals and [e.name for e in tab.selected_entries()] == ["report.pdf"]),
      "...which opens its folder with it selected")
tab.navigate(work)
spin(lambda: tab.path == work and not tab._loading)
ctx.commands.rename_to(tab, pod, "Renamed pod")
renamed = os.path.join(work, "Renamed pod")
check(spin(lambda: ctx.pods.is_pod(renamed) and not ctx.pods.is_pod(pod)), "renaming keeps it a Pod")
dialogs.confirm = lambda *a, **k: True
ctx.commands.delete([renamed])
check(spin(lambda: not os.path.exists(renamed)) and originals_intact()
      and sorted(os.listdir(originals)) == ["Holiday", "notes.txt", "report.pdf"],
      "deleting the Pod from the interface: the Pod goes, every original stays")
check(not ctx.pods.is_pod(renamed), "...and PyExplorer forgets it")
print("\nPOD TESTS PASSED")
