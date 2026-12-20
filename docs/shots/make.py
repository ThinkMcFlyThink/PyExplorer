#!/usr/bin/env python3
"""
Takes every screenshot in docs/images, of the real program, with nobody's real files in them.

    python docs/shots/make.py                 all of them
    python docs/shots/make.py search rename   only these (see the functions marked @shot)

Each picture is taken by a PyExplorer of its own, without a screen, inside a sandbox (bubblewrap)
where the home folder, the user ("alex"), the computer's name ("demo"), the installed applications
and the backup drive are made up (demo_home.py), and where there is no network. Your own files,
drives and user name don't exist in there, so they can't end up in a picture.

Linux only. Needs bubblewrap, ffmpeg, git, Pillow, and about 3 GB in the temporary folder for as long as it runs.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
IMAGES = os.path.join(ROOT, "docs", "images")
HOME, BACKUP = "/home/alex", "/media/alex/Backup"
SCALE = "1.5"
SHOTS = {}                                          # name -> function(ctx, spin) that returns widgets or images


def shot(fn):
    SHOTS[fn.__name__.strip("_").replace("_", "-")] = fn
    return fn


# ---------------------------------------------------------------------------------------------
# Outside the sandbox
# ---------------------------------------------------------------------------------------------
APPS = (("Image Editor", "image/jpeg;image/png;", "applications-graphics"), ("Photo Viewer", "image/jpeg;image/png;", "image-viewer"),
        ("Text Editor", "text/plain;", "accessories-text-editor"), ("Video Player", "video/mp4;", "multimedia-video-player"),
        ("Web Browser", "text/html;", "web-browser"), ("Spreadsheet", "", "x-office-spreadsheet"),
        ("Document Viewer", "application/pdf;", "evince"), ("Music Player", "audio/flac;", "multimedia-audio-player"),
        ("Photo Organiser", "image/jpeg;", "camera-photo"), ("Painting", "image/png;", "applications-graphics"))


def sandbox(work: str, name: str) -> list:
    env = {"HOME": HOME, "USER": "alex", "LOGNAME": "alex", "SHELL": "/bin/bash", "LANG": "C.UTF-8", "PATH": "/usr/bin",
           "PYTHONDONTWRITEBYTECODE": "1", "HISTFILE": "/dev/null", "LESSHISTFILE": "-", "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": SCALE}
    args = ["bwrap", "--unshare-all", "--uid", "1000", "--gid", "1000", "--hostname", "demo", "--die-with-parent",
            "--new-session", "--clearenv", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr"]
    for link in ("bin", "sbin", "lib", "lib64"):
        if os.path.islink("/" + link):
            args += ["--symlink", os.readlink("/" + link), "/" + link]
    for path in ("/etc/fonts", "/etc/alternatives", "/etc/ld.so.cache", "/etc/mime.types"):
        args += ["--ro-bind-try", path, path]
    args += ["--ro-bind", f"{work}/etc/passwd", "/etc/passwd", "--ro-bind", f"{work}/etc/group", "/etc/group",
             "--ro-bind", f"{work}/apps", "/usr/share/applications",
             "--bind", f"{work}/home", HOME, "--tmpfs", f"{HOME}/.config", "--tmpfs", f"{HOME}/.cache",
             "--ro-bind", f"{work}/etc/bashrc", f"{HOME}/.bashrc",
             "--bind", f"{work}/backup", BACKUP, "--ro-bind", ROOT, "/opt/pyexplorer",
             "--ro-bind", sys.prefix, "/opt/python", "--bind", f"{work}/out", "/out", "--chdir", HOME]
    for key, value in env.items():
        args += ["--setenv", key, value]
    python = "/opt/python/bin/python" if sys.prefix != sys.base_prefix else sys.executable
    return args + [python, "/opt/pyexplorer/docs/shots/make.py", "--inside", name]


def main(names: list) -> int:
    unknown = [n for n in names if n not in SHOTS]
    if unknown:
        print("There is no", ", ".join(unknown), "- there are:", ", ".join(SHOTS))
        return 2
    from PIL import Image
    import demo_home
    work = tempfile.mkdtemp(prefix="pyexplorer-shots-")
    try:
        for folder in ("home", "backup", "etc", "apps", "out"):
            os.makedirs(os.path.join(work, folder))
        with open(f"{work}/etc/passwd", "w") as fh:
            fh.write("alex:x:1000:1000:Alex:/home/alex:/bin/bash\n")
        with open(f"{work}/etc/group", "w") as fh:
            fh.write("alex:x:1000:\n")
        with open(f"{work}/etc/bashrc", "w") as fh:
            fh.write(r"PS1='\[\e[1;32m\]alex@demo\[\e[0m\]:\[\e[1;34m\]\w\[\e[0m\]\$ '" "\nalias ls='ls --color=auto'\n")
        for app, mimes, icon in APPS:
            with open(f"{work}/apps/{app.lower().replace(' ', '-')}.desktop", "w") as fh:
                fh.write(f"[Desktop Entry]\nType=Application\nName={app}\nExec=true %f\nIcon={icon}\nMimeType={mimes}\n")
        print("Making the demo files...")
        demo_home.build(f"{work}/home", f"{work}/backup", work)
        os.makedirs(IMAGES, exist_ok=True)
        failed = []

        def take(name: str) -> None:
            try:
                r = subprocess.run(sandbox(work, name), capture_output=True, text=True, timeout=150)
                problem = r.returncode and r.stderr[-1500:]
            except subprocess.TimeoutExpired as exc:
                problem = f"took too long\n{(exc.stderr or b'')[-1500:]}"
            if problem or not os.path.exists(f"{work}/out/{name}.png"):
                failed.append(name)
                print(f"  {name}: FAILED\n{problem}")
                return
            target = os.path.join(IMAGES, name + ".png")
            img = Image.open(f"{work}/out/{name}.png")
            (img if name == "logo" else rounded(img.convert("RGB"))).save(target, optimize=True)
            print(f"  {name}.png  {os.path.getsize(target) // 1024} KB")

        wanted = names or list(SHOTS)
        # The ones that change files go last, one after the other.
        writers = [n for n in wanted if n in ("transfers", "history", "pods", "activity", "sync")]
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(take, [n for n in wanted if n not in writers]))
        for name in writers:
            take(name)
        return 1 if failed else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def rounded(img, radius: int = 14):
    """Rounded corners and a thin edge, so a picture looks like a window on any page."""
    from PIL import Image, ImageDraw
    big = [s * 4 for s in img.size]
    mask = Image.new("L", big, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big[0] - 1, big[1] - 1], radius * 4, fill=255)
    mask = mask.resize(img.size, Image.Resampling.LANCZOS)
    edge = Image.new("L", big, 0)
    ImageDraw.Draw(edge).rounded_rectangle([0, 0, big[0] - 1, big[1] - 1], radius * 4, outline=110, width=7)
    img = Image.composite(Image.new("RGB", img.size, (128, 134, 146)), img, edge.resize(img.size, Image.Resampling.LANCZOS))
    img.putalpha(mask)
    return img


# ---------------------------------------------------------------------------------------------
# Inside the sandbox
# ---------------------------------------------------------------------------------------------
GB = 1024 ** 3
USAGE = {"/": (148, 238), HOME: (148, 238), BACKUP: (1210, 1863), "/mnt/media": (5400, 7450), f"{HOME}/OneDrive": (62, 100)}


def made_up_drives() -> None:
    """The drives in the sidebar, and how full they are."""
    from explorer.core.platform_info import home
    from explorer.services import device_monitor, devices, drive_usage
    D = devices.Device
    drives = [D("Root (/)", "/", "drive", "drives"),
              D("Backup", BACKUP, "removable", "drives", source="/dev/sdb1", removable=True),
              D("Windows", "device:///dev/sda3", "drive", "drives", mounted=False, source="/dev/sda3"),
              D("Media on nas", "/mnt/media", "network", "network", "SMB", "//nas.local/media (SMB)"),
              D("OneDrive", f"{home()}/OneDrive", "cloud", "cloud", "OneDrive", running=True)]
    device_monitor.DeviceMonitor.__init__.__defaults__ = (lambda: drives, 3600.0, None)

    def usage(path: str):
        used, total = USAGE[max((p for p in USAGE if path == p or path.startswith(p.rstrip("/") + "/")), key=len)]
        return total * GB, used * GB, (total - used) * GB
    drive_usage.measure = lambda path, device=None, *a, **k: drive_usage.Usage(*usage(path))
    shutil.disk_usage = lambda path: drive_usage.Usage(*usage(os.path.abspath(path)))


def inside(name: str) -> int:
    sys.path.insert(0, "/opt/pyexplorer")
    made_up_drives()
    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from explorer.app import build_context
    ctx = build_context(app)
    ctx.settings.set("appearance.font_family", "Noto Sans")
    ctx.settings.set("appearance.font_size", 10)
    columns(ctx)
    ctx.commands.apply_all()
    ctx.main.restore(None)
    ctx.dispatcher.start()
    ctx.main.resize(1280, 800)
    ctx.main.show()

    def spin(cond=None, timeout=30.0):
        """Until cond() is true. Without one: for ``timeout`` seconds."""
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if cond is not None and cond():
                return
            time.sleep(0.005)
        if cond is not None:
            raise TimeoutError(f"{name}: what line {cond.__code__.co_firstlineno} waits for didn't come")

    spin(timeout=0.3)
    what = SHOTS[name](ctx, spin)
    if not isinstance(what, (QImage, QPixmap)):
        spin(timeout=0.4)
        what = what.grab()
    what.save(f"/out/{name}.png")
    sys.stdout.flush()
    os._exit(0)                                      # (nothing to save: the sandbox goes with it)


# -- helpers ----------------------------------------------------------------------------------
def columns(ctx, only=("name", "badges", "size", "type", "modified"), **widths) -> None:
    """The file lists' columns, and how wide they are."""
    ctx.settings.set("view.visible_columns", list(only))
    ctx.settings.set("view.columns", {"name": 340, "badges": 66, "size": 84, "type": 146, "modified": 150, "status": 190,
                                      "location": 320, "match": 380, **widths})


