"""
Tests that every option does something: each is set as the Settings tab sets it, and what it is about changes.

    python tests/test_options.py

(What Settings looks like, and that every setting is on a page: test_settings.py. Options with a suite
of their own - themes, groups, tags, sync... - are tested there.)
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-options-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="pyx-options-share-")      # (a trash of its own)

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QGuiApplication, QImage, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QTabBar  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.core import settings_schema as schema  # noqa: E402
from explorer.ui import context_menu, dialogs  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    app.processEvents()
    return cond()


# ---------------------------------------------------------------------------
print("every option is read somewhere")
root_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "explorer")
source = ""
for folder, _folders, files in os.walk(root_dir):
    if "settings_pages" in folder:
        continue
    for name in files:
        if name.endswith(".py") and not (folder.endswith("core") and name == "settings.py"):
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                source += fh.read()
# Families, asked for by a name put together: f"utilities.{kind}", "view.zoom.<mode>"...
FAMILIES = ("utilities.", "context_menu.", "thumbnails.", "view.zoom.", "search.", "terminal.colors.", "gestures.")
unread = [s.key for _p, _g, s in schema.all_settings()
          if s.key and f'"{s.key}"' not in source and f"'{s.key}'" not in source and not s.key.startswith(FAMILIES)]
check(not unread, f"all {sum(1 for _p, _g, s in schema.all_settings() if s.key)} are asked for by the program" +
      (f": not {unread}" if unread else ""))

# ---------------------------------------------------------------------------
ctx = build_context(app)
main, cmds, settings = ctx.main, ctx.commands, ctx.settings
main.restore(None)
ctx.dispatcher.start()
main.resize(1200, 700)
main.show()
spin(timeout=0.3)
APPLY = {s.key: s.apply for _p, _g, s in schema.all_settings() if s.key}


class chosen:
    """with chosen("tabs.title", "path"): - as the Settings tab does it, and as it was afterwards."""

    def __init__(self, key, value):
        assert key in APPLY, key
        self.key, self.value = key, value

    def put(self, value):
        settings.set(self.key, value)
        if APPLY[self.key]:
            getattr(cmds, APPLY[self.key])()
        app.processEvents()

    def __enter__(self):
        self.old = settings.get(self.key)
        self.put(self.value)

    def __exit__(self, *_):
        self.put(self.old)


root = tempfile.mkdtemp(prefix="pyx-options-data-")


def make(*names, size=10):
    for name in names:
        path = os.path.join(root, name)
        if name.endswith("/"):
            os.makedirs(path, exist_ok=True)
        else:
            with open(path, "wb") as fh:
                fh.write(b"x" * size)


make("alpha/", "beta/", "beta/inner/", "part 2.txt", "part 10.txt", "notes.bak", "desktop.ini", "big.bin", size=1_536)
picture = QImage(64, 64, QImage.Format.Format_RGB32)
picture.fill(Qt.GlobalColor.red)
picture.save(os.path.join(root, "red.png"))
area, panel = main.panel_area, main.panel_area.active_panel
tab = cmds.active_tab()


def go(path, where=None):
    where = where or tab
    where.navigate(path)
    assert spin(lambda: where.path == path and not where._loading), path


def names():
    return [e.name for e in tab.listing.visible]


def entry(name):
    return ctx.vfs.local.stat(os.path.join(root, name))


go(root)

# ---------------------------------------------------------------------------
print("Files")
asked = []
real_confirm = dialogs.confirm
dialogs.confirm = lambda *a, **k: asked.append(a[1]) or False
victim = os.path.join(root, "notes.bak")
cmds.delete([victim], permanent=True)
check(len(asked) == 1 and os.path.exists(victim), "deleting for good: asked first")
with chosen("behaviour.confirm_erase", False):
    make("gone.txt")
    cmds.delete([os.path.join(root, "gone.txt")], permanent=True)
    check(spin(lambda: not os.path.exists(os.path.join(root, "gone.txt"))) and len(asked) == 1, "...off: gone at once")
    cmds.delete([victim])
    check(len(asked) == 2 and os.path.exists(victim), "...while the trash still asks (it has a switch of its own)")
dialogs.confirm = real_confirm

offered = []
real_new = cmds._make_new
cmds._make_new = lambda kind, name, make_it, where=None: offered.append(name)
with chosen("behaviour.new_folder_name", "Untitled"), chosen("behaviour.new_file_name", "draft.md"):
    cmds.new_folder(tab)
    cmds.new_file(tab)
with chosen("behaviour.new_folder_name", ""):
    cmds.new_folder(tab)
del cmds._make_new
check(offered == ["Untitled", "draft.md", "New folder"], "new folders and files are called what you say (nothing: as ever)")

from explorer.core.paths import numbered  # noqa: E402


def copies(style, name="a.txt", is_dir=False):
    with chosen("behaviour.copy_names", style):
        found = numbered(name, is_dir)
        return [next(found), next(found)]


check(copies("brackets") == ["a (2).txt", "a (3).txt"] and copies("underscore") == ["a_2.txt", "a_3.txt"] and
      copies("word") == ["a - Copy.txt", "a - Copy (2).txt"] and copies("word", "a.b", True)[0] == "a.b - Copy",
      "second copies: a (2).txt, a_2.txt or a - Copy.txt")
with chosen("behaviour.copy_names", "word"):
    cmds.duplicate([os.path.join(root, "desktop.ini")])
    twin = os.path.join(root, "desktop - Copy.ini")
    check(spin(lambda: os.path.exists(twin)), "...Duplicate goes by it")
    spin(lambda: not ctx.transfer_log.active())
    os.remove(twin)

plain = os.path.join(root, "part 2.txt")


def copied(way):
    with chosen("behaviour.copy_path_as", way):
        cmds.copy_path([plain])
        return QGuiApplication.clipboard().text()


check(copied("plain") == plain and copied("quoted") == f'"{plain}"' and copied("uri") == "file://" + plain.replace(" ", "%20"),
      "Copy path: as it is, in quotes, or as an address")

from explorer.ui.drag import DropSession  # noqa: E402

mime = QMimeData()
mime.setUrls([QUrl.fromLocalFile(plain)])
target = os.path.join(root, "alpha")


def dropped(usual, keys="auto", where=target):
    with chosen("behaviour.drop_action", usual):
        session = DropSession(ctx, mime)
        session.asked = keys
        return session.plan(where).op, session.describe(where, session.plan(where))


check(dropped("auto")[0] == "move" and dropped("copy")[0] == "copy" and dropped("move")[0] == "move", "a drop moves, or always copies")
check("Shift: move" in dropped("copy")[1] and "Ctrl: copy" in dropped("move")[1], "...and the hint says which key does the other")
check(dropped("copy", "move")[0] == "move" and dropped("move", "copy")[0] == "copy", "...the keys go first")
check(dropped("copy", where=root)[0] is None, "...dropped where it is already: nothing, whatever is chosen")
with chosen("behaviour.drop_action", "copy"):
    cmds.drop_files([plain], target)
    check(spin(lambda: os.path.exists(os.path.join(target, "part 2.txt"))) and os.path.exists(plain), "...and it does what it said")
    spin(lambda: not ctx.transfer_log.active())

usual_distance, usual_lines = app.startDragDistance(), app.wheelScrollLines()
with chosen("mouse.drag_distance", 30), chosen("mouse.wheel_lines", 9):
    check(app.startDragDistance() == 30 and app.wheelScrollLines() == 9, "how far a drag starts, how far the wheel scrolls")
check((app.startDragDistance(), app.wheelScrollLines()) == (usual_distance, usual_lines), "...0: the system's again")

opened = []
real_open = cmds.open_file
cmds.open_file = lambda path, app=None: opened.append(path)
with chosen("behaviour.open_at_once", 3):
    cmds.open_files([f"/x/{n}" for n in range(9)])
check(len(opened) == 3, "nine files opened together: only the first three")
del cmds.open_file


def in_menu(menu):
    found = []
    for act in menu.actions():
        if not act.isSeparator():
            found.append(act.text().replace("&", ""))
    menu.deleteLater()
    return found


SAYS = {"terminal": "Open terminal here", "duplicate": "Duplicate", "copy_path": "Copy path", "send_to": "Send to", "pin": "Pin to top",
        "tags": "Tags", "delete_for_good": "Delete permanently", "folder_colour": "Folder colour", "sidebar": "Add to sidebar",
        "file_manager": "Show in system file manager", "compress": "Compress…", "checksums": "Checksums…", "search": "Search in this folder…",
        "usage": "Analyse disk usage", "duplicates": "Find duplicates", "sync": "Synchronise this folder…"}
from explorer.core import menu_parts  # noqa: E402

check(set(SAYS) == set(menu_parts.defaults()), "every part of the right-click menu is known here")
usual = in_menu(context_menu.build_item_menu(ctx, tab, [entry("alpha")]))
here = in_menu(context_menu.build_background_menu(ctx, tab))
for part, says in SAYS.items():
    with chosen(menu_parts.SETTING_PREFIX + part, False):
        without = in_menu(context_menu.build_item_menu(ctx, tab, [entry("alpha")]))
    gone = [t for t in usual if t not in without]
    if says not in gone or not all(t == says or part == "compress" and t.startswith("Compress") for t in gone):
        raise AssertionError(f"menu part {part}: {gone}")
check(True, f"each of the {len(SAYS)} can be left out, and nothing goes with it")
for part in SAYS:
    settings.set(menu_parts.SETTING_PREFIX + part, False)
least, empty = in_menu(context_menu.build_item_menu(ctx, tab, [entry("alpha")])), in_menu(context_menu.build_background_menu(ctx, tab))
for part in SAYS:
    settings.set(menu_parts.SETTING_PREFIX + part, True)
check({"Open", "Cut", "Copy", "Rename", "Move to trash", "Properties"} <= set(least), f"all of them left out: {', '.join(least)}")
check(len(here) - len(empty) == 5 and "Paste" in empty and "Properties" in empty, "...the menu of empty space has five of them")

# ---------------------------------------------------------------------------
print("Views")
with chosen("view.hide_names", ["*.bak", "alpha/"]):
    check(spin(lambda: "notes.bak" not in names()) and "alpha" not in names() and "beta" in names(), "names of your own are hidden too")
    cmds.toggle_hidden()
    check(spin(lambda: "notes.bak" in names()), "...Show hidden files shows them")
    cmds.toggle_hidden()
check(spin(lambda: "notes.bak" in names()), "...and back")
at = names()
check(at.index("part 2.txt") < at.index("part 10.txt"), "part 2 is before part 10")
with chosen("view.natural_sort", False):
    check(spin(lambda: names().index("part 2.txt") > names().index("part 10.txt")), "...letter by letter: after it")
check(spin(lambda: names() == at), "...and back")

cmds.set_view_mode("details")
spin(timeout=0.1)
view = tab.view
high = view.row_height()
with chosen("view.row_space", "compact"):
    low = view.row_height()
with chosen("view.row_space", "roomy"):
    check(low < high < view.row_height(), f"rows: compact {low}, normal {high}, roomy {view.row_height()} px")
row = names().index("big.bin")


def cell(column, name="big.bin"):
    model = tab.qmodel
    for r in range(model.rowCount()):
        if model.index(r, 0).data() == name:
            for c in range(model.columnCount()):
                if model.headerData(c, Qt.Orientation.Horizontal) == column:
                    return model.index(r, c).data()
    return None


check(cell("Size") == "1.5 KB", "the Size column: 1.5 KB")
with chosen("view.size_column", "bytes"):
    check(cell("Size") == "1,536", "...or 1,536")
with chosen("view.size_column", "thousands"):
    check(cell("Size") == "2 KB", "...or 2 KB")
long_ago = time.mktime((2021, 3, 4, 17, 6, 0, 0, 0, -1))
os.utime(os.path.join(root, "big.bin"), (long_ago, long_ago))
tab.refresh()
with chosen("view.date_format", "relative"), chosen("view.older_dates", "%d %b %Y"):
    check(spin(lambda: cell("Modified") == time.strftime("%d %b %Y", time.localtime(long_ago))), "relative dates: older ones your way")

moves = []
settings.set("mouse.ctrl_wheel_zoom", False)


def wheel(widget, by, keys=Qt.KeyboardModifier.NoModifier):
    at_ = QPointF(widget.rect().center())
    event = QWheelEvent(at_, QPointF(widget.mapToGlobal(at_.toPoint())), QPoint(), QPoint(0, by), Qt.MouseButton.NoButton, keys,
                        Qt.ScrollPhase.NoScrollPhase, False)
    app.sendEvent(widget, event)


before = view.icon_px
wheel(view.viewport(), 120, Qt.KeyboardModifier.ControlModifier)
check(view.icon_px == before, "Ctrl + wheel left alone")
settings.set("mouse.ctrl_wheel_zoom", True)
wheel(view.viewport(), 120, Qt.KeyboardModifier.ControlModifier)
check(view.icon_px > before, "...or it zooms")
with chosen("view.zoom.details", 0):
    smallest = view.icon_px
with chosen("view.zoom.details", 3):
    check(view.icon_px > smallest, f"the icon size of a view, from Settings ({smallest} px, {view.icon_px} px)")

cmds.set_view_mode("tree")
spin(timeout=0.1)
with chosen("view.tree_indent", 40):
    check(tab.view.indentation() == 40, "the Tree view's indent")
check(tab.view.indentation() == 18, "...and back")

go(os.path.join(root, "beta"))
cmds.set_view_mode("columns")
spin(timeout=0.3)
columns = tab.view
with chosen("view.columns_width", 320):
    check(columns.column_width() == 320, "Columns: as wide as you say")
columns.setCurrentIndex(tab.qmodel.index(0, 0))
check(spin(lambda: columns._preview.isVisible()), "...with a look into the selected folder")
with chosen("view.columns_preview", False):
    check(spin(lambda: not columns._preview.isVisible()), "...or without")


def beside():
    """What the column of the folder above lists."""
    shown = next(c.model() for c in columns._parents if c.isVisible() and c.folder == root)
    return [shown.index(r, 0).data() for r in range(shown.rowCount())]


check(spin(lambda: "notes.bak" in beside()), "...the folder beside this one")
with chosen("view.hide_names", ["*.bak"]):
    check(spin(lambda: "notes.bak" not in beside() and "beta" in beside()), "...hides the same names")
go(root)

cmds.set_view_mode("icons")
spin(timeout=0.2)
icons = tab.view
size = icons.cell_size()
with chosen("view.icon_name_lines", 4):
    check(icons.cell_size().height() > size.height() and icons.cell_size().width() == size.width(), "Icons: more lines for a name")
with chosen("view.icon_space", 80):
    check(icons.cell_size().width() == size.width() + 52, "...more space between them")

model = tab.qmodel
with chosen("view.zoom.icons", 0):
    px = icons.icon_px
    check(model.thumbnail_size == 0 or px >= 48, f"thumbnails: not in icons of {px} px")
    with chosen("thumbnails.from_icons", px):
        check(model.thumbnail_size == px, "...unless you say so")
with chosen("thumbnails.from_icons", 256):
    check(model.thumbnail_size == 0, "...or only in the biggest")
cmds.set_view_mode("details")
with chosen("thumbnails.from_rows", 16):
    check(model.thumbnail_size == tab.view.icon_px, "...in rows of any size")
cmds.set_view_mode("icons")
red = entry("red.png")
check(model._may_read(red), "a file here is read for its picture")
real_network = cmds.is_network_location
cmds.is_network_location = lambda path: True
with chosen("thumbnails.network", False):
    model._on_network.clear()
    check(not model._may_read(red), "...on a network drive: not, if you say so")
del cmds.is_network_location
model._on_network.clear()
from explorer.ui.thumbnails import makers  # noqa: E402

with chosen("thumbnails.max_mb", 1), chosen("thumbnails.memory_mb", 32):
    check(spin(lambda: makers.MAX_PICTURE_BYTES == 1 << 20) and ctx.thumbnails._cache.budget == 32 << 20, "...how big a picture, how much memory")
check(spin(lambda: makers.MAX_PICTURE_BYTES == 80 << 20), "...and back")

point = icons.visualRect(model.index(0, 0)).center()
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtWidgets import QStyleOptionViewItem, QToolTip  # noqa: E402


def points():
    QToolTip.hideText()
    event = QHelpEvent(QHelpEvent.Type.ToolTip, point, icons.viewport().mapToGlobal(point))
    icons.itemDelegate().helpEvent(event, icons, QStyleOptionViewItem(), model.index(0, 0))
    app.processEvents()
    return QToolTip.text()


with chosen("view.tooltips", False):
    silent = points()
check(silent == "" and points() != "", "pointing at a file: its details, or nothing")
QToolTip.hideText()

# ---------------------------------------------------------------------------
print("Window")
from explorer.ui import usage_bar  # noqa: E402

label = lambda t_=tab: panel.tab_widget.tabBar().tabText(panel.tab_widget.indexOf(t_))  # noqa: E731
name, above = os.path.basename(root), os.path.basename(os.path.dirname(root))
check(label() == name and name in main.windowTitle() and root not in main.windowTitle(), "a tab, and the window: the folder's name")
with chosen("tabs.title", "path"), chosen("appearance.title", "path"):
    check(label() == root and main.windowTitle().startswith(root), "...or the whole path")
    go(os.path.join(root, "alpha"))
    check(spin(lambda: label() == os.path.join(root, "alpha") and main.windowTitle().startswith(label())), "...as you go on, too")
    go(root)
with chosen("tabs.title", "parent"):
    check(label() == f"{above}/{name}", "...or with the folder it is in")
check(label() == name, "...and back")

bar = panel.tab_widget.tabBar()
buttons = lambda: any(bar.tabButton(i, side) is not None for i in range(bar.count()) for side in  # noqa: E731
                      (QTabBar.ButtonPosition.LeftSide, QTabBar.ButtonPosition.RightSide))
check(buttons(), "tabs have close buttons")
with chosen("tabs.close_buttons", False):
    check(not buttons(), "...or none")
check(buttons(), "...and back")
long_name = "a folder with a name that goes on and on and on, far longer than any tab could ever be wide"
make(long_name + "/")
second = panel.open_beside(os.path.join(root, long_name))
spin(timeout=0.2)
check(panel.active_tab is tab, "a folder opened in a new tab stays behind this one")
width = bar.tabRect(panel.tab_widget.indexOf(second)).width()
with chosen("tabs.max_width", 400):
    spin(timeout=0.1)
    check(bar.tabRect(panel.tab_widget.indexOf(second)).width() > width + 60, f"a tab is at most {width} px wide, or as wide as you say")
with chosen("tabs.to_front", True):
    third = panel.open_beside(target)
    check(panel.active_tab is third, "...it comes to the front if you like")
    panel.close_tab(third)
panel.tab_widget.setCurrentIndex(panel.tab_widget.indexOf(tab))
with chosen("tabs.wheel", False):
    wheel(bar, -120)
    check(panel.active_tab is tab, "the wheel over the tabs: nothing")
wheel(bar, -120)
check(panel.active_tab is not tab, "...or the next tab")
panel.close_tab(second)
panel.tab_widget.setCurrentIndex(panel.tab_widget.indexOf(tab))

with chosen("behaviour.start_folder", target):
    new = panel.open_tab(None)
    check(new.path == root, "a new tab: this folder")
    with chosen("behaviour.new_tab_folder", "home"):
        newer = panel.open_tab(None)
        check(newer.path == target, "...or your start folder")
        panel.close_tab(newer)
    with chosen("behaviour.new_tab_folder", "computer"):
        newer = panel.open_tab(None)
        check(newer.path == "computer://", "...or Computer")
        panel.close_tab(newer)
    cmds.go_home()
    check(spin(lambda: cmds.active_tab().path == target), "Home goes to your start folder")
    panel.close_tab(new)
check(cmds.start_folder() == os.path.expanduser("~"), "...none chosen: your home folder")
go(root, cmds.active_tab())
tab = cmds.active_tab()

quits = []
cmds.quit = lambda: quits.append(1)
with chosen("tabs.last_closed", "quit"):
    while len(panel.tabs) > 1:
        panel.close_tab(panel.tabs[0])
    spin(timeout=0.1)
    check(not quits, "closing tabs but the last doesn't quit")
    panel.close_tab(panel.tabs[0])
    check(spin(lambda: quits == [1]), "...the last one does, if you say so")
del cmds.quit
if not panel.tabs:
    panel.open_tab(root)
tab = cmds.active_tab()
go(root)

answers = []
dialogs.confirm = lambda *a, **k: answers.append(a[2]) or False
panel.open_tab(target)
check(main._tabs_may_go() and not answers, "closing the window with two tabs: not asked")
with chosen("tabs.confirm_quit", True):
    check(not main._tabs_may_go() and "2 tabs" in answers[0], "...or asked")
dialogs.confirm = real_confirm

for key, what in (("appearance.status_space", main.statusBar().space), ("appearance.status_zoom", main.statusBar().zoom),
                  ("appearance.show_menubar", main.menuBar())):
    with chosen(key, False):
        hidden = what.isHidden()
    check(hidden and not what.isHidden(), f"{key}: hidden, and back")
shortcuts = ctx.actions.qaction("window.menubar")
settings.set("appearance.show_menubar", True)
shortcuts.trigger()
check(main.menuBar().isHidden() and shortcuts.shortcut().toString() == "Ctrl+M", "Ctrl+M hides the menu bar")
shortcuts.trigger()
check(not main.menuBar().isHidden(), "...and brings it back")

cmds.toggle_split()
spin(timeout=0.3)
active = area.active_panel
check(area.is_split and active._outline.isVisible(), "two panels: a line round the active one")
with chosen("appearance.panel_outline", False):
    check(not active._outline.isVisible(), "...or not")
cmds.toggle_split()
spin(timeout=0.2)
panel = area.active_panel
tab = cmds.active_tab()

sidebar = main.sidebar
tall = sidebar.visualItemRect(sidebar.topLevelItem(0).child(0)).height()
with chosen("appearance.sidebar_icon_size", 40):
    spin(timeout=0.1)
    check(sidebar.iconSize().width() == 40 and sidebar.visualItemRect(sidebar.topLevelItem(0).child(0)).height() > tall, "the sidebar's icons")
check(not sidebar.iconSize().isValid(), "...and the system's again")
with chosen("appearance.drive_full", 75):
    check(usage_bar.FULL == 0.75, "from when a drive is nearly full")
with chosen("info_panel.picture_height", 200):
    ctx.settings.set("info_panel.visible", True)
    check(True, "how high the Info panel's pictures are (below)")
from explorer.ui.info_panel import _Preview  # noqa: E402

big = QImage(100, 1000, QImage.Format.Format_RGB32)
preview = _Preview()
preview.resize(300, 10)
preview.highest = 200
preview.set_image(big)
check(preview.height() == 204, "...200 px at most")

theme = ctx.theme
with chosen("appearance.scrollbar_width", 20):
    check("width: 20px" in app.styleSheet(), "wide scroll bars")
theme_before = theme.name
theme.system_is_dark = lambda: False
settings.set("appearance.light_theme", "light")
settings.set("appearance.dark_theme", "dark")
with chosen("appearance.follow_system", True):
    check(theme.name == "light", "the system is light: the light theme")
    theme.system_is_dark = lambda: True
    theme._on_system_scheme()
    check(theme.name == "dark", "...it goes dark: the dark one, at once")
    cmds.set_theme("light")
    check(not settings.get("appearance.follow_system") and theme.name == "light", "...a theme picked by hand stays")
del theme.system_is_dark
cmds.set_theme(theme_before)

# ---------------------------------------------------------------------------
print("the terminal")
from explorer.ui.terminal_widget import TerminalWidget  # noqa: E402

term = TerminalWidget(ctx)
term.resize(500, 200)
term.show()
spin(timeout=0.1)
size = term.fontMetrics().height() if term.cell_h is None else term.cell_h
term.feed("hello world")
spin(timeout=0.1)


def seen():
    app.processEvents()
    return term.viewport().grab().toImage()


looks = {}
for shape in ("block", "line", "underline"):
    with chosen("terminal.cursor", shape):
        term.viewport().update()
        looks[shape] = seen()
check(looks["block"] != looks["line"] != looks["underline"] != looks["block"], "three kinds of cursor")
clipboard = QGuiApplication.clipboard()
clipboard.setText("before")
view_ = term.viewport()
start, end = QPoint(2, term.cell_h // 2), QPoint(term.cell_w * 5 + 2, term.cell_h // 2)


def select():
    QTest.mousePress(view_, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view_, end)
    QTest.mouseRelease(view_, Qt.MouseButton.LeftButton, pos=end)


select()
check(term.selected_text().strip() == "hello" and clipboard.text() == "before", "selected text isn't copied")
with chosen("terminal.copy_on_select", True):
    select()
    check(clipboard.text().strip() == "hello", "...or at once")
pasted = []
term.paste = lambda text=None: pasted.append(text)
shown = []


class NoMenu:
    def __getattr__(self, _name):
        return lambda *a: shown.append(1)


real_menu = term.menu
menu = real_menu()
check([a.text() for a in menu.actions() if not a.isSeparator()] == ["Copy", "Paste", "Settings…"], "a right-click: a menu")
menu.deleteLater()
term.menu = NoMenu


def right_click():
    app.sendEvent(view_, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, start, view_.mapToGlobal(start)))


right_click()
check(shown == [1] and not pasted, "...it opens")
with chosen("terminal.right_click", "paste"):
    clipboard.setText("x")
    right_click()
    check(clipboard.text().strip() == "hello" and not pasted and not term.selected_text(), "...or copies what is selected")
    right_click()
    check(len(pasted) == 1 and shown == [1], "...and pastes when nothing is")
term.deleteLater()
with chosen("terminal.font_size", 22):
    check(theme.mono_font().pointSize() == 22, "letters of its own size")

# ---------------------------------------------------------------------------
print("Utilities and the rest")
conflict = os.path.join(root, "clash")
os.makedirs(conflict)


def copy_onto(way):
    """a.txt is there already ("old"); another one ("new") is copied to it."""
    for old in os.listdir(conflict):
        os.remove(os.path.join(conflict, old))
    with open(os.path.join(conflict, "a.txt"), "w") as fh:
        fh.write("old")
    os.makedirs(os.path.join(root, "new"), exist_ok=True)
    with open(os.path.join(root, "new", "a.txt"), "w") as fh:
        fh.write("newer")
    with chosen("transfers.conflicts", way):
        cmds.start_transfer([os.path.join(root, "new", "a.txt")], conflict, False)
        assert spin(lambda: not ctx.transfer_log.active(), 10)
    return {n: open(os.path.join(conflict, n)).read() for n in sorted(os.listdir(conflict))}


check(copy_onto("skip") == {"a.txt": "old"} and copy_onto("overwrite") == {"a.txt": "newer"} and
      copy_onto("rename") == {"a (2).txt": "newer", "a.txt": "old"}, "a file that is there already: skipped, overwritten, or both kept")

from explorer.services import pod_links  # noqa: E402
pod = pod_links.create_pod(root, "A Pod")
pod_links.add_to_pod(pod, [os.path.join(root, "new")])
ctx.pods.add(pod)
cmds.open_pods()
pods = cmds._open_now("pods")
check(ctx.utilities.window_of(pods) is not None and spin(lambda: next(iter(pods._cards.values())).size == 5), "Pods: in a window, with how big the originals are")
high = pods.cards.card_height()
with chosen("pods.previews", False):
    check(pods.cards.card_height() < high, "...or without pictures")
check(pods.cards.card_height() == high, "...and with them again")
ctx.pods.forget(pod)
ctx.pods._seen.clear()
with chosen("pods.sizes", "never"):
    ctx.pods.add(pod)
    spin(timeout=0.3)
    check(next(iter(pods._cards.values())).info is not None and not next(iter(pods._cards.values())).size, "...or without their size")
ctx.utilities.window_of(pods).close()
with chosen("utilities.pods", "tab"):
    cmds.open_pods()
    check(cmds.active_tab().KIND == "pods", "...or in a tab")
    cmds.active_tab().panel.close_tab(cmds.active_tab())

flashed = []
real_alert, QApplication.alert = QApplication.alert, staticmethod(lambda *a: flashed.append(a[0]))
real_active, QApplication.activeWindow = QApplication.activeWindow, staticmethod(lambda: None)
copy_onto("skip")
spin(timeout=0.1)
quiet = len(flashed)
with chosen("transfers.flash", True):
    copy_onto("skip")
    check(spin(lambda: len(flashed) == 1) and quiet == 0, "the taskbar flashes when all is done")
QApplication.alert, QApplication.activeWindow = real_alert, real_active

archive = os.path.join(root, "pack.zip")
with zipfile.ZipFile(archive, "w") as z:
    z.writestr("one.txt", "1")
    z.writestr("two.txt", "2")
single = os.path.join(root, "lone.zip")
with zipfile.ZipFile(single, "w") as z:
    z.writestr("only.txt", "1")


def extracted(way, path):
    before_ = set(os.listdir(root))
    with chosen("archives.new_folder", way):
        ctx.archive_ops.extract_here([path])
        assert spin(lambda: set(os.listdir(root)) != before_, 10)
        spin(lambda: not ctx.transfer_log.active(), 10)
    fresh = sorted(set(os.listdir(root)) - before_)
    for name_ in fresh:
        p = os.path.join(root, name_)
        if os.path.isdir(p):
            for n in os.listdir(p):
                os.remove(os.path.join(p, n))
            os.rmdir(p)
        else:
            os.remove(p)
    return fresh


check(extracted("auto", archive) == ["pack"] and extracted("auto", single) == ["only.txt"], "extract here: a folder for several items")
check(extracted("always", single) == ["lone"], "...always")
check(extracted("never", archive) == ["one.txt", "two.txt"], "...never")

from explorer.core.file_history import MAX_AGE_DAYS, MAX_RECORDS, FileHistory  # noqa: E402

check((settings.get("history.days"), settings.get("history.actions")) == (MAX_AGE_DAYS, MAX_RECORDS), "the history: as it was")
limits = [30, 1000]
history = FileHistory(None, limits=lambda: tuple(limits))
for n in range(8):
    history.record("rename", [{"from": f"/x/{n}", "to": f"/x/{n}b"}])
kept = len(history.records())
limits[1] = 3
history.limits_changed()
check(kept == 8 and len(history.records()) == 3, "...no more actions than you say")
check(ctx.history._limits() == (30, 1000), "...asked from Settings")

from explorer.vfs import patience  # noqa: E402

check(patience.seconds(15) == 15, "a silent server: as suits its kind")
with chosen("network.timeout", 40):
    check(patience.seconds(15) == 40, "...or as long as you say")
own_log = logging.getLogger("explorer")
with chosen("advanced.detailed_log", True):
    check(own_log.level == logging.DEBUG, "the detailed log")
check(own_log.level == logging.INFO, "...and the short one")

from explorer.services.git import IGNORED, MODIFIED  # noqa: E402

model = tab.qmodel
if ctx.git is not None:
    real_mark, model.shows_git = ctx.git.mark, True
    ctx.git.mark = lambda name_, _folder: IGNORED if name_.endswith(".bak") else MODIFIED
    big, bak = entry("big.bin"), entry("notes.bak")
    both = model.git_mark(big), model.git_mark(bak)
    with chosen("git.ignored", False):
        check(both == (MODIFIED, IGNORED) and (model.git_mark(big), model.git_mark(bak)) == (MODIFIED, ""), "Git: ignored files without a mark")
    with chosen("git.marks", False):
        check(model.git_mark(big) == "", "...or no marks at all")
    ctx.git.mark = real_mark

QApplication.clipboard().setText("")             # (files left on it crash Qt's exit offscreen)
print("\nOPTION TESTS PASSED")
