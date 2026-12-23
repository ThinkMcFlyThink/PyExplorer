"""
Tests for the colour themes.

    python tests/test_themes.py

1. Every theme meets minimum contrast rules (readable text, visible lines,
   visible selection), checked with the WCAG contrast formula.
2. Every theme applies without a single Qt style-sheet warning.
3. Menus and the Settings tab list the themes in Dark / Light groups,
   and choosing one in Settings applies it and saves the theme's key.
4. The Themes page draws every theme in its own colours, without switching to
   any; it finds them by name, and a click or Enter uses one.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-theme-")

from explorer.ui.themes import PALETTES, SPECS, contrast, ensure_contrast, grouped, mix  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


print("colour helpers")
check(round(contrast("#000000", "#ffffff"), 1) == 21.0, "black on white is 21:1")
check(mix("#000000", "#ffffff", 0.5) in ("#808080", "#7f7f7f"), "mix half-way")
nudged = ensure_contrast("#2a2a2a", "#262626", 1.3)
check(contrast(nudged, "#262626") >= 1.3 and nudged != "#2a2a2a", f"too-faint colour is nudged: {nudged}")
check(ensure_contrast("#ffffff", "#000000", 4.5) == "#ffffff", "a colour that is fine stays unchanged")

print(f"contrast rules for all {len(PALETTES)} themes")
RULES = [  # (what, colour key, against key, minimum ratio)
    ("text on content", "fg", "bg", 4.5), ("text on sidebar/tabs", "fg", "surface", 4.5),
    ("dim text on content", "fg_dim", "bg", 3.0), ("dim text on sidebar/tabs", "fg_dim", "surface", 3.0),
    ("selected text", "select_fg", "select", 4.5), ("selection visible", "select", "bg", 1.25),
    ("accent line visible", "accent", "bg", 1.8), ("text on accent", "accent_fg", "accent", 3.0),
    ("lines visible", "border", "surface", 1.12), ("folder icons visible", "folder", "bg", 1.6),
    ("terminal text", "terminal_fg", "terminal_bg", 4.5), ("error text", "error", "surface", 3.0),
    ("current tab stands out", "surface", "bg", 1.03),
]
failures = []
for key, p in PALETTES.items():
    for what, a, b, minimum in RULES:
        ratio = contrast(p[a], p[b])
        if ratio < minimum:
            failures.append(f"{key}: {what} {ratio:.2f} < {minimum}")
check(not failures, "every theme passes every rule" + ("" if not failures else ":\n  " + "\n  ".join(failures)))
needed = {"bg", "surface", "surface2", "border", "fg", "fg_dim", "accent", "accent_fg", "select", "select_fg",
          "hover", "alt_row", "entry", "folder", "page", "error", "ok", "terminal_bg", "terminal_fg",
          "chrome_hover", "select_inactive", "line_soft", "scroll", "scroll_hover", "ansi_red", "ansi_brightwhite"}
check(all(needed <= set(p) for p in PALETTES.values()), "every palette has every key the app reads")
groups = dict(grouped())
check(len(groups["Dark"]) >= 30 and len(groups["Light"]) >= 12,
      f"{len(groups['Dark'])} dark and {len(groups['Light'])} light themes")
check(sorted(groups["Dark"] + groups["Light"]) == sorted(SPECS), "every theme is in exactly one group")

# ---------------------------------------------------------------------------
print("applying every theme in the real interface")
from PySide6.QtCore import QtMsgType, qInstallMessageHandler  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

warnings = []


def on_qt_message(kind, context, text):
    if kind != QtMsgType.QtDebugMsg and "propagateSizeHints" not in text:
        warnings.append(text)


qInstallMessageHandler(on_qt_message)
from explorer.app import build_context  # noqa: E402

app = QApplication([])
ctx = build_context(app)
for _kind in ("search", "rename", "history", "activity", "settings", "usage"):
    ctx.settings.set(f"utilities.{_kind}", "tab")      # (these tests drive the utilities as tabs)
ctx.main.restore(None)
ctx.dispatcher.start()
ctx.main.resize(1000, 650)
ctx.main.show()


def spin(seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


spin(0.3)
ctx.commands.open_search([os.path.expanduser("~")], name="zzz-no-match")   # utility tabs are drawn in every theme too
ctx.commands.open_rename()
ctx.commands.toggle_split()
spin(0.2)
start = time.perf_counter()
for key in ["system"] + list(PALETTES) + ["system"]:
    ctx.theme.apply(key)
    app.processEvents()
    ctx.main.grab()                                  # forces a full paint with the new style sheet
elapsed = (time.perf_counter() - start) / (len(PALETTES) + 2)
check(not warnings, "no style-sheet warnings from Qt" + ("" if not warnings else f": {warnings[:3]}"))
print(f"    switching theme takes about {elapsed * 1000:.0f} ms")
tab_bar = ctx.main.panel_area.panels[0].tab_bar
check(tab_bar.drawBase(), "back on 'system', the tab bar's own base line is restored")

# Fast scrolling: a style-sheet background, border, margin or padding ON a file view (not on its
# ::item) makes Qt repaint the whole view on every scroll step. Only exact-class selectors
# (".QTreeView", which the file views - Python subclasses - don't match) may have them.
import re  # noqa: E402
from explorer.ui.theme import ThemeManager, metrics  # noqa: E402

boxy = []
for key, p in PALETTES.items():
    sheet = re.sub(r"/\*.*?\*/", "", ThemeManager._stylesheet(p, metrics(app.font())), flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
        for sel in selectors.split(","):
            sel = sel.strip()
            if re.fullmatch(r"(QTreeView|QListView|QTableView|QAbstractItemView|QAbstractScrollArea)(:[\w!-]+)*", sel) \
                    and re.search(r"(^|;|\s)(background|border|margin|padding)[\w-]*\s*:", body):
                boxy.append(f"{key}: {sel}")
check(not boxy, "no theme gives the file views a style-sheet background/border (it would slow scrolling)"
      + ("" if not boxy else f": {sorted(set(boxy))[:4]}"))
details = ctx.commands.active_tab().view if ctx.commands.active_tab() is not None else None
if details is not None and hasattr(details, "frameShape"):
    check(details.frameShape() == details.Shape.NoFrame, "...and the file views have no frame (set in code)")

ctx.theme.apply("dracula")
spin(0.1)
check(ctx.settings.get("appearance.theme") == "dracula", "the chosen theme is saved")
icon = ctx.icons.symbol("back", "go-previous")
check(not icon.pixmap(16, 16).isNull(), "the nav bar's line icons draw in a colour theme")

print("desktop icons stay visible on the theme's colours")
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QImage, QMouseEvent, QPainter, QPixmap  # noqa: E402
from explorer.ui.icons import single_colour  # noqa: E402


def icon_of(*colours, size=32):
    """An icon with a stripe per colour on a transparent background (corners stay clear)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    width = (size - 8) // len(colours)
    for i, colour in enumerate(colours):
        p.fillRect(4 + i * width, 4, width, size - 8, QColor(colour))
    p.end()
    return QIcon(pm)


