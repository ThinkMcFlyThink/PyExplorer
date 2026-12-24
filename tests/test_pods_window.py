"""
Tests for the Pods window (ui/pods) and what it is told by (core/pods.py, services/away.py, pod_info.py, pod_finder.py).

    python tests/test_pods_window.py

1. The list of Pods: names as they are written, what was in each when it was last read, kept between sessions.
2. An original that isn't there: missing - or on a drive that isn't connected, or one that can't be read.
3. What is in a Pod: links, its own files, the folders the originals are in, how big they are together. Windows' ways of
   linking, simulated.
4. Finding Pods and lost originals, by reading folders, in the search index, and in the History. A link that leads somewhere else.
5. The cards: a click opens the panel at the side, a double-click the Pod; the buttons on them; the menu; keys; looking for
   one by its name or by a file in it; the one you are at stays in view; files dropped on a card, on the last one, and
   beside them.
6. The panel: what is missing goes first; looking for it, or taking the links away; pasting and dropping into the Pod.
7. It keeps up with what happens elsewhere: links and originals that come and go, Pods renamed, deleted and made.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
root = os.path.realpath(tempfile.mkdtemp(prefix="pyx-podwin-4-"))              # (the 4: folders aren't names, see "beach 4")
os.environ["PYEXPLORER_CONFIG_DIR"] = os.path.join(root, "config")
os.environ["XDG_DATA_HOME"] = os.path.join(root, "data")              # (the trash)
os.environ["HOME"] = home = os.path.join(root, "home")
os.makedirs(home)

from explorer.core.events import EventBus  # noqa: E402
from explorer.core.fileinfo import FileEntry  # noqa: E402
from explorer.core.pods import MARKER, Pods  # noqa: E402
from explorer.core.storage import JsonStore  # noqa: E402
from explorer.core.tasks import Cancelled, CancelToken  # noqa: E402
from explorer.services import away, pod_finder, pod_info, pod_links  # noqa: E402
from explorer.services.away import Drives, lost  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def make(rel: str, size: int = 10) -> str:
    path = os.path.join(home, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x" * size)
    return path


def make_pod(name: str, where: str, sources) -> str:
    folder = os.path.join(home, *where.split("/"))
    os.makedirs(folder, exist_ok=True)
    pod = pod_links.create_pod(folder, name)
    result = pod_links.add_to_pod(pod, sources)
    assert not result.errors, result.errors
    return pod


print("the list")
store, seen = JsonStore(os.path.join(root, "p.json")), JsonStore(os.path.join(root, "s.json"))
pods = Pods(store, EventBus(), seen)
pods.add("/A/Photos")
check(pods.add_all(["/A/Photos/", "/B/Work", "/B/work"]) == ["/B/Work", "/B/work"] and
      pods.all() == ["/A/Photos", "/B/Work", "/B/work"], "several at once: those that weren't known")
pods.saw({"/A/Photos": {"links": 3}, "/nowhere": {"links": 1}})
pods.renamed([("/A", "/Z z")])
check(pods.seen("/Z z/Photos") == {"links": 3} and pods.all()[-1] == "/Z z/Photos", "a folder above it is renamed: what was in it is still known")
again = Pods(store, EventBus(), seen)
check(again.all() == pods.all() and again.seen("/Z z/Photos") == {"links": 3} and not again.seen("/nowhere"), "...and kept between sessions")
pods.forget("/Z z/Photos")
check(not pods.seen("/Z z/Photos") and Pods(store, EventBus(), seen).all() == ["/B/Work", "/B/work"], "forgotten, with all that was known of it")
from explorer.core import pods as pods_module  # noqa: E402
real_key = pods_module.folder_key
pods_module.folder_key = lambda p: real_key(p).lower()                # (as on Windows)
store.save(["/a/photos of may"])
pods = Pods(store, EventBus())
pods.spelled("/a/photos of may", "/A/Photos of May")
pods.spelled("/a/photos of may", "/Elsewhere")
check(pods.all() == ["/A/Photos of May"] and pods.is_pod("/a/PHOTOS of may") and store.load() == ["/A/Photos of May"],
      "a list in lower case, from an older version on Windows: the names as the disk writes them")
pods.renamed([("/a/photos of may", "/A/June")])
check(pods.all() == ["/A/June"], "...also once it is renamed")
pods_module.folder_key = real_key
check(Pods(JsonStore(os.path.join(root, "none.json")), EventBus()).all() == [], "none yet")

print("gone, or not connected")
holder = os.path.join(root, "media")
os.makedirs(os.path.join(holder, "Stick", "x"))
os.makedirs(os.path.join(holder, "Empty"))
os.makedirs(os.path.join(root, "nas"))
drives = Drives(mounted=[os.path.join(holder, "Here")], holders=[holder], always=[os.path.join(root, "nas")])
check(drives.away(os.path.join(holder, "Backup", "a", "b")) == "Backup", "a USB drive that isn't plugged in has no folder")
check(drives.away(os.path.join(holder, "Empty", "a")) == "Empty" and drives.away(os.path.join(root, "nas", "x")) == "nas",
      "a place for one, with nothing in it")
check(not drives.away(os.path.join(holder, "Stick", "y")) and not drives.away(os.path.join(holder, "Here", "y")),
      "one that is here: then the file is gone, not the drive")
check(not drives.away(os.path.join(home, "x")) and not drives.away(holder), "a folder of the computer itself is no drive")
check(lost(os.path.join(holder, "Backup", "a"), drives) == ("away", "Backup") and lost(os.path.join(home, "a"), drives) == ("missing", "")
      and lost(home, drives) == ("found", ""), "what became of a path")
make("file")
check(lost(os.path.join(home, "file", "below"), drives) == ("missing", ""), "a file where a folder was")
check(lost("/x", drives, PermissionError(13, "Permission denied")) == ("closed", "Permission denied"), "one that may not be read isn't missing")
was_windows, away.IS_WINDOWS = away.IS_WINDOWS, True
real_exists, real_split = os.path.exists, os.path.splitdrive
os.path.exists, os.path.splitdrive = lambda p: p == "C:\\", lambda p: (p[:2], p[2:]) if p[1:2] == ":" else ("\\\\nas\\media", "")
windows = Drives(mounted=[], holders=[], always=[])
names = [windows.away("E:\\Photos\\a.jpg"), windows.away("C:\\gone"), windows.away("\\\\nas\\media\\x")]
os.path.exists, os.path.splitdrive, away.IS_WINDOWS = real_exists, real_split, was_windows
check(names == ["E:", "", "media on nas"], "Windows: a letter, or a server, that isn't there")

print("what is in a Pod")
photo, letter = make("Pictures/photo.jpg", 300), make("Documents/letter.pdf", 50)
make("Work/site/app.js", 1000), make("Work/site/img/logo.svg", 24)
site = os.path.join(home, "Work", "site")
trip = make_pod("Trip", "Pods", [photo, letter, site, os.path.join(site, "app.js")])
with open(os.path.join(trip, "own.txt"), "w") as fh:
    fh.write("mine")
info = pod_info.read_pod(trip, drives)
check((info.state, info.links, len(info.found), len(info.own), len(info.missing)) == ("found", 4, 4, 1, 0), "its links, and a file of its own")
check(MARKER not in [i.entry.name for i in info.items] and info.made > 0, "...not its marker, which says when it was made")
check(info.places[0:1] and set(info.places) == {os.path.dirname(p) for p in (photo, letter, site)} | {site}, "the folders the originals are in")
check([i.entry.name for i in info.first] == ["photo.jpg", "letter.pdf", "site", "app.js"], "pictures show best what is in it, then documents, then folders")
known = {}
sizes = pod_info.folder_sizes(info, CancelToken(), known)
check(sizes == {site: 1024} == known, "how big a linked folder is")
check(pod_info.total_size(info, sizes) == (300 + 50 + 1024 + 4, True), "...and all of them: a file in a linked folder isn't counted twice")
sizes = pod_info.folder_sizes(info, CancelToken(), {}, skip=lambda folder: True)
check(pod_info.total_size(info, sizes) == (354, False), "a folder that is left out: more than that")
token = CancelToken()
token.cancel()
try:
    pod_info.folder_sizes(info, token, fresh := {})
    stopped = False
except Cancelled:
    stopped = not fresh
check(stopped, "stopped half-way, nothing is remembered")
facts = pod_info.facts(info, {}, (1378, True))
check((facts["links"], facts["own"], facts["size"]) == (4, 1, 1378) and pod_info.facts(info, facts) == facts and
      not pod_info.size_is_old(facts, info), "what is remembered of it, and stays the same")
check(pod_info.size_is_old({}, info) and pod_info.size_is_old(dict(facts, size_at=1), info) and pod_info.size_is_old(dict(facts, size_of=1), info),
      "...until the Pod changed, or a day went by")
os.rename(letter, letter + ".moved")
os.symlink(os.path.join(holder, "Backup", "film.mp4"), os.path.join(trip, "film.mp4"))
os.symlink("../../Pictures/photo.jpg", os.path.join(trip, "by hand.jpg"))
info = pod_info.read_pod(trip, drives)
check([i.entry.name for i in info.missing] == ["letter.pdf"] and info.missing[0].original == letter and info.missing[0].entry.size == 0, "one is missing")
check([(i.entry.name, i.note) for i in info.away] == [("film.mp4", "Backup")] and info.drives == ["Backup"], "one is on a drive that isn't connected")
check(next(i for i in info.items if i.entry.name == "by hand.jpg").original == os.path.join(home, "Pictures", "photo.jpg"),
      "a link made by hand may say where it leads in its own way")
check(pod_info.read_pod(os.path.join(home, "nothing"), drives).state == "missing" and
      pod_info.read_pod(os.path.join(holder, "Backup", "Pod"), drives).note == "Backup", "a Pod that is gone, and one on that drive")
check(pod_info.leads_to("C:\\Pod\\x", "\\\\?\\C:\\Data\\x").endswith("C:\\Data\\x") and
      pod_info.leads_to("/x/y", "\\\\?\\UNC\\nas\\media\\x").endswith("\\\\nas\\media\\x"), "Windows writes its links in a way of its own")
pod_info.IS_WINDOWS, real_names = True, pod_info.other_names
pod_info.other_names = lambda path: ["/elsewhere/own.txt"] if path.endswith("own.txt") else None
hard = {i.entry.name: i for i in pod_info.read_pod(trip, drives).items}["own.txt"]
pod_info.other_names = lambda path: []
unknown = {i.entry.name: i for i in pod_info.read_pod(trip, drives).items}["own.txt"]
pod_info.IS_WINDOWS, pod_info.other_names = False, real_names
check(hard.is_link and hard.original == "/elsewhere/own.txt" and unknown.is_link and unknown.original == "",
      "a hard link is a link as well, whether or not the drive tells the other name")

print("finding them")
make("Work/Brand/letter.pdf", 60), make("Documents/2024/letter.pdf", 70), make(".local/share/Trash/files/letter.pdf")
other = make_pod("Other", "Deep/er", [letter + ".moved"])
make_pod("Binned", ".Trash-1000/files", [])
check(pod_finder.find_pods([home]) == [other, trip], "Pods, wherever they are - not in the trash")
found = pod_finder.find_named(["letter.pdf", "img"], [home])
check(len(found["letter.pdf"]) == 2 and [e.path for e in found["img"]] == [os.path.join(site, "img")],
      "files and folders by their names: no links, nothing in the trash")
guess = pod_finder.likely(letter, found["letter.pdf"])
check(guess == [os.path.join(home, "Documents", "2024", "letter.pdf"), os.path.join(home, "Work", "Brand", "letter.pdf")], "the nearest goes first")


class Record:
    def __init__(self, kind, *pairs, undone=False):
        self.kind, self.items = kind, [{"src": a, "dst": b, "undone": undone} for a, b in pairs]


there = letter + ".moved"
records = [Record("rename", (os.path.join(home, "b", "l.pdf"), there)), Record("move", (os.path.join(home, "a"), os.path.join(home, "b"))),
           Record("rename", (letter, "/undone"), undone=True), Record("rename", (letter, os.path.join(home, "a", "l.pdf")))]
check(pod_finder.moved_to([letter, photo], records) == {letter: there}, "the History: renamed, its folder moved, renamed again")
check(not pod_finder.moved_to([letter], records[1:]), "...but only if it is there now")
check(pod_finder.places_to_look([letter], home) == [home] and
      pod_finder.places_to_look([letter, "/nowhere/x"], home) == [home] and
      pod_finder.places_to_look([os.path.join(root, "x", "y")], home) == [os.sep + root.split(os.sep)[1]], "where to look: in your own folders, and near where it was")
try:
    pod_links.relink(photo, letter)
    refused = False
except OSError:
    refused = True
check(refused and os.path.getsize(photo) == 300, "only a link is made to lead somewhere else")
link = os.path.join(trip, "letter.pdf")
pod_links.relink(link, there)
check(os.path.realpath(link) == there and sorted(n for n in os.listdir(trip) if n.startswith(".")) == [MARKER], "a link leads to where its original is now")
pod_links.IS_WINDOWS, real_link = True, pod_links.make_link
pod_links.make_link = lambda target, at: os.symlink(target, at)
pod_links.relink(link, photo)
moved_there = os.path.realpath(link)
real_replace, os.replace = os.replace, lambda *a: (_ for _ in ()).throw(OSError("in use"))
try:
    pod_links.relink(link, there)
except OSError:
    pass
os.replace, pod_links.IS_WINDOWS, pod_links.make_link = real_replace, False, real_link
check(moved_there == photo and os.path.realpath(link) == photo and sorted(n for n in os.listdir(trip) if n.startswith(".")) == [MARKER],
      "...also the way Windows needs it; if that fails, it is what it was")
shutil.rmtree(os.path.join(home, "Pods"))
shutil.rmtree(os.path.join(home, "Deep"))
shutil.rmtree(os.path.join(home, ".Trash-1000"))

# ---------------------------------------------------------------------------
print("the window")
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.core.events import Topics  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.context_menu import build_item_menu  # noqa: E402
from explorer.ui.pods import cards as cards_module, lost as lost_module  # noqa: E402
from explorer.ui.pods.cards import NEW, says  # noqa: E402

app.setDoubleClickInterval(400)
ctx = build_context(app)
main = ctx.main
main.restore(None)
ctx.dispatcher.start()
main.resize(1100, 700)
main.show()
said = []
ctx.bus.subscribe(Topics.STATUS_MESSAGE, lambda text="", **_: said.append(text))


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app.processEvents()
    return cond()


for n in range(6):
    picture = QImage(90, 60, QImage.Format.Format_RGB32)
    picture.fill(0xFF3366 + n * 4000)
    picture.save(os.path.join(home, "Pictures", f"beach {n}.png"))
beach = make_pod("Beach book", "Pictures", [os.path.join(home, "Pictures", f"beach {n}.png") for n in range(6)])
plan, prices = make("Downloads/Plan.pdf", 500), make("Downloads/Prices.xlsx", 40)
launch = make_pod("Launch", "Work", [plan, prices, site, photo])
taxes = make_pod("Taxes", "Documents", [there])
gone = make_pod("Old one", "Desktop", [])
os.utime(beach, (1_700_000_000, 1_700_000_000))
os.makedirs(os.path.join(home, "Papers"))
new_plan = os.path.join(home, "Papers", "Plan.pdf")
os.rename(plan, new_plan)
os.remove(prices)
ctx.pods.add_all([beach, launch, taxes, gone])
shutil.rmtree(gone)
ctx.commands.open_pods()
tab = ctx.commands._open_now("pods")
window = tab.window()
view, contents = tab.cards, tab.contents
window.resize(1180, 760)


def card(path):
    return tab._cards[path]


def ready():
    return all(c.info is not None for c in tab._cards.values()) and not tab._arrange_timer.isActive() and tab._sizing is None


def shown():
    return [c.name for c in view.cards.cards]


def spot(path) -> QPoint:
    """A place on the card where there is only the card."""
    rect = view.card_rect(view.visualRect(view.cards.index_for_path(path)))
    return QPoint(rect.center().x(), rect.top() + 6)


def click(path, button=Qt.MouseButton.LeftButton, pos=None):
    QTest.mouseClick(view.viewport(), button, Qt.KeyboardModifier.NoModifier, pos or spot(path))


check(window is not main and ctx.utilities.window_of(tab) is not None, "it opens in a window of its own")
check(spin(ready) and set(shown()[:2]) == {"Launch", "Taxes"} and shown()[2:] == ["Beach book", "Old one"], "a card for each Pod, the last changed first")
check(tab.header.subtitle_label.text() == "4 Pods · 11 links · 2 need a look", "what there is, in the header")
check(says(card(beach)).text == "All originals found" and says(card(launch)) == ("warning", "error", "2 originals are missing", "Fix…") and
      says(card(taxes)).text == "The original is there" and says(card(gone)).button == "Forget it", "each says how it is")
check(card(launch).size == 300 + 1024 and card(beach).size == sum(os.path.getsize(os.path.join(home, "Pictures", f"beach {n}.png")) for n in range(6)),
      "how big the originals are")
check(view.cards.rowCount() == 5 and view.cards.data(view.cards.index(4)) == "New Pod…", "the last card makes a new one")
items, more = view.tiles(card(beach))
check(len(items) == 3 and more == 3 and spin(lambda: all(view.picture(i) is not None for i in items)), "pictures of what is in it, and how many more there are")
window.grab()
columns = view._columns()
check(columns == 4 and len({view.visualRect(view.cards.index(n)).y() for n in range(4)}) == 1, "as many beside each other as fit")
check(contents.isHidden() and not tab.is_open(), "nothing is picked yet")
click(launch)
check(contents.isHidden() and spin(tab.is_open) and contents.card is card(launch), "a click opens the panel at the side")
spin(ready)
check(view.viewport().width() < 760 and view.selected_paths() == [launch], "the cards make room for it")
click(beach)
check(contents.card is card(beach), "another one: at once")
QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(3, 3))
check(contents.isHidden() and not view.selected_paths(), "a click beside the cards closes it")
spin(ready)
click(beach)
QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, spot(beach))
check(spin(lambda: ctx.commands.active_tab().path == beach) and contents.isHidden(), "a double-click opens the Pod, in the main window")
click(launch)
spin(tab.is_open)
QTest.keyClick(view, Qt.Key.Key_Escape)
check(contents.isHidden() and window.isVisible(), "Esc closes the panel, not the window")
view.setFocus()
view.select([], beach)
QTest.keyClick(view, Qt.Key.Key_Left)
check(view.selected_paths() == [view.cards.cards[1].path] and tab.is_open(), "the arrow keys go from card to card")
opened = len(ctx.main.panel_area.active_panel.tabs)
view.select([taxes])
QTest.keyClick(view, Qt.Key.Key_Return)
check(spin(lambda: ctx.commands.active_tab().path == taxes) and len(ctx.main.panel_area.active_panel.tabs) == opened + 1, "Enter opens it")

print("which ones, in what order")
tab.filters.buttons["look"].click()
check(set(shown()) == {"Launch", "Old one"} and view.cards.rowCount() == 2, "those that need a look")
tab.filters.buttons["away"].click()
check(not shown() and "connected" in view.empty_text, "none on a drive that isn't connected")
tab.filters.buttons["all"].click()
tab.order.setCurrentIndex(tab.order.findData("name"))
tab.order.activated.emit(1)
check(shown() == ["Beach book", "Launch", "Old one", "Taxes"] and ctx.settings.get("pods.sort") == "name", "in the order of their names; that is remembered")
for key, first in (("links", "Beach book"), ("folder", "Old one"), ("size", "Launch")):
    tab.order.setCurrentIndex(tab.order.findData(key))
    tab.order.activated.emit(1)
    check(shown()[0] == first, f"by {key}")
tab.search.setText("lau")
check(shown() == ["Launch"] and view.cards.rowCount() == 1, "looked for by its name")
tab.search.setText("beach 4")
check(shown() == ["Beach book"] and card(beach).about == "Has beach 4.png", "...or by a file in it: the card says so")
tab.search.setText("downloads prices")
check(shown() == ["Launch"] and card(launch).about == "Has Prices.xlsx", "...or by the folder the original is in, as well")
tab.search.setText("papers nothing")
check(not shown() and "papers nothing" in view.empty_text, "nothing has that")
tab.search.clear()
check(len(shown()) == 4 and not card(beach).about, "all of them again")


def sort_by(key):
    tab.order.setCurrentIndex(tab.order.findData(key))
    tab.order.activated.emit(1)
    spin(timeout=0.05)


def in_view(path):
    return view.viewport().rect().contains(view.card_rect(view.visualRect(view.cards.index_for_path(path))))


sort_by("name")
window.resize(700, 420)
spin(lambda: view.verticalScrollBar().maximum() > 0)
view.select([taxes])
spin(tab.is_open)
spin(timeout=0.1)
check(in_view(taxes) and view.verticalScrollBar().value() > 0, "a Pod further down: the cards go there")
check(taxes == view.cards.cards[-1].path and (sort_by("changed") or taxes in [c.path for c in view.cards.cards[:2]]) and in_view(taxes),
      "another order: it stays in view")
sort_by("name")
window.resize(700, 380)
spin(timeout=0.2)
check(in_view(taxes), "...and with less room")
tab.close_contents()
view.verticalScrollBar().setValue(0)
sort_by("size")
check(view.verticalScrollBar().value() == 0, "nothing scrolls by itself if it wasn't in view")
window.resize(1180, 760)
spin(timeout=0.1)

print("the panel")
tab.restore({"show": launch})
check(tab.is_open() and spin(ready), "a Pod can be shown from elsewhere")
check(contents.width() == round(tab.splitter.width() * 0.46), "the panel has nearly half of the window")
model = contents.model
rows = lambda: [model.item_at(r).entry.name for r in range(model.rowCount())]  # noqa: E731
check(rows() == ["Plan.pdf", "Prices.xlsx", "site", "photo.jpg"], "what is missing goes first, then folders, then files")
check(model.data(model.index(0, 3)) == "Missing" and model.data(model.index(0, 1)) == os.path.join(home, "Downloads") and
      model.data(model.index(0, 2)) == "" and model.data(model.index(2, 2)) == "1.0 KB", "where each original is, and how big")
check(contents.facts["links"].text() == "1 folder, 1 file, 2 missing" and contents.facts["places"].text() == "3 folders", "all of it in a few words")
check(not contents.trouble.isHidden() and contents.trouble.what.text() == "2 originals are missing" and
      contents.trouble.second.text() == "Remove these 2 links", "what is the matter, and what can be done")
window.grab()
tab.restore({"show": gone})
check(contents.trouble.what.text() == "This folder is gone" and not contents.open_btn.isEnabled() and model.rowCount() == 0, "a Pod that is gone")
tab.restore({"show": beach})
check(contents.trouble.isHidden() and contents.open_btn.isEnabled(), "nothing is the matter with this one")


def answer(asked: list, tick=lambda one: None):
    """The dialog, as if it was read, ticked and confirmed."""
    def exec_(dialog):
        dialog.show()
        asked.append(dialog)
        spin(lambda: not dialog.model.looking)
        dialog.grab()
        for one in dialog.model.lost:
            tick(one)
        asked.append([(one.original, one.now) for one in dialog.model.lost])
        return dialog.DialogCode.Accepted
    return exec_


print("looking for what is missing")
asked: list = []
lost_module.LostDialog.exec = answer(asked)
make("Other place/Plan.pdf")
tab.restore({"show": launch})
contents.trouble.first.click()
check(asked[1] == [(plan, new_plan), (prices, "")] or asked[1] == [(plan, os.path.join(home, "Other place", "Plan.pdf")), (prices, "")],
      "one is somewhere else under its name, the other isn't anywhere")
check(spin(lambda: len(card(launch).info.missing) == 1) and os.path.realpath(os.path.join(launch, "Plan.pdf")) == asked[1][0][1], "the link leads there now")
check(any("leads to its original again" in text for text in said), "...and that is said")
tab.refresh()
spin(ready)
one = lost_module.Lost("/x/a.txt")
one.offer(["/y/a.txt", "/z/a.txt"])
check(one.ticked and one.now == "/y/a.txt" and one.places == ["/y/a.txt", "/z/a.txt"], "several places it may be: the best guess is suggested")
dialog = lost_module.LostDialog(tab, ctx, [prices])
check(not dialog.ok.isEnabled() and dialog.found() == {}, "nothing to do as long as nothing is found")
dialog._chose(photo)
check(dialog.ok.isEnabled() and dialog.found() == {prices: photo} and dialog.places.currentText() == photo, "you can say where it is")
dialog.model.setData(dialog.model.index(0, 0), Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole)
check(dialog.found() == {}, "...and take the tick away")
dialog.deleteLater()
in_history = make("Papers/Renamed prices.xlsx")
ctx.history.record("rename", [{"src": prices, "dst": in_history}])
asked.clear()
view.pressed_button.emit(launch)
check(asked[1] == [(prices, in_history)] and spin(lambda: not card(launch).info.missing), "“Fix…”: the History knows its new name")
check(spin(lambda: says(card(launch)).text == "All originals found" and contents.trouble.isHidden()), "all is well again")
os.remove(in_history)
ctx.bus.publish(Topics.FS_CHANGED, paths=[os.path.dirname(in_history)])
check(spin(lambda: len(card(launch).info.missing) == 1), "an original that is deleted is missed at once")
dialogs.confirm = lambda *a, **k: True
contents.trouble.second.click()
check(spin(lambda: not card(launch).info.missing and card(launch).links == 3) and not os.path.lexists(os.path.join(launch, "Prices.xlsx")), "or the link goes")
check(ctx.history.records()[0].kind == "trash", "...to the trash: it can be brought back")

print("files dropped and pasted")
ALL = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction
NO, LEFT = Qt.KeyboardModifier.NoModifier, Qt.MouseButton.LeftButton


def drop(widget, pos, paths, let_go=True):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) if "://" not in p else QUrl(p) for p in paths])
    widget.dragEnterEvent(QDragEnterEvent(pos, ALL, mime, LEFT, NO))
    move = QDragMoveEvent(pos, ALL, mime, LEFT, NO)
    widget.dragMoveEvent(move)
    if let_go:
        widget.dropEvent(QDropEvent(QPointF(pos), ALL, mime, LEFT, NO))
        app.processEvents()
    return move, mime


tab.close_contents()
spin(ready)
note = make("Notes/note.md")
move, _mime = drop(view, spot(taxes), [note], let_go=False)
check(move.isAccepted() and move.dropAction() == Qt.DropAction.LinkAction and view.drop_on == taxes and
      view._drop_hint.text().startswith("Link “note.md” into the Pod"), "over a card: linked into that Pod")
window.grab()
drop(view, spot(taxes), [note])
check(spin(lambda: card(taxes).links == 2) and os.path.isfile(note) and os.path.islink(os.path.join(taxes, "note.md")), "...and so it is; the file stays")
move, _mime = drop(view, spot(gone), [note], let_go=False)
check(not move.isAccepted() and view._drop_hint.text() == "This folder is gone", "not into one that isn't there")
asked_for: list = []
dialogs.ask_name_and_folder = lambda parent, title, message, name, folder: (asked_for.append((message, folder)), ("Fresh", os.path.join(home, "Desktop")))[1]
corner = QPoint(view.viewport().width() - 4, view.viewport().height() - 4)
move, _mime = drop(view, corner, [note, photo], let_go=False)
check(move.isAccepted() and view.drop_on == NEW and view._drop_hint.text() == "Start a Pod with 2 items", "beside them: a new Pod")
drop(view, corner, [note, photo])
fresh = os.path.join(home, "Desktop", "Fresh")
check(spin(lambda: fresh in tab._cards and card(fresh).links == 2) and "these 2 items" in asked_for[0][0], "...which asks for its name")
check(view.selected_paths() == [fresh] and tab.is_open() and ctx.commands.active_tab().path != fresh, "it is picked, and stays in this window")
move, _mime = drop(view, spot(NEW), ["sftp://host/x"], let_go=False)
check(not move.isAccepted(), "a file on a server can't be linked")
view.dragLeaveEvent(QDropEvent(QPointF(0, 0), ALL, QMimeData(), LEFT, NO))
check(view.drop_on is None, "nothing is lit up any more")
drop(contents, QPoint(50, 50), [make("Notes/two.md")])
check(spin(lambda: card(fresh).links == 3), "dropped on the panel: into its Pod")
ctx.commands._clipboard_files = lambda: ([make("Notes/three.md")], False)
contents.table.setFocus()
QTest.keyClick(contents.table, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
check(spin(lambda: card(fresh).links == 4), "Ctrl+V: into the Pod on show")
dialogs.ask_name_and_folder = lambda parent, title, message, name, folder: ("Bare", os.path.join(home, "Desktop"))
click(NEW)
bare = os.path.join(home, "Desktop", "Bare")
check(spin(lambda: bare in tab._cards and card(bare).info is not None) and says(card(bare)).text == "Nothing in it yet" and contents.card is card(bare),
      "a click on the last card makes an empty one")
QFileDialog.getOpenFileNames = lambda *a, **k: ([note], "")
contents.add_btn.click()
check(spin(lambda: card(bare).links == 1 and model.rowCount() == 1), "Add files…")
opened_files: list = []
real_open, ctx.commands.open_files = ctx.commands.open_files, lambda paths: opened_files.extend(paths)
contents.table.setFocus()
contents.table.selectRow(0)
QTest.keyClick(contents.table, Qt.Key.Key_Return)
check(opened_files == [os.path.join(bare, "note.md")], "Enter opens a file in the list")
ctx.commands.open_files = real_open

print("the menus")


def texts(menu):
    return [a.text() for a in menu.actions() if a.text()]


menus: list = []
ctx.commands.show_context_menu = lambda tab, pos, entries, own=None, keep=False: menus.append(texts(build_item_menu(ctx, tab, entries, own, keep)))
tab.show_pod_menu(QPoint(5, 5), [card(launch)])
check({"Add files…", "Take off this list", "Properties"} <= set(menus[-1]), "a Pod: its own actions, and those every folder has")
tab.show_pod_menu(QPoint(5, 5), [card(gone)])
check("Look for it…" in menus[-1] and "Properties" not in menus[-1], "one that is gone: only what can be done with it")
contents._fill_more()
check({"Add a folder…", "Show in its folder", "Delete Pod…"} <= set(texts(contents.more_menu)), "“More”, in the panel")
os.remove(note)
tab.check_again()
check(spin(lambda: ready() and card(bare).needs_a_look), "F5 reads them all again")
contents._menu(contents.table.visualRect(model.index(0, 1)).center())
check(menus[-1][0] == "Look for it…", "a link that leads nowhere: looking for its original")
view.menu_wanted.emit(view.viewport().mapToGlobal(corner))
check(menus[-1] == ["New Pod…", "Check them all again"], "beside the cards")
picked = view.selected_paths()
click(launch, Qt.MouseButton.RightButton)
check(view.selected_paths() == picked and contents.card is card(bare), "a right-click picks no other card")
ctx.commands.active_tab().navigate(home)
folder_menu = texts(build_item_menu(ctx, ctx.commands.active_tab(), [FileEntry("Launch", launch, os.path.dirname(launch), True)]))
check("Show in Pods" in folder_menu, "a Pod in a folder: its menu leads here")

print("keeping up")
ctx.watcher.interval_ms = 250
ctx.watcher.start()
tab.restore({"show": taxes})
spin(ready)
main_tab = ctx.commands.active_tab()
ctx.commands.rename_to(main_tab, taxes, "Tax papers")
renamed = os.path.join(home, "Documents", "Tax papers")
check(spin(lambda: renamed in tab._cards and taxes not in tab._cards) and spin(lambda: contents.card.path == renamed), "a Pod renamed: the panel stays with it")
check(spin(lambda: ctx.pods.seen(renamed).get("links") == 2), "...and what is known of it")
os.symlink(photo, os.path.join(renamed, "photo.jpg"))
check(spin(lambda: card(renamed).links == 3, 6), "a link another program made is noticed")
ctx.commands.delete([renamed])
check(spin(lambda: renamed not in tab._cards) and contents.isHidden() and os.path.isfile(there), "a Pod deleted: its card goes, and the panel with it")
elsewhere = os.path.join(home, "Desktop", "Beach, moved")
os.rename(beach, elsewhere)
check(spin(lambda: card(beach).info.state == "missing", 6), "one that another program moved is gone")
asked.clear()
lost_module.LostDialog.exec = answer(asked, lambda one: (setattr(one, "now", elsewhere), setattr(one, "ticked", True)))
tab.look_for_pod(card(beach))
check(spin(lambda: elsewhere in tab._cards and beach not in tab._cards and card(elsewhere).links == 6), "...and here it is again")
view.pressed_button.emit(gone)
check(spin(lambda: gone not in tab._cards) and "not listed any more" in said[-1], "“Forget it”")
tab.forget([elsewhere, launch])
found_text: list = []
dialogs.confirm = lambda parent, title, text, ok: (found_text.append(text), True)[1]
tab.look_for_pods([home])
check(spin(lambda: {elsewhere, launch} <= set(tab._cards)) and "2 Pods" in found_text[0] and tab.progress_row.isHidden(), "“Look for Pods” finds those that aren't listed")
dialogs.info = lambda parent, title, text: found_text.append(text)
indexes = ctx.search.indexes
indexes.build(home, CancelToken())
read, pod_finder._read = pod_finder._read, None                       # (nothing is read)
from_index = pod_finder.find_named([MARKER, "photo.jpg"], [home], indexes)
check(sorted(e.parent for e in from_index[MARKER]) == pod_finder.find_pods([home], indexes) and elsewhere in pod_finder.find_pods([home], indexes) and
      [e.path for e in from_index["photo.jpg"]] == [photo], "with an index for Search no folder is read")
pod_finder._read = read
tab.look_for_pods([home])
check(spin(lambda: len(found_text) == 2) and "no other Pods" in found_text[1], "...and says so when there are none")

print("on a drive that isn't connected")
stick = os.path.join(holder, "Stick", "Music mix")
shutil.copytree(launch, stick, symlinks=True)
real_drives = Drives
from explorer.ui.pods import tab as tab_module  # noqa: E402
tab_module.Drives = lambda: real_drives(mounted=[], holders=[holder], always=[])
ctx.pods.add(stick)
check(spin(lambda: ready() and stick in tab._cards and card(stick).links == 3), "a Pod on a USB drive")
os.symlink(os.path.join(holder, "Stick", "x"), os.path.join(launch, "x"))
tab._save()
os.rename(os.path.join(holder, "Stick"), os.path.join(root, "pulled out"))
ctx.bus.publish(Topics.DEVICES_CHANGED, old=[], new=[])
check(spin(lambda: ready() and card(stick).not_connected and card(launch).not_connected), "the drive is pulled out")
check(says(card(stick)).text == "Stick is not connected" and card(stick).links == 3 and not card(stick).needs_a_look, "nothing is wrong with it: it is known what was in it")
tab.restore({"show": stick})
check(contents.trouble.kind == "away" and "3 links" in contents.trouble.why.text(), "...the panel says when it was seen last")
tab.restore({"show": launch})
check("1 original is on it" in contents.trouble.why.text() and says(card(launch)).mark == "plug", "a link to something on that drive")
tab.filters.buttons["away"].click()
check(set(shown()) == {"Music mix", "Launch"}, "those that wait for a drive")
tab.filters.buttons["all"].click()
window.grab()
os.rename(os.path.join(root, "pulled out"), os.path.join(holder, "Stick"))
ctx.bus.publish(Topics.DEVICES_CHANGED, old=[], new=[])
check(spin(lambda: ready() and not card(stick).not_connected and not card(launch).not_connected), "it is back")

print("options, and elsewhere")
high = view.card_height()
ctx.settings.set("pods.previews", False)
check(view.card_height() < high and view.gridSize().height() < high, "without pictures the cards are lower")
ctx.settings.set("pods.previews", True)
ctx.settings.set("pods.sizes", "never")
tab.refresh()
check(spin(ready) and tab._sizing is None and not tab.folder_sizes, "how big they are: never worked out")
ctx.settings.set("pods.sizes", "local")
far, ctx.commands.is_network_location = ctx.commands.is_network_location, lambda path: path.startswith(site)
tab.refresh()
check(spin(lambda: ready() and card(launch).seen.get("whole") is False), "a folder on a network drive isn't read for it")
check(cards_module.size_text(card(launch).seen).startswith("over "), "...so it is more than that")
ctx.settings.set("pods.sizes", "all")
tab.refresh()
check(spin(lambda: ready() and card(launch).seen.get("whole") is True), "unless you want it to be")
ctx.commands.is_network_location = far
before = card(launch).size
make("Work/site/more.js", 5000)
ctx.bus.publish(Topics.FS_CHANGED, paths=[site])
check(spin(lambda: ready() and card(launch).size == before + 5000), "something new in a linked folder: worked out again")
tab.restore({"show": launch})
state = tab.get_state()
ctx.utilities.toggle(tab)
check(spin(lambda: ctx.commands.active_tab() is tab) and tab.is_open(), "“Open as tab”: the same, in the main window")
tab.contents.table.setFocus()
model.item_at(0)
tab.contents.table.selectRow(0)
check([e.path for e in tab.selected_entries()] == [model.item_at(0).entry.path], "the keys for files work on what is picked in the list")
ctx.commands.open_pods()
check(sum(t.KIND == "pods" for t in ctx.commands.all_tabs()) == 1, "there is one of it")
tab.panel.close_tab(tab)
ctx.settings.set("utilities.pods", "tab")
ctx.commands.open_pods(show=launch)
tab = ctx.commands._open_now("pods")
check(spin(lambda: tab.is_open() and tab.contents.card.path == launch and tab.contents.width() == round(tab.splitter.width() * 0.46)) and ctx.commands.active_tab() is tab and state["show"] == launch,
      "it opens as a tab if Settings says so, with the Pod that was asked for")
check(card(launch).seen.get("size") == before + 5000, "what was worked out before is there at once")
tab.panel.close_tab(tab)
spin(timeout=0.3)
main.close()
shutil.rmtree(root, ignore_errors=True)
print("\nPODS WINDOW TESTS PASSED")