def go(ctx, spin, path: str, mode: str = "", tab=None):
    tab = tab or ctx.commands.active_tab()
    if mode:
        ctx.commands.set_view_mode(mode)
    tab.navigate(path)
    spin(lambda: not tab._loading and tab.path == path)
    spin(timeout=0.2)
    return tab


def select(tab, *names) -> None:
    from PySide6.QtCore import QItemSelectionModel
    model, view = tab.qmodel, tab.view
    flag = QItemSelectionModel.SelectionFlag
    view.selectionModel().clearSelection()
    for row in range(model.rowCount()):
        index = model.index(row, 0)
        if model.entry(index).name in names:
            view.selectionModel().setCurrentIndex(index, flag.Select | flag.Rows)
            view.scrollTo(index)


def window(ctx, spin, size=(1180, 740)):
    """The utility window that was just opened, and its tab."""
    spin(lambda: ctx.utilities.windows and ctx.utilities.windows[-1].tab is not None)
    w = ctx.utilities.windows[-1]
    w.resize(*size)
    return w, w.tab


def photos(ctx, spin) -> None:
    """Wait until the thumbnails are there."""
    spin(timeout=2.5)


# -- the pictures -----------------------------------------------------------------------------
def expand(tab, spin, *paths) -> None:
    """Open these folders in the Tree view."""
    model = tab.qmodel
    for path in paths:
        index = model.index(0, 0).parent()
        for part in path.split("/"):
            index = next(model.index(r, 0, index) for r in range(model.rowCount(index))
                         if model.entry(model.index(r, 0, index)).name == part)
        tab.view.expand(index)
        spin(lambda: model.rowCount(index) > 0)
        spin(timeout=0.2)