def colour_at(icon, x=16, y=16, mode=QIcon.Mode.Normal):
    return icon.pixmap(32, 32, mode).toImage().pixelColor(x, y)


BREEZE_GREY = "#232629"                          # KDE Breeze's (light desktop) icon colour
check(single_colour(icon_of(BREEZE_GREY).pixmap(32, 32).toImage()) == BREEZE_GREY, "a one-colour icon is recognised")
check(single_colour(icon_of("#d03030", "#3060d0").pixmap(32, 32).toImage()) is None, "a colourful one is not")
blank = QImage(16, 16, QImage.Format.Format_ARGB32)
blank.fill(Qt.GlobalColor.transparent)
check(single_colour(blank) is None, "an empty one is not")
ctx.theme.apply("andromeda")
pal = ctx.theme.palette
dark_icon = ctx.icons.readable(icon_of(BREEZE_GREY))
check(colour_at(dark_icon).name() == pal["fg"], "Andromeda: a dark one-colour desktop icon is drawn in the text colour")
check(colour_at(dark_icon, 1, 1).alpha() == 0, "...keeping its shape")
check(colour_at(dark_icon, mode=QIcon.Mode.Selected).name() == pal["select_fg"], "...and on a selected row, "
      "in the selection's text colour")
colourful = ctx.icons.readable(icon_of("#202020", "#f0c040"))
check(colour_at(colourful, 8, 16).name() == "#202020", "a colourful desktop icon is left as it is")
light_icon = ctx.icons.readable(icon_of("#eff0f1"))
check(colour_at(light_icon).name() == "#eff0f1", "a one-colour icon that already stands out is left as it is")
ctx.theme.apply("github_light")
check(colour_at(dark_icon).name() == BREEZE_GREY, "in a light theme the dark icon is left as it is")
# The real path: drive icons come from the desktop's icon theme, whatever the icon setting.
theme_dir = tempfile.mkdtemp(prefix="pyx-icons-")
os.makedirs(os.path.join(theme_dir, "pyxdark", "32x32", "devices"))
with open(os.path.join(theme_dir, "pyxdark", "index.theme"), "w") as fh:
    fh.write("[Icon Theme]\nName=pyxdark\nDirectories=32x32/devices\n\n[32x32/devices]\nSize=32\nType=Fixed\n")
