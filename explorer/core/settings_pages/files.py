"""Settings -> Files: what happens to files and folders, whatever they are shown in."""
from __future__ import annotations

from .. import menu_parts
from .model import Group as G, Page, Setting as S

TITLE, ICON = "Files", "folder"

PAGES = (
    Page("deleting", "Deleting", "trash", "What the Delete key does.", groups=(
        G("Deleting", (
            S("behaviour.use_trash", "Delete moves to the trash", "Off: Delete removes files for good. Network files "
              "are always deleted for good.", keywords="recycle bin"),
            S("behaviour.confirm_delete", "Ask before moving to the trash", ""),
            S("behaviour.confirm_erase", "Ask before deleting for good", "Off: Shift+Delete removes files at once, and "
              "nothing brings them back. Emptying the trash always asks.", keywords="permanently confirm shift"),
        )),
    )),
    Page("names", "New names", "file-new", "What new files and folders, second copies and copied paths look like.", groups=(
        G("New files and folders", (
            S("behaviour.new_folder_name", "A new folder is called", "Until you type another name.", kind="text",
              placeholder="New folder", keywords="create default"),
            S("behaviour.new_file_name", "A new file is called", "Its ending says what it opens in: notes.md, script.py…",
              kind="text", placeholder="New file.txt", keywords="create default extension"),
        )),
        G("Copies", (
            S("behaviour.copy_names", "When a name is taken", "For Duplicate, and wherever you keep both files.", kind="choice",
              options=(("brackets", "report (2).pdf"), ("underscore", "report_2.pdf"), ("word", "report - Copy.pdf")),
              keywords="duplicate number second conflict"),
        )),
        G("Copy path", (
            S("behaviour.copy_path_as", "Paths are copied", "What Copy path puts on the clipboard.", kind="choice",
              options=(("plain", "As they are"), ("quoted", "In quotes (for a command line)"),
                       ("uri", "As an address (file:///…)"), ("slashes", "With / between folders, on Windows too")),
              keywords="clipboard quotes uri url slash"),
        )),
    )),
    Page("opening", "Opening and dragging", "external", "What a drop does, and how much opens at once.", groups=(
        G("Dragging", (
            S("behaviour.drop_action", "Files you drop are", "With no key held. Ctrl always copies, Shift always moves, and "
              "the line at the bottom of the view says what will happen.", kind="choice",
              options=(("auto", "Moved on the same drive, copied to another"), ("copy", "Always copied"),
                       ("move", "Always moved")), keywords="drag drop copy move"),
            S("mouse.drag_distance", "A drag starts after", "Further, if files are dragged by accident.", kind="int", minimum=0,
              maximum=60, suffix=" px", special="System default", apply="apply_mouse", keywords="drag threshold accident"),
        )),
        G("Opening", (
            S("behaviour.open_at_once", "Open together at most", "With thousands of files selected, Enter opens only so many.",
              kind="int", minimum=1, maximum=500, suffix=" files", keywords="many limit"),
        )),
    )),
    Page("context_menu", "Right-click menu", "menu", "Leave out what you never use. The menu bar and the shortcuts keep it.",
         groups=tuple(G(title, tuple(S(part.key, part.label, part.help, keywords="context " + part.keywords) for part in parts))
                      for title, parts in menu_parts.PARTS.items()), keywords="context right click rightclick"),
    Page("refreshing", "Refreshing", "refresh", "Noticing what other programs change.", groups=(
        G("Keeping folders up to date", (
            S("behaviour.watch_folders", "Refresh when files change", "Open folders update by themselves when "
              "another program changes them.", keywords="auto refresh watch"),
            S("behaviour.watch_interval_ms", "Check for changes every", "Shorter is quicker to notice, longer is "
              "lighter on network shares.", kind="int", minimum=250, maximum=10000, step=250, suffix=" ms"),
        )),
    )),
    Page("tags", "Tags", "tag", "Names with a colour for any file or folder. Right-click an item → Tags to give it one; "
         "type tag:work in the filter or in Search to find them.", groups=(
            G("Files", (
                S("tags.in_files", "Keep tags in the files themselves", "As Dolphin and Finder do it: they see the same "
                  "tags, and a tag goes along when another program moves the file. Off: only in PyExplorer's own list.",
                  platforms=("linux", "mac"), keywords="extended attributes xattr"),
            )),
         ), custom="tags", keywords="labels colours colors finder dolphin"),
)