def hero(ctx, spin, theme: str):
    from PySide6.QtCore import QItemSelectionModel
    ctx.commands.set_theme(theme)
    ctx.main.resize(1600, 960)
    columns(ctx, ("name", "size", "type"), name=290, size=74, type=110)
    tab = go(ctx, spin, HOME, "tree")
    ctx.main.panel_area.active_panel.open_tab(f"{HOME}/Documents", activate=False)
    ctx.commands.split_panel("right")
    right = go(ctx, spin, f"{HOME}/Pictures/2025 Islands")
    ctx.settings.set("utilities.usage", "tab")
    ctx.commands.open_disk_usage(HOME)
    spin(lambda: ctx.commands.active_tab() is not right and ctx.commands.active_tab().scan is not None)
    ctx.main.panel_area.set_active(ctx.main.panel_area.panels[0])
    ctx.main.set_info_visible(True)
    ctx.main.set_terminal_visible(True)
    ctx.main.resizeDocks([ctx.main.terminal_dock], [170], _vertical())
    ctx.main.resizeDocks([ctx.main.sidebar_dock, ctx.main.info_dock], [190, 330], _horizontal())
    spin(timeout=1.5)
    ctx.main.terminal._send("clear; git -C Projects/weather-station log --oneline --decorate\r")
    expand(tab, spin, "Pictures", "Pictures/2025 Islands")
    folder = next(i for i in (tab.qmodel.index(r, 0) for r in range(tab.qmodel.rowCount()))
                  if tab.qmodel.entry(i).name == "Pictures")
    islands = next(i for i in (tab.qmodel.index(r, 0, folder) for r in range(tab.qmodel.rowCount(folder)))
                   if tab.qmodel.entry(i).name == "2025 Islands")
    flag = QItemSelectionModel.SelectionFlag
    tab.view.selectionModel().setCurrentIndex(tab.qmodel.index(3, 0, islands), flag.ClearAndSelect | flag.Rows)
    spin(timeout=2.5)
    return ctx.main


