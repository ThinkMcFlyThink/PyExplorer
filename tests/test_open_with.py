"""
Tests for "Open with…" (ui/open_with.py, services/app_catalog.py, services/windows_apps.py).

    python tests/test_open_with.py

1. The fast filter: every word must match; names first.
2. Windows (simulated: a made-up registry and Start menu, and .lnk files written here by the
   format's rules): command lines, shortcuts, all programs, those suggested for a type.
3. The list is kept: in memory, and in a cache file for the next session.
4. In the interface: all applications, recommended ones first, the filter, a typed command,
   something installed meanwhile; a file nothing is known for asks; README is text.
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-ow-")

from explorer.core.platform_info import IS_LINUX  # noqa: E402
from explorer.services import windows_apps as wa  # noqa: E402
from explorer.services.app_catalog import AppCatalog, LinuxBackend, MacBackend, search  # noqa: E402
from explorer.services.desktop_apps import DesktopApps  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


# ======================================================================
print("Windows: command lines")
check(wa.split_command(r'"C:\Program Files\VLC\vlc.exe" --one "%1"') == [r"C:\Program Files\VLC\vlc.exe", "--one", "%1"],
      "quotes group, backslashes stay")
check(wa.split_command(r"C:\Program Files\Old App\old.exe %1") == [r"C:\Program Files\Old App\old.exe", "%1"],
      "a path with spaces and no quotes is one program")
odd = r"C:\My files\1\a b\2.txt"
app = wa.WindowsApp("x", "VLC", r'"C:\v\vlc.exe" --file="%1" %*')
check(app.command([odd]) == [r"C:\v\vlc.exe", "--file=" + odd], "the file goes where %1 is, backslashes and digits intact")
check(wa.WindowsApp("x", "X", r'"C:\v\x.exe"').command([odd]) == [r"C:\v\x.exe", odd], "no %1: the file comes last")


# ======================================================================
print("Windows: shortcuts (.lnk)")


def lnk(target="", arguments="", wide_info=False, idlist=True, variables="", name="A name") -> bytes:
    """A shortcut, written by the rules of [MS-SHLLINK]."""
    flags = 0x80 | 0x04 | (0x01 if idlist else 0) | (0x02 if target else 0) | (0x20 if arguments else 0)
    out = struct.pack("<I16sIIQQQIIIHHII", 0x4C, b"\x01\x14\x02\0\0\0\0\0\xC0\0\0\0\0\0\0F", flags, 0x20, 0, 0, 0, 0, 0, 1,
                      0, 0, 0, 0)
    assert len(out) == 76
    if idlist:
        ids = struct.pack("<H", 6) + b"\x1fXYZ" + struct.pack("<H", 0)
        out += struct.pack("<H", len(ids)) + ids
    if target:
        header = 0x24 if wide_info else 0x1C
        narrow = target.encode("cp1252", "replace") + b"\0"
        body = narrow + b"\0"                                        # base path, then an empty suffix
        base, suffix = header, header + len(narrow)
        extra = b""
        if wide_info:
            base_w = header + len(body)
            wide = target.encode("utf-16-le") + b"\0\0"
            extra = struct.pack("<2I", base_w, base_w + len(wide))
            body += wide + b"\0\0"
        out += struct.pack("<7I", header + len(body), header, 1, 0, base, 0, suffix) + extra + body
    for text in (name, arguments):
        if text:
            out += struct.pack("<H", len(text)) + text.encode("utf-16-le")
    if variables:
        out += struct.pack("<2I", 0x314, 0xA0000001) + variables.encode("cp1252").ljust(260, b"\0") + \
            variables.encode("utf-16-le").ljust(520, b"\0")
    return out + struct.pack("<I", 0)


vlc = r"C:\Program Files\VideoLAN\VLC\vlc.exe"
check(wa.parse_shortcut(lnk(vlc)) == (vlc, ""), "the program a shortcut starts")
unusual = "C:\\Prográmy\\Žluťák\\app.exe"
check(wa.parse_shortcut(lnk(unusual, wide_info=True)) == (unusual, ""), "...with any letters in its path")
check(wa.parse_shortcut(lnk(vlc, "--profile x", idlist=False)) == (vlc, "--profile x"), "...and its arguments")
check(wa.parse_shortcut(lnk(variables=r"%windir%\system32\notepad.exe"))[0] == r"%windir%\system32\notepad.exe",
      "...a path with %variables%")
check(wa.parse_shortcut(lnk()) == ("", ""), "a Store app's shortcut: no program")
whole = lnk(vlc, "--x", wide_info=True)
check(all(isinstance(wa.parse_shortcut(whole[:n]), tuple) for n in range(len(whole))) and
      wa.parse_shortcut(b"\xff" * 400) == ("", ""), "a damaged or cut-off shortcut is no problem")

# ======================================================================
print("Windows: the programs")


class FakeRegistry:
    def __init__(self, data):
        self.data = {k.lower(): v for k, v in data.items()}

    def values(self, root, path):
        return dict(self.data.get(f"{root}\\{path}".lower(), {}))

    def keys(self, root, path):
        base = f"{root}\\{path}\\".lower()
        return sorted({k[len(base):].split("\\")[0] for k in self.data if k.startswith(base)})


CR, CU, LM = wa.HKCR, wa.HKCU, wa.HKLM
files = {vlc, r"C:\Windows\notepad.exe", r"C:\Program Files\Paint\paintdotnet.exe", r"C:\Tools\hex.exe",
         r"C:\Program Files\VideoLAN\VLC\uninstall.exe", r"C:\Windows\System32\rundll32.exe"}
registry = FakeRegistry({
    CR + r"\Applications\vlc.exe": {"FriendlyAppName": "VLC media player"},
    CR + r"\Applications\vlc.exe\shell\open\command": {"": f'"{vlc}" --started-from-file "%1"'},
    CR + r"\Applications\secret.exe": {"NoOpenWith": ""},
    CR + r"\Applications\secret.exe\shell\open\command": {"": r'"C:\Tools\hex.exe" "%1"'},
    CR + r"\Applications\gone.exe\shell\open\command": {"": r'"C:\Gone\gone.exe" "%1"'},
    CR + r"\Applications\rundll32.exe\shell\open\command": {"": r'C:\Windows\System32\rundll32.exe x.dll "%1"'},
    LM + "\\" + wa.APP_PATHS + r"\hex.exe": {"": r"C:\Tools\hex.exe"},
    CU + "\\" + wa.FILE_EXTS + r"\.mkv\UserChoice": {"ProgId": "VLC.mkv"},
    CR + r"\VLC.mkv\shell\open\command": {"": f'"{vlc}" "%1"'},
    CR + r"\VLC.mkv\Application": {"ApplicationName": "VLC media player"},
    CU + "\\" + wa.FILE_EXTS + r"\.mkv\OpenWithList": {"a": "hex.exe", "b": "vlc.exe", "MRUList": "ba"},
    CR + r"\.mkv\OpenWithProgids": {"AppXstore123": ""},
})
menu = tempfile.mkdtemp(prefix="pyx-startmenu-")
os.makedirs(os.path.join(menu, "VideoLAN"))
for rel, target, arguments in (("VideoLAN/VLC media player.lnk", vlc, ""), ("Paint.NET.lnk", r"C:\Program Files\Paint\paintdotnet.exe", ""),
                               ("VideoLAN/Uninstall VLC.lnk", r"C:\Program Files\VideoLAN\VLC\uninstall.exe", ""),
                               ("VideoLAN/VLC (safe).lnk", vlc, "--reset"), ("Notepad.lnk", r"C:\Windows\notepad.exe", "")):
    with open(os.path.join(menu, *rel.split("/")), "wb") as fh:
        fh.write(lnk(target, arguments))
windows = wa.WindowsApps(registry, [menu], exists=lambda p: p in files, name_of=lambda exe: "")
apps = windows.read()
check([a.name for a in apps] == ["hex", "Notepad", "Paint.NET", "VLC media player"],
      f"Start menu, Applications and App Paths: each program once, no uninstallers or helpers {[a.name for a in apps]}")
check(apps[3].command([r"D:\a.mkv"]) == [vlc, "--started-from-file", r"D:\a.mkv"], "...started the way it registered")
suggested = windows.recommended(r"D:\Films\a.MKV")
check([a.name for a in suggested] == ["VLC media player", "hex"], "suggested for .mkv: the default first")
check(windows.recommended(r"D:\README") == [], "no suggestions for a file without an extension")
check(wa.windows_picker(r"D:\a b.x") == ["rundll32.exe", "shell32.dll,OpenAs_RunDLL", r"D:\a b.x"], "Windows' own list")

print("kept for the next time")
cache = os.path.join(tempfile.mkdtemp(), "applications.json")
first = AppCatalog(windows, cache)
check(first.known() is None, "never read: nothing yet")
first.read()
later = AppCatalog(wa.WindowsApps(registry, [], exists=lambda p: False), cache)
check(later.known() == apps, "the next session has the list at once, from the cache file")
with open(cache, "w") as fh:
    fh.write('{"apps": [{"no_such_field": 1}]}')
check(AppCatalog(windows, cache).known() is None, "a cache file of another version is left aside")

print("the filter")
check([a.name for a in search(apps, "p")][0] == "Paint.NET", "names that start with it come first")
check([a.name for a in search(apps, "player vlc")] == ["VLC media player"], "words in any order")
check(search(apps, "vlc nothing") == [] and len(search(apps, "  ")) == 4, "every word must match; nothing typed: all")

print("macOS (simulated)")
bundles = tempfile.mkdtemp(prefix="pyx-apps-")
os.makedirs(os.path.join(bundles, "Preview.app"))
os.makedirs(os.path.join(bundles, "Utilities", "Terminal.app"))
mac = MacBackend([bundles])
check([a.name for a in mac.read()] == ["Preview", "Terminal"] and
      mac.read()[0].command(["/x y"]) == ["open", "-a", os.path.join(bundles, "Preview.app"), "/x y"], "the bundles in Applications")
check(mac.custom("Some App").command(["/x"]) != [] and mac.custom("NoSuchCommandHere").command(["/x"]) ==
      ["open", "-a", "NoSuchCommandHere", "/x"], "a typed app name goes through open -a")

# ======================================================================
print("in the interface")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

qt = QApplication.instance() or QApplication(sys.argv)
from explorer.app import build_context  # noqa: E402
from explorer.services import platform_ops  # noqa: E402
from explorer.ui import open_with  # noqa: E402

ctx = build_context(qt)
ctx.main.restore(None)
ctx.dispatcher.start()
ctx.main.show()


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        qt.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return cond()


entries = tempfile.mkdtemp(prefix="pyx-desktop-")


def install(file, name, mimes="", comment="", extra=""):
    with open(os.path.join(entries, file), "w") as fh:
        fh.write(f"[Desktop Entry]\nType=Application\nName={name}\nComment={comment}\nExec=env {file[:-8]} %f\n"
                 f"MimeType={mimes}\n{extra}\n")


install("writer.desktop", "Zebra Writer", "text/plain;", "Edit text files", "Keywords=notes;editor;")
install("draw.desktop", "Draw", "image/png;", "Pictures")
install("alpha.desktop", "Alpha Music", "audio/mpeg;", "Play songs")
install("helper.desktop", "Hidden Helper", "text/plain;", "", "NoDisplay=true")
ctx.desktop_apps = DesktopApps([entries], query_default=lambda mime: None)
ctx.app_catalog = AppCatalog(LinuxBackend(ctx.desktop_apps))
ctx.desktop_apps.load()
folder = tempfile.mkdtemp(prefix="pyx-ow-files-")


def make(name, data=b"hello\n"):
    with open(os.path.join(folder, name), "wb") as fh:
        fh.write(data)
    return os.path.join(folder, name)


def texts(dialog):
    return [r.text for r in dialog.model.rows]


note = make("note.txt")
dialog = open_with.OpenWithDialog(ctx.main, ctx, note, ctx.commands.mime_types("note.txt"))
dialog.show()
check("Alpha Music" in texts(dialog) and "Draw" in texts(dialog), "every application shows at once")
check(spin(lambda: texts(dialog)[0] == "Recommended for .txt files"), "...then those for this kind of file, at the top")
check(texts(dialog) == ["Recommended for .txt files", "Zebra Writer", "Other applications", "Alpha Music", "Draw"],
      f"the rest below them, by name; helpers the desktop hides are left out {texts(dialog)}")
check(dialog._current().name == "Zebra Writer", "the first recommended one is chosen, though it came later")
QTest.keyClicks(dialog.search, "dra")
check(texts(dialog) == ["Draw"] and dialog._current().name == "Draw", "typing filters at once, the best match chosen")
dialog.search.setText("notes")
check(texts(dialog) == ["Zebra Writer"], "...also by what it is for")
dialog.search.setText("no-such-program --flag")
check(texts(dialog) == ["Run the command “no-such-program --flag”"], "what matches nothing can be run as a command")
dialog.search.clear()
QTest.keyClick(dialog.search, Qt.Key.Key_Down)
check(dialog._current().name == "Alpha Music", "the arrow keys move in the list while the field has the focus")
install("new.desktop", "Brand New", "text/plain;", "Just installed")
dialog._got_apps(ctx.app_catalog.read())
check("Brand New" in texts(dialog) and dialog._current().name == "Alpha Music",
      "something installed meanwhile appears; what was chosen stays chosen")
QTest.keyClick(dialog.search, Qt.Key.Key_Return)
check(dialog.chosen is not None and dialog.chosen.name == "Alpha Music" and not dialog.isVisible(), "Enter opens with it")

started, opened, asked = [], [], []
platform_ops.launch = started.append
platform_ops.open_path = opened.append


def answer(pick):
    def run(self):
        asked.append((self.name, self.windowTitle()))
        return pick(self)
    open_with.OpenWithDialog.run = run


if IS_LINUX:
    answer(lambda d: next(a for a in ctx.app_catalog.known() if a.name == "Draw"))
    ctx.commands.open_with(note)
    check(spin(lambda: started) and started == [["env", "draw", note]], f"the app is started with the file {started}")
    started.clear()
    answer(lambda d: ctx.app_catalog.custom("mytool --fast"))
    ctx.commands.open_with(note)
    check(spin(lambda: started) and started == [["mytool", "--fast", note]] and
          ctx.settings.get("behaviour.last_open_with") == "mytool --fast", "a typed command too, and it is remembered")
    started.clear(), asked.clear()
    answer(lambda d: None)
    ctx.commands.open_file(note)
    readme = make("README")
    ctx.commands.open_file(readme)
    check(spin(lambda: len(opened) == 2) and opened == [note, readme] and not asked,
          "known kinds open as always - README too, by its content")
    strange = make("thing.xyzzy", bytes(range(256)) * 8)
    ctx.commands.open_file(strange)
    check(spin(lambda: asked) and asked[0][0] == "thing.xyzzy" and len(opened) == 2 and not started,
          "a file no application is known for: it asks (xdg-open did nothing)")
from PySide6.QtWidgets import QMenu  # noqa: E402
from explorer.ui.context_menu import _open_with_menu  # noqa: E402
from explorer.core.fileinfo import FileEntry  # noqa: E402

menu_ = QMenu()
_open_with_menu(menu_, ctx, FileEntry("thing.xyzzy", os.path.join(folder, "thing.xyzzy"), folder, False))
_open_with_menu(menu_, ctx, FileEntry("note.txt", note, folder, False))
sub = menu_.actions()[1].menu()
check(menu_.actions()[0].text() == "Open with…" and [a.text() for a in sub.actions()][-1] == "Other application…",
      "right-click: both ways lead to the list")
ctx.runner.shutdown()
print("\nOPEN WITH TESTS PASSED")