icon_of(BREEZE_GREY).pixmap(32, 32).save(os.path.join(theme_dir, "pyxdark", "32x32", "devices", "drive-harddisk.png"))
old_paths, old_theme = QIcon.themeSearchPaths(), QIcon.themeName()
QIcon.setThemeSearchPaths([theme_dir] + old_paths)
QIcon.setThemeName("pyxdark")
ctx.theme.apply("andromeda")
ctx.icons.clear()
check(colour_at(ctx.icons.special("drive")).name() == ctx.theme.palette["fg"],
      "a dark desktop drive icon is readable in Andromeda (sidebar, Computer view)")
QIcon.setThemeName(old_theme)
QIcon.setThemeSearchPaths(old_paths)
ctx.icons.clear()

print("dragging a tab past others")
panel = ctx.main.panel_area.panels[0]
bar = panel.tab_bar
for folder in ("/", os.path.expanduser("~"), tempfile.gettempdir()):
    panel.open_tab(folder, activate=False)
spin(0.3)


def send(kind, pos, buttons):
    QApplication.sendEvent(bar, QMouseEvent(kind, QPointF(pos), QPointF(bar.mapToGlobal(pos)), Qt.MouseButton.LeftButton,
                                            buttons, Qt.KeyboardModifier.NoModifier))


apart = []
first = bar.tabRect(0)
x, y = first.center().x(), first.center().y()
send(QEvent.Type.MouseButtonPress, QPoint(x, y), Qt.MouseButton.LeftButton)
for _step in range(60):                          # drag the first tab right, past all the others
    x += 6
    send(QEvent.Type.MouseMove, QPoint(x, y), Qt.MouseButton.LeftButton)
    spin(0.02)
    dragged = bar.dragged_index()
    for i in range(bar.count()):
        button = bar.tabButton(i, bar.ButtonPosition.RightSide) or bar.tabButton(i, bar.ButtonPosition.LeftSide)
        if i != dragged and button is not None and not bar.tabRect(i).contains(button.geometry()):
            apart.append((bar.tabText(i), bar.tabRect(i), button.geometry()))
send(QEvent.Type.MouseButtonRelease, QPoint(x, y), Qt.MouseButton.NoButton)
spin(0.2)
check(not apart, "a tab that is passed keeps its close button with its name" + ("" if not apart else f": {apart[:2]}"))
ctx.theme.apply("dracula")

print("theme menu and the Settings tab")
from explorer.ui.menubar import _theme_items  # noqa: E402

items = _theme_items()
check(items[0] == "theme.system" and [i[0] for i in items if isinstance(i, tuple)] == ["Dark themes", "Light themes"],
      "View > Theme: System, then Dark themes / Light themes sub-menus")
check(ctx.actions.qaction("theme.one_dark_pro").text() == "One Dark Pro", "menu entries use the themes' names")
ctx.commands.open_settings("themes")
spin(0.2)
settings_tab = ctx.commands.active_tab()
settings_tab.build_all()                          # (pages are built when first shown)
row = settings_tab.rows["appearance.theme"]
combo = row.editor.widget
check(combo.currentData() == "dracula" and combo.currentText() == "Dracula", "Settings shows the current theme")
check(combo.findText("Dark themes") >= 0 and combo.findText("Light themes") >= 0, "...in Dark / Light groups")
row.commit("github_light")                        # what choosing it in the drop-down does
spin(0.1)
check(ctx.theme.name == "github_light", "choosing a theme in Settings applies it straight away")
check(row.editor.get() == "github_light", "...and the drop-down follows")