def _vertical():
    from PySide6.QtCore import Qt
    return Qt.Orientation.Vertical


def _horizontal():
    from PySide6.QtCore import Qt
    return Qt.Orientation.Horizontal


@shot
def logo(ctx, spin):
    from PySide6.QtCore import QSize
    return ctx.icons.app_icon().pixmap(QSize(128, 128), 2.0)


@shot
def overview_dark(ctx, spin):
    return hero(ctx, spin, "dark")


@shot
def overview_light(ctx, spin):
    return hero(ctx, spin, "light")


@shot
def view_icons(ctx, spin):
    ctx.main.resize(1120, 640)
    ctx.commands.set_view_mode("icons")
    ctx.commands.set_zoom(4)
    tab = go(ctx, spin, f"{HOME}/Pictures/2025 Islands")
    photos(ctx, spin)
    select(tab, tab.qmodel.entry(tab.qmodel.index(1, 0)).name)
    return ctx.main


@shot
def view_tree(ctx, spin):
    ctx.main.resize(1120, 640)
    tab = go(ctx, spin, f"{HOME}/Projects", "tree")
    expand(tab, spin, "weather-station", "weather-station/station", "website")
    return ctx.main


@shot
def view_columns(ctx, spin):
    ctx.main.resize(1120, 560)
    tab = go(ctx, spin, f"{HOME}/Projects", "columns")
    select(tab, "weather-station")
    spin(timeout=0.8)
    return ctx.main


@shot
def panels(ctx, spin):
    ctx.main.resize(1440, 800)
    columns(ctx, ("name", "size", "type", "modified"), name=210, size=74, type=116, modified=146)
    go(ctx, spin, f"{HOME}/Documents", "details")
    ctx.commands.set_panel_layout("main_side2")
    spin(timeout=0.3)
    for panel, path in zip(ctx.main.panel_area.panels[1:], (f"{BACKUP}/Backup 2025/Documents", f"{HOME}/Downloads")):
        go(ctx, spin, path, tab=panel.active_tab)
    first = ctx.main.panel_area.panels[0]
    first.open_tab(f"{HOME}/Pictures", activate=False)
    ctx.main.panel_area.set_active(first)
    return ctx.main


@shot
def vertical_tabs(ctx, spin):
    ctx.main.resize(1120, 560)
    columns(ctx, ("name", "size", "type", "modified"), name=250, size=74, type=130, modified=150)
    ctx.settings.set("tabs.position", "list_left")
    ctx.commands.apply_tabs()
    go(ctx, spin, f"{HOME}/Documents", "details")
    panel = ctx.main.panel_area.active_panel
    for path in ("Pictures/2025 Islands", "Projects/weather-station", "Downloads", "Music"):
        panel.open_tab(f"{HOME}/{path}", activate=False)
    spin(timeout=0.6)
    return ctx.main


@shot
def search(ctx, spin):
    ctx.commands.open_search([HOME, BACKUP])
    w, tab = window(ctx, spin)
    state = tab.get_state()
    state["spec"].update(locations=[HOME, BACKUP], name="report|budget")
    state["filters_open"] = True
    tab.restore(state)
    tab.name_edit.setText("report|budget !draft")
    spin(timeout=4.0)
    return w


