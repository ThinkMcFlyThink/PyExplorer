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
5. In the interface: the Pod's own icon, "Pod" in the Type column, the link
   badge on its items, "Show the original", renaming keeps it a Pod.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-pods-")

from explorer.core.events import EventBus  # noqa: E402
from explorer.core.pods import MARKER, Pods  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402
from explorer.services import pod_links  # noqa: E402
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
pods.rename(os.path.join(root, "A"), os.path.join(root, "B"))
check(pods.is_pod(os.path.join(root, "B")) and not pods.is_pod(os.path.join(root, "A")), "a rename keeps it a Pod")
check(Pods(JsonStore(store), EventBus()).is_pod(os.path.join(root, "B")), "kept between sessions")
pods.notice(os.path.join(root, "C"), ["x.txt", MARKER])
check(pods.is_pod(os.path.join(root, "C")), "a folder with the marker is noticed when listed (made elsewhere)")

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