print("the Themes page")
from PySide6.QtTest import QTest  # noqa: E402
from explorer.ui import theme_preview  # noqa: E402

check(items[-1] == "view.themes", "View > Theme ends with Browse themes…")
settings_tab.show_page("fonts")
ctx.actions.trigger("view.themes")
spin(0.2)
page = settings_tab.pages["themes"].custom
gallery = page.gallery
check(settings_tab._current == "themes" and page.isVisible(), "...which opens the page")
keys = [gallery.item(i).data(Qt.ItemDataRole.UserRole) for i in range(gallery.count())]
check(keys == ["system"] + groups["Dark"] + groups["Light"], f"all {len(keys)} are there: System, the dark ones, the light ones")

wrong = []
for key in keys:
    pal = ctx.theme.palette_of(key)
    shot = QImage(260, theme_preview.HEIGHT, QImage.Format.Format_RGB32)
    p = QPainter(shot)
    theme_preview.draw(p, shot.rect(), pal, app.font())
    p.end()
    seen = {shot.pixelColor(x, y).name() for x in range(shot.width()) for y in range(shot.height())}
    wrong += [(key, part) for part in ("bg", "surface", "accent", "select", "folder", "border", "terminal_bg", "ansi_red",
                                       "ansi_blue") if QColor(pal[part]).name() not in seen]
check(not wrong and ctx.theme.name == "github_light", "each picture has its theme's own colours, and no theme was switched to"
      + (f": {wrong[:5]}" if wrong else ""))


def item(key):
    return gallery.item(keys.index(key))


def shown():
    return [k for k in keys if not item(k).isHidden()]


def whole():
    """Every card is inside the list, and beside its neighbours, not on top of them."""
    rects = [gallery.visualItemRect(item(k)) for k in shown()]
    return (all(gallery.viewport().rect().contains(r) for r in rects) and len({(r.x(), r.y()) for r in rects}) == len(rects)
            and len({r.x() for r in rects}) == min(len(rects), gallery._columns()))


ctx.main.resize(2400, 800)                       # (it is split in two: Settings has half of it)
spin(0.2)
wide = gallery._columns()
check(whole() and wide >= 2, f"{wide} beside each other, every one of them inside the page")
cut = []
for width in range(2370, 2400, 2):                # (Qt breaks the line early when they fill it exactly)
    ctx.main.resize(width, 800)
    spin(0.02)
    cut += [] if whole() else [gallery.width()]
check(not cut, "...whatever the width" + (f" (not at {cut})" if cut else ""))
ctx.main.resize(1500, 700)
spin(0.2)
check(whole() and gallery._columns() < wide, f"...and {gallery._columns()} in a narrow window")
ctx.main.resize(2400, 800)
spin(0.2)
scroll = settings_tab.scroll.verticalScrollBar()
scroll.setValue(300)
at = gallery.visualItemRect(item("nord")).center()
QTest.mouseClick(gallery.viewport(), Qt.MouseButton.LeftButton, pos=at)
spin(0.2)
check(ctx.theme.name == "nord" and ctx.settings.get("appearance.theme") == "nord", "a click uses a theme, and it is saved")
check(scroll.value() == 300, "...and the page stays where you scrolled it")
check(gallery.currentItem() is item("nord") and row.editor.get() == "nord", "...the page and the drop-down say so")
ctx.commands.set_theme("dracula")
check(gallery.currentItem() is item("dracula") and row.editor.get() == "dracula", "chosen from the menu: the page follows")