@shot
def rename(ctx, spin):
    ctx.settings.set("utilities.rename", "window")
    folder = f"{HOME}/Pictures/2025 Islands"
    ctx.main.panel_area.active_panel.active_tab.navigate(folder)
    spin(timeout=0.5)
    ctx.commands.open_rename()
    w, tab = window(ctx, spin, (1500, 820))
    from explorer.core.rename_rules import RenameRules
    tab.write_rules(RenameRules(name_mode="fixed", name_text="Islands", num_mode="suffix", num_pad=3, ext_mode="lower"))
    tab.schedule_preview()
    spin(timeout=1.0)
    return w


@shot
def transfers(ctx, spin):
    ctx.settings.set("transfers.popup", "never")
    ctx.settings.set("transfers.show_in", "window")
    target = f"{BACKUP}/Camera"
    first = ctx.transfers.start([f"{HOME}/Documents"], target, False)
    spin(lambda: first.state in ("done", "failed", "cancelled"))
    t = ctx.transfers.start([f"{HOME}/Pictures", f"{HOME}/Music"], target, False)
    ctx.transfer_ui.show(t)
    w = ctx.transfer_ui.window
    w.resize(1000, 700)
    spin(lambda: t.total_bytes and t.done_bytes > 0.62 * t.total_bytes)
    pixmap = w.grab()
    ctx.transfers.cancel(t)
    return pixmap


@shot
def history(ctx, spin):
    H = ctx.history
    pics, docs = f"{HOME}/Pictures", f"{HOME}/Documents"
    H.record("create", [{"src": "", "dst": f"{docs}/Letters", "dir": True}])
    H.record("copy", [{"src": f"{pics}/{a}", "dst": f"{BACKUP}/Camera/{a}", "dir": True} for a in
                      ("2023 Mountains", "2024 Coast", "2025 Islands")])
    H.record("trash", [{"src": f"{HOME}/Downloads/{n}", "dst": "", "dir": False} for n in ("old-setup.exe", "draft (2).docx")])
    H.record("move", [{"src": f"{HOME}/Downloads/manual.pdf", "dst": f"{docs}/manual.pdf", "dir": False}])
    H.record("rename", [{"src": f"{pics}/2024 Coast/IMG_{1070 + i * 7}.jpg", "dst": f"{pics}/2024 Coast/Coast {i + 1:03}.jpg",
                         "dir": False} for i in range(12)], source="Rename tab")
    ctx.commands.open_history()
    w, tab = window(ctx, spin, (1080, 560))
    from PySide6.QtWidgets import QTreeView
    tree = tab.findChild(QTreeView)
    tree.expand(tree.model().index(0, 0))
    spin(timeout=0.5)
    return w


@shot
def disk_usage(ctx, spin):
    ctx.commands.open_disk_usage(HOME)
    w, tab = window(ctx, spin, (1180, 780))
    spin(lambda: tab.scan is not None)
    spin(timeout=0.6)
    return w


def _duplicates(ctx, spin, size):
    ctx.settings.set("duplicates.min_folder_mb", 0)
    ctx.settings.set("duplicates.group_parents", False)
    ctx.commands.open_duplicates([HOME, BACKUP])
    w, tab = window(ctx, spin, size)
    spin(lambda: tab.folder_result is not None)
    spin(timeout=0.6)
    return w, tab


@shot
def duplicates(ctx, spin):
    return _duplicates(ctx, spin, (1640, 500))[0]


@shot
def duplicates_merge(ctx, spin):
    w, tab = _duplicates(ctx, spin, (1640, 980))
    merge = tab.merge
    merge.open(None, [f"{HOME}/Projects/website", f"{BACKUP}/Backup 2025/Projects/website", f"{HOME}/Downloads/website (1)"], "website")
    tab.stack.setCurrentIndex(1)
    spin(lambda: merge.plan is not None and merge.plan.checked and merge._check_token is None)
    merge.set_target(0)
    spin(timeout=0.8)
    return w


@shot
def duplicates_files(ctx, spin):
    ctx.settings.set("duplicates.files_skip_folders", False)
    w, tab = _duplicates(ctx, spin, (1640, 640))
    tab.tabs.setCurrentIndex(1)
    spin(lambda: tab.files_result is not None)
    spin(timeout=0.6)
    return w


