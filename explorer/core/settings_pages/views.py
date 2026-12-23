"""Settings -> Views: how folders are shown. What goes for every view, and a page for each thing to set about them."""
from __future__ import annotations

from .. import grouping, thumbnail_kinds
from .model import Group as G, Page, Setting, Setting as S

TITLE, ICON = "Views", "eye"

def _icon_size(mode: str) -> Setting:
    return S(f"view.zoom.{mode}", "Icon size", "Also Ctrl + mouse wheel, in the view.", kind="choice", source=f"levels:{mode}",
             apply="apply_zoom", keywords="zoom bigger smaller")


PAGES = (
    Page("views", "All views", "views", "How folders are shown, in every tab.", groups=(
        G("View", (
            S("view.mode", "View", "Used by every tab. Ctrl+1 … Ctrl+5 switch it.", kind="choice", source="view_modes",
              apply="apply_view_mode"),
            S("view.show_hidden", "Show hidden files", "Files and folders whose names start with a dot (or are "
              "marked hidden). Ctrl+Shift+H.", apply="apply_show_hidden", keywords="dotfiles"),
            S("view.hide_names", "Hide these as well", "One per line: * is any text, a / at the end means folders only. Show hidden "
              "files brings them back.", kind="lines", placeholder="desktop.ini\n*.bak\n__pycache__/",
              keywords="exclude ignore pattern filter"),
            S("view.row_space", "Space between rows", "In every view but Icons, which has its own.", kind="choice",
              options=(("compact", "Compact"), ("normal", "Normal"), ("roomy", "Roomy")), keywords="density height padding dense"),
            S("view.tooltips", "Details when you point at a file", "Its size, date and whatever else is known, beside the mouse.",
              keywords="tooltip hover popup"),
        )),
    )),
    Page("formats", "Dates and sizes", "calendar", "How they are written, everywhere in PyExplorer.", groups=(
        G("Formats", (
            S("view.date_format", "Dates", "Pick one, or type your own pattern (strftime codes such as %d %m %Y).",
              kind="choice", source="date_formats", editable=True, keywords="time modified"),
            S("view.older_dates", "Older dates", "With relative dates: how the days before yesterday are written.",
              kind="choice", source="older_dates", editable=True, keywords="time modified relative am pm 12 hour"),
            S("view.size_units", "File sizes", "", kind="choice",
              options=(("binary", "1 KB = 1,024 bytes  (like Windows)"),
                       ("decimal", "1 kB = 1,000 bytes  (like macOS, GNOME and KDE)"),
                       ("iec", "1 KiB = 1,024 bytes  (IEC units)")), keywords="kilobytes megabytes units"),
            S("view.size_column", "In the Size column", "", kind="choice",
              options=(("short", "Short (1.5 MB)"), ("thousands", "In kilobytes (1,536 KB)"), ("bytes", "Every byte (1,572,864)")),
              keywords="exact bytes kilobytes"),
        )),
    )),
    Page("details", "Details and Tree", "view-details", "The two views with columns.", groups=(
        G("Columns", (
            S("view.visible_columns", "Columns", "In the Details and Tree views: tick the ones to show, drag a "
              "row up or down to move its column. In a view, drag a column's header, or right-click it.",
              kind="columns", keywords="order arrange reorder"),
        )),
        G("Details", (_icon_size("details"),)),
        G("Tree", (
            _icon_size("tree"),
            S("view.tree_indent", "Indent of each level", "How far what is in a folder is moved to the right.", kind="int", minimum=8, maximum=60, step=2, suffix=" px",
              keywords="indentation indent"),
        )),
        G("Rows", (
            S("view.alternate_rows", "Striped rows", "Every other row in the Details and Tree views is slightly "
              "darker, to help your eye follow a row.", keywords="alternating zebra"),
        )),
    )),
    Page("git", "Git", "branch", "What is shown in a folder that is in a Git repository.", groups=(
        G("Git", (
            S("git.enabled", "Look at Git repositories", "Off: none of the below, and Git is never run. Needs Git installed; "
              "not on network drives.", keywords="repository version control vcs status"),
            S("git.branch", "The branch", "At the end of the address bar, with a menu."),
            S("git.marks", "Marks on changed files", "On files that are modified, new or in conflict, and the folders they "
              "are in.", keywords="badges status"),
            S("git.ignored", "Marks on what Git ignores", "Build folders, caches and the like.", keywords="badges gitignore"),
        )),
    )),
    Page("icons_view", "Icons view", "view-icons", "Big icons or thumbnails, with the name underneath.", groups=(
        G("Icons view", (
            _icon_size("icons"),
            S("view.icon_name_lines", "Lines of a name", "A name that needs more is shortened.", kind="int", minimum=1, maximum=6,
              keywords="long names wrap"),
            S("view.icon_space", "Space between icons", "", kind="int", minimum=8, maximum=120, step=4, suffix=" px",
              keywords="gap grid spacing density"),
        )),
    )),
    Page("columns_view", "Columns view", "view-columns", "The folders above, beside this one.", groups=(
        G("Columns view", (
            _icon_size("columns"),
            S("view.columns_width", "Width of a column", "", kind="int", minimum=0, maximum=800, step=20, suffix=" px",
              special="Automatic"),
            S("view.columns_preview", "Look into the selected folder", "What is in it, in a column on the right.",
              keywords="preview"),
        )),
    )),
    Page("list", "List view", "view-list", "Many names at once.", groups=(
        G("List view", (
            _icon_size("list"),
            S("view.list_flow", "Items in List view", "Down, then across scrolls sideways, as Windows Explorer's List does. "
              "In a folder shown in groups they always go across.", kind="choice",
              options=(("across", "Across, then down (scrolls up and down)"), ("down", "Down, then across (scrolls sideways)")),
              keywords="fill horizontally vertically direction order columns rows"),
            S("view.list_cell_width", "Column width in List view", "", kind="int", minimum=120, maximum=600, step=10,
              suffix=" px"),
        )),
    )),
    Page("sorting", "Sorting and groups", "sort", "The order files are in, and headings between them.", groups=(
        G("Sorting", (
            S("view.sort_key", "Sort by", "Or click a column header.", kind="choice",
              options=(("name", "Name"), ("size", "Size"), ("type", "Type"), ("modified", "Date modified")),
              apply="apply_sort"),
            S("view.sort_reverse", "Descending", "Z to A, biggest first, newest first.", apply="apply_sort"),
            S("view.folders_first", "Folders first", "Folders above files, whatever the order.", apply="apply_sort"),
            S("view.natural_sort", "Numbers by their value", "“Part 2” comes before “Part 10”. Off: digit by digit, so “Part 10” "
              "comes first.", keywords="natural numeric alphabetical digits"),
        )),
        G("Groups", (
            S("view.group_by", "Group by", "Under headings like Today and Last week. A click on a heading selects what is "
              "under it, its arrow folds it.", kind="choice", apply="apply_group",
              options=(("none", "No groups"),) + tuple((key, way.label) for key, way in grouping.GROUPS.items()),
              keywords="groups headings sections date type"),
        )),
    )),
    Page("thumbnails", "Thumbnails", "picture", "Pictures of what is in your files.", groups=(
        G("Thumbnails", (
            S("view.thumbnails", "Thumbnails", "A picture of what is in the file instead of its type's icon, once the icons "
              "are big enough (Ctrl + mouse wheel).", keywords="preview cover"),
            S("thumbnails.from_icons", "In the Icons view, from", "Smaller icons say what type a file is instead.",
              kind="choice", source="sizes:icons", keywords="zoom level size threshold"),
            S("thumbnails.from_rows", "In the other views, from", "", kind="choice",
              options=tuple((px, f"{px} px") for px in (16, 20, 24, 32, 40, 48, 64)), keywords="zoom level size threshold"),
            S("thumbnails.network", "On network drives too", "Off: files on shares and servers show the icon of their type, and "
              "aren't read for a picture.", keywords="smb nas server slow"),
            S("thumbnails.keep_on_disk", "Keep them on disk", "So videos, books and big photos aren't read again "
              "each time a folder opens. On Linux they go where other file managers keep theirs (~/.cache/thumbnails): "
              "what one made, the others show at once.", keywords="cache"),
            S("thumbnails.max_mb", "Leave out pictures over", "A huge scan or panorama takes long to read.", kind="int",
              minimum=1, maximum=2000, step=10, suffix=" MB", keywords="limit size big"),
            S("thumbnails.memory_mb", "Memory for them", "Those seen last stay in it, and show at once when you come back.",
              kind="int", minimum=16, maximum=2048, step=32, suffix=" MB", keywords="ram cache"),
        )),
        G("Kinds of file", (
            *(S(f"thumbnails.{kind.key}", kind.label, kind.help, keywords=kind.keywords)
              for kind in thumbnail_kinds.KINDS),
        ), note="Free helper programs make more of them: FFmpeg (videos, and album art in Ogg and other formats), "
                "7-Zip (CBR and CB7 comics), poppler-utils (PDFs, when Qt's PDF module is missing), and the "
                "Python packages Pillow and pillow-heif (AVIF, HEIC, JPEG 2000, Photoshop)."),
    )),
)