scroll.setValue(0)
page.search.setFocus()
QTest.keyClick(page.search, Qt.Key.Key_Down)
gallery.setCurrentItem(item("system"))
QTest.keyClick(gallery, Qt.Key.Key_Right)
check(gallery.currentItem() is item(keys[1]) and ctx.theme.name == "dracula", "the arrow keys go from one to the next, without using it")
QTest.keyClick(gallery, Qt.Key.Key_Return)
check(ctx.theme.name == keys[1], "...and Enter uses it")
QTest.keyClick(gallery, Qt.Key.Key_End)
spin(0.05)
last = gallery.visualItemRect(gallery.currentItem())
top = gallery.viewport().mapTo(settings_tab.scroll.viewport(), last.topLeft()).y()
check(gallery.currentItem() is item(keys[-1]) and top >= 0 and top + last.height() <= settings_tab.scroll.viewport().height(),
      "the page scrolls along with the keys")

page.search.setText("solarized")
spin(0.05)
check(shown() == ["solarized", "solarized_light"] and whole(), "the box finds themes by name")
page.kinds.buttons["light"].click()
check(shown() == ["solarized_light"], "...of the kind you chose")
page.search.setText("dracula")
check(shown() == [] and page.empty.isVisibleTo(page), "none: it says so")
page.search.clear()
check(set(groups["Light"]) <= set(shown()) and not set(groups["Dark"]) & set(shown()), "Light: only the light ones")
settings_tab.search.setText("dracula")
spin(0.1)
check(shown() == ["dracula"] and not page.controls.isVisibleTo(page), "Settings' own search finds a theme by its name, dark or light")
settings_tab.search.clear()
page.kinds.buttons["all"].click()
check(shown() == keys and page.controls.isVisibleTo(page), "...and clearing it brings them all back")
check(not warnings, "no Qt warnings")
ctx.commands.set_theme("github_light")
settings_tab.show_page("fonts")

print("fonts")
from explorer.ui.font_picker import installed_families  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402

families = installed_families()
mono = installed_families(monospace=True)
check(families and set(mono) <= set(families), f"{len(families)} installed fonts, {len(mono)} of them monospace")
check(all(QFontDatabase.isFixedPitch(f) for f in mono), "the terminal list only offers fixed-width fonts")
native = QFont(app.font()).family()
pick = next((f for f in families if f != native and QFontDatabase.WritingSystem.Latin in QFontDatabase.writingSystems(f)
             and not QFontDatabase.isFixedPitch(f)), families[0])
settings_tab.rows["appearance.font_family"].commit(pick)
settings_tab.rows["appearance.font_size"].commit(13)
if mono:
    settings_tab.rows["appearance.terminal_font"].commit(mono[-1])
spin(0.2)
check(app.font().family() == pick and app.font().pointSize() == 13, f"the interface font is now {pick} 13pt")
header = ctx.commands.active_tab().view.horizontalHeader() if hasattr(ctx.commands.active_tab().view,
                                                                       "horizontalHeader") else None
if header is not None:
    check(header.font().family() == pick and header.font().bold(), "column headers follow it (and stay bold)")
sidebar = ctx.main.sidebar
check(sidebar.font().family() == pick, "the sidebar follows it")
# Windows: setting a style makes Qt re-read the system's own fonts for item views (sidebar,
# file lists), menus and the status bar, and those beat the app font. Simulate that platform:
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402
real_set_style = app.setStyle


def windows_like_set_style(style):
    result = real_set_style(style)
    for cls in ("QAbstractItemView", "QMenu", "QStatusBar"):
        QApplication.setFont(QFont("Courier", 21), cls)
    return result


app.setStyle = windows_like_set_style
ctx.theme.apply()
app.setStyle = real_set_style
check(all(QApplication.font(w).family() == pick for w in (sidebar, ctx.main.statusBar(), QMenu())) and
      sidebar.font().family() == pick, "...even where the system has fonts of its own for item views, menus "
                                       "and the status bar (Windows)")
if mono:
    check(ctx.theme.mono_font().family() == mono[-1], f"the terminal font is {mono[-1]}")
ctx.settings.set("appearance.font_family", "No Such Font 123")
ctx.theme.apply()
check(app.font().family() == native, "a font that is no longer installed falls back to the system font")
ctx.settings.set("appearance.font_family", "")
ctx.settings.set("appearance.font_size", 0)
ctx.settings.set("appearance.terminal_font", "")
ctx.theme.apply()
check(app.font().family() == native, "'System default' restores the system font")
check(not warnings, "still no Qt warnings")
ctx.runner.shutdown()
print("\nTHEME TESTS PASSED")