@shot
def sync(ctx, spin):
    """A folder and its copy on the backup drive, the same once; since then both were changed."""
    mine, copy = f"{HOME}/Work", f"{BACKUP}/Work"
    now = time.time()

    def put(root, rel, size, days):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(os.urandom(size))
        os.utime(path, (now - days * 86400,) * 2)
    for rel, size, days in (("Documents/Budget 2026.xlsx", 84_000, 21), ("Documents/Contract.pdf", 1_400_000, 284),
                            ("Documents/First draft.docx", 46_000, 190), ("Documents/Meeting notes.md", 12_000, 18),
                            ("Photos/front.png", 2_200_000, 78), ("Photos/Harbour.jpg", 1_900_000, 78), ("Website/app.js", 210_000, 29),
                            ("Website/index.html", 14_000, 29), ("Website/style.css", 42_000, 80), ("Plans.txt", 4_000, 340)):
        put(mine, rel, size, days)
    shutil.copytree(mine, copy)
    ctx.main.resize(1440, 800)
    ctx.commands.open_sync([mine, copy])
    tab = ctx.commands.active_tab()
    spin(lambda: tab.found is not None)
    tab.synchronise()                                # (from now on it knows what they held)
    spin(lambda: not tab._running)
    put(mine, "Documents/Budget 2026.xlsx", 91_000, 4)
    put(mine, "Documents/Meeting notes.md", 14_000, 5)
    put(copy, "Documents/Meeting notes.md", 13_000, 3)
    os.remove(f"{copy}/Documents/First draft.docx")
    os.rename(f"{mine}/Photos/front.png", f"{mine}/Photos/cover.png")
    put(mine, "Photos/Lighthouse.jpg", 2_100_000, 6)
    put(mine, "Photos/Old town.jpg", 1_800_000, 6)
    put(copy, "Photos/Sunset.jpg", 1_900_000, 9)
    put(mine, "Website/app.js", 220_000, 8)
    put(copy, "Website/index.html", 15_000, 7)
    tab.start()
    spin(lambda: not tab._scanning)
    spin(timeout=0.8)
    ctx.commands.status("")
    return ctx.main


@shot
def compress(ctx, spin):
    ctx.settings.set("archives.compress_in", "window")
    ctx.compress_ui.show([f"{HOME}/Projects/weather-station", f"{HOME}/Projects/website", f"{HOME}/Documents/Meeting notes.md"])
    panel = ctx.compress_ui.panel
    panel.name_edit.setText("projects")
    panel.exclude.setText("*.tmp; .git; node_modules")
    ctx.compress_ui.window.resize(860, 520)
    spin(lambda: "files" in panel.estimate.text())
    return ctx.compress_ui.window


@shot
def extract(ctx, spin):
    from explorer.ui.extract_dialog import ExtractDialog
    here = f"{HOME}/Projects"
    dialog = ExtractDialog(ctx, f"{HOME}/Downloads/website-backup.zip", None, "", here)
    dialog.resize(820, 640)
    dialog.show()
    spin(lambda: dialog.plan is not None and dialog.extract_btn.isEnabled())
    dialog.into_check.setChecked(False)
    spin(timeout=1.0)
    return dialog


@shot
def pods(ctx, spin):
    ctx.main.resize(1120, 520)
    from explorer.services import pod_links
    pod = f"{HOME}/Desktop/Annual report"
    pod_links.create_pod(os.path.dirname(pod), os.path.basename(pod))
    ctx.pods.add(pod)
    ctx.commands.add_to_pod(pod, [f"{HOME}/Documents/Annual report 2025.docx", f"{HOME}/Documents/Budget 2025.xlsx",
                                  f"{HOME}/Documents/Invoices", f"{HOME}/Pictures/2025 Islands",
                                  f"{HOME}/Projects/weather-station/README.md"])
    spin(lambda: len([n for n in os.listdir(pod) if not n.startswith(".")]) == 5)
    tab = go(ctx, spin, pod, "details")
    select(tab, "Budget 2025.xlsx")
    return ctx.main


@shot
def info_panel(ctx, spin):
    ctx.main.resize(1240, 900)
    columns(ctx, ("name", "size", "type"), name=250, size=84, type=140)
    ctx.main.set_info_visible(True)
    ctx.main.resizeDocks([ctx.main.info_dock], [400], _horizontal())
    tab = go(ctx, spin, f"{HOME}/Videos", "details")
    select(tab, "Coast walk.mkv")
    spin(timeout=4.0)
    return ctx.main


@shot
def terminal(ctx, spin):
    ctx.main.resize(1120, 680)
    go(ctx, spin, f"{HOME}/Projects/weather-station", "details")
    ctx.main.set_terminal_visible(True)
    ctx.main.resizeDocks([ctx.main.terminal_dock], [280], _vertical())
    spin(timeout=1.5)
    ctx.main.terminal._send("clear; ls\rgit log --oneline --decorate\rgit status\r")
    spin(timeout=1.5)
    return ctx.main


@shot
def themes(ctx, spin):
    """Six themes, two rows of three."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    ctx.main.resize(760, 470)
    columns(ctx, ("name", "size", "type"), name=240, size=80, type=130)
    tab = go(ctx, spin, f"{HOME}/Documents", "details")
    select(tab, "Budget 2026.xlsx")
    parts = []
    for name in ("dracula", "nord", "catppuccin_mocha", "github_light", "solarized_light", "rose_pine_dawn"):
        ctx.commands.set_theme(name)
        spin(timeout=0.5)
        parts.append(ctx.main.grab().toImage().scaledToWidth(660, Qt.TransformationMode.SmoothTransformation))
    gap, w, h = 14, parts[0].width(), parts[0].height()
    sheet = QImage(3 * w + 4 * gap, 2 * h + 3 * gap, QImage.Format.Format_RGB32)
    sheet.fill(QColor("#3b4048"))
    p = QPainter(sheet)
    for i, part in enumerate(parts):
        part.setDevicePixelRatio(1)
        p.drawImage(gap + (i % 3) * (w + gap), gap + (i // 3) * (h + gap), part)
    p.end()
    return sheet


@shot
def settings(ctx, spin):
    ctx.commands.open_settings("appearance")
    w, _tab = window(ctx, spin, (1060, 720))
    spin(timeout=0.8)
    return w


@shot
def shortcuts(ctx, spin):
    ctx.commands.open_settings("keyboard")
    w, _tab = window(ctx, spin, (1060, 620))
    spin(timeout=0.8)
    return w


@shot
def drives(ctx, spin):
    ctx.main.resize(1120, 640)
    columns(ctx, ("name", "size", "type"), name=380, size=110, type=220)
    go(ctx, spin, "computer://", "details")
    spin(timeout=0.8)
    return ctx.main


@shot
def cloud(ctx, spin):
    from explorer.core import cloud as states
    from explorer.services.cloud_providers import CloudRoot
    ctx.main.resize(1120, 480)
    ctx.cloud.set_roots([CloudRoot("OneDrive", "OneDrive", f"{HOME}/OneDrive", "", can_pin=True)])
    columns(ctx, ("name", "badges", "status", "size", "type", "modified"), name=240, modified=140)
    tab = go(ctx, spin, f"{HOME}/OneDrive", "details")
    online = ("Contract.pdf", "Harbour.jpg", "Scan 0012.pdf")
    for e in tab.listing.all_entries:                # (only Windows and macOS really tell: shown as they do)
        e.cloud = states.ONLINE if e.name in online else states.PINNED if e.name == "Budget.xlsx" else states.LOCAL
    tab.qmodel._cloud_roots.clear()
    ctx.icons.clear()
    tab.view.viewport().repaint()
    return ctx.main


@shot
def open_with(ctx, spin):
    from explorer.ui.open_with import OpenWithDialog
    path = f"{HOME}/Pictures/2025 Islands/{sorted(os.listdir(HOME + '/Pictures/2025 Islands'))[0]}"
    dialog = OpenWithDialog(ctx.main, ctx, path, ["image/jpeg"])
    dialog.show()
    spin(timeout=2.5)
    return dialog


@shot
def connect(ctx, spin):
    from explorer.ui.dialogs import ConnectionDialog
    dialog = ConnectionDialog(ctx.main, {"name": "Media", "protocol": "smb", "host": "nas.local", "user": "alex",
                                         "password": "not a real one", "initial_path": "/media"}, "the system keyring")
    dialog.show()
    return dialog


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inside"]:
        sys.exit(inside(sys.argv[2]))
    sys.exit(main(sys.argv[1:]))
