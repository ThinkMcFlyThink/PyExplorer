"""Settings -> Utilities: a page for each of them, which says first where it opens."""
from __future__ import annotations

from ..transfer_order import ORDERS
from .model import Group as G, Page, Setting, Setting as S

TITLE, ICON = "Utilities", "utilities"

WINDOW_OR_TAB = (("window", "A window of its own"), ("tab", "A tab in the main window"))
_MOVES = "Its “Open as tab” / “Open in a window” button moves it at any time."
_ITS_OWN = "Its other options are in the utility itself, which remembers them."


def _opens_in(key: str, label: str = "Opens in", text: str = _MOVES) -> Setting:
    """Where a utility opens. ``key``: its kind (utilities.<kind>), or a whole key for those with one of their own."""
    return S(key if "." in key else f"utilities.{key}", label, text, kind="choice", options=WINDOW_OR_TAB,
             keywords="utilities utility popup")


PAGES = (
    Page("activity", "Activity", "activity", "What PyExplorer is doing now, and what it did last (Ctrl+Shift+J).", groups=(
        G("Activity", (_opens_in("activity"),)),
    )),
    Page("archives", "Archives", "archive", "Zip, 7z, tar and other archives: opening, extracting and making "
         "them. Right-click an archive to extract it, or files to compress them.", groups=(
        G("Opening", (
            S("archives.double_click", "Double-clicking an archive", "Zip, 7z, RAR and tar archives. Either way, "
              "the right-click menu offers the other.", kind="choice",
              options=(("browse", "Opens it like a folder"), ("app", "Opens it in its app"))),
        )),
        G("Extracting", (
            S("archives.conflicts", "Files that already exist", "What the Extract dialog starts with. Its preview "
              "shows each one before anything happens.", kind="choice",
              options=(("ask", "Ask each time"), ("replace", "Overwrite them"), ("skip", "Skip them"),
                       ("rename", "Keep both (rename the new ones)"))),
            S("archives.new_folder", "Extract into a new folder", "With Extract here, and what the Extract dialog starts with.", kind="choice",
              options=(("auto", "When the archive holds several items"), ("always", "Always"), ("never", "Never")),
              keywords="subfolder own"),
        )),
        G("Compressing", (
            S("archives.format", "Format", "For “Compress to …” and the Compress panel.", kind="choice",
              options=(("zip", "ZIP (opens everywhere)"), ("7z", "7z (smaller; needs 7-Zip)"),
                       ("tar.gz", "TAR + gzip"), ("tar.xz", "TAR + XZ"), ("tar.bz2", "TAR + bzip2"))),
            S("archives.level", "Compression", "", kind="choice",
              options=((0, "Store (no compression)"), (1, "Fastest"), (3, "Fast"), (5, "Normal"),
                       (7, "Maximum"), (9, "Ultra"))),
            _opens_in("archives.compress_in", "The Compress panel opens in"),
         ), note="7z, RAR, ISO and other formats, passwords and split archives use 7-Zip when it is installed "
                 "(free from 7-zip.org, or the 7zip / p7zip package on Linux). ZIP and TAR always work."),
    ), keywords="zip 7z rar tar gz extract unzip compress unpack"),
    Page("rename", "Bulk rename", "rename", "Renaming many files at once (Ctrl+F2).", groups=(
        G("Bulk rename", (_opens_in("rename"),)),
    )),
    Page("checksums", "Checksums", "checksum", "Lists of checksums: making them, and checking files against them.", groups=(
        G("Checksums", (_opens_in("checksums"),), note=_ITS_OWN),
    ), keywords="hash verify sha256 md5 sfv"),
    Page("usage", "Disk usage", "treemap", "What takes up the space on a drive or in a folder.", groups=(
        G("Disk usage", (
            _opens_in("usage"),
            S("usage.share_index", "Share what is read with Search", "A folder Search has indexed opens in Disk usage "
              "at once, and one Disk usage has read can be searched at once: the disk is read once for both. "
              "Off: Disk usage reads the disk itself every time.", keywords="wiztree scan cache reuse share index"),
        )),
    )),
    Page("duplicates", "Duplicates", "duplicates", "Folders and files you have more than once.", groups=(
        G("Duplicates", (_opens_in("duplicates"),), note=_ITS_OWN),
    ), keywords="copies same"),
    Page("history", "History", "history", "What you did to your files, and Undo (Ctrl+H).", groups=(
        G("History", (
            _opens_in("history"),
            S("history.keep", "Keep the history after closing", "Off: it is forgotten when PyExplorer closes."),
            S("history.days", "Keep it for", "", kind="int", minimum=0, maximum=3650, step=10, suffix=" days", special="No limit",
              keywords="age old"),
            S("history.actions", "Keep at most", "The oldest go first. (One action can be a thousand files.)", kind="int", minimum=50,
              maximum=20_000, step=100, suffix=" actions"),
            S("", "Clear the history", "Your files are not touched - only the list is cleared.", kind="action",
              button="Clear history…", apply="clear_history"),
        )),
    )),
    Page("pods", "Pods", "pod", "Every Pod you have, as cards. A Pod is a folder of links: what you put in it stays where it is.", groups=(
        G("Pods", (
            _opens_in("pods"),
            S("pods.previews", "Pictures on the cards", "Thumbnails of what is in each Pod. Off: the cards are lower, and more of them "
              "fit.", keywords="preview thumbnail"),
            S("pods.sizes", "How big the originals are", "Worked out in the background, for one Pod after the other: linked folders are "
              "read through for it. The result is kept for a day.", kind="choice",
              options=(("local", "On this computer's drives"), ("all", "On network drives, too"), ("never", "Never")),
              keywords="size folder"),
        )),
    ), keywords="links collection"),
    Page("search", "Search", "search", "Finding files by name and by what is in them (Ctrl+F), and the index that "
         "makes it quick.", groups=(
        G("Searching", (
            _opens_in("search"),
            S("search.live", "Search as you type", "Off: press Enter to search."),
            S("search.max_results", "Show at most", "A search stops listing results after this many.", kind="int",
              minimum=1000, maximum=5_000_000, step=10_000, suffix=" results"),
        )),
        G("Index", (
            S("search.refresh_minutes", "Re-read the disk after", "An older index still answers straight away "
              "(in Search and Disk usage) and is brought up to date in the background.", kind="int", minimum=0,
              maximum=1440, step=5, suffix=" min", special="Never"),
            S("search.index_network", "Include network and cloud drives in “Whole computer”", "They can be slow "
              "to read."),
            S("search.skip_folders", "Never index", "Folders to leave out, one per line.", kind="lines",
              placeholder="/path/to/folder\n…", keywords="exclude ignore"),
            S("search.workers", "Parallel readers for network folders", "At most.", kind="int", minimum=0, maximum=32,
              special="Automatic"),
            S("search.load_at_start", "Load the index when PyExplorer starts", "On: the first search is instant. "
              "Off: the index takes no memory until you search (about 40 MB per million files); the first "
              "search then waits a moment while it loads.", restart=True, keywords="memory ram lazy"),
            S("search.keep_minutes", "Let go of the index after", "This long without a search or Disk usage: it leaves "
              "memory, and the next one loads it again.", kind="int", minimum=0, maximum=1440, step=5, suffix=" min",
              special="Never", keywords="memory ram unload"),
            S("search.max_index_entries", "Index size limit", "About 40 bytes of memory per item, 55 while you search.",
              kind="int", minimum=100_000, maximum=50_000_000, step=100_000, suffix=" items"),
            S("", "Update the index", "Re-read every indexed place now, in the background.", kind="action",
              button="Update now", apply="update_all_search_indexes"),
        )),
    )),
    Page("settings", "Settings", "settings", "What you are looking at (Ctrl+,).", groups=(
        G("Settings", (_opens_in("settings"),)),
    )),
    Page("sync", "Sync", "sync", "Keeping two to five folders the same.", groups=(
        G("Sync", (_opens_in("sync"),), note=_ITS_OWN),
    ), keywords="synchronise synchronize folders mirror backup"),
    Page("transfers", "Transfers", "transfer", "Copying and moving files (Ctrl+J).", groups=(
        G("Copying", (
            S("transfers.conflicts", "Files that already exist", "Folders of the same name are always merged.", kind="choice",
              options=(("ask", "Ask each time"), ("rename", "Keep both (the new one gets a number)"), ("skip", "Skip them"),
                       ("overwrite", "Overwrite them without asking")), keywords="conflict replace overwrite same name"),
            S("transfers.verify", "Verify every file", "Each copy is read back and compared with a checksum of the "
              "original.", keywords="checksum"),
            S("transfers.algorithm", "Checksum", "", kind="choice",
              options=(("blake2b", "BLAKE2b (fast, built in)"), ("xxh3", "xxHash3 (fastest; needs the xxhash package)"),
                       ("md5", "MD5"), ("sha1", "SHA-1"), ("sha256", "SHA-256")), keywords="hash"),
            S("transfers.verify_from_disk", "Read the copy back from the disk itself", "Not from memory: catches "
              "faulty drives (local drives only; on Windows, files up to 64 MB)."),
            S("transfers.small_files", "Small files", "Together, a thousand small files wait for the disk once "
              "instead of a thousand times. Each is checked all the same, and gets its name only then.",
              kind="choice", options=(("auto", "Together, as it suits the disks (much faster)"),
                                      ("one", "One at a time")), keywords="speed fast slow many parallel group"),
        )),
        G("Order", (
            S("transfers.order", "Which files go first", "Also in the transfer window, while files are copied, and in "
              "Sync, for that sync only. Automatic is the quickest with a hard disk.", kind="choice",
              options=tuple((key, order.label) for key, order in ORDERS.items()),
              keywords="order sort alphabetical size small large big newest oldest date priority sequence"),
            S("transfers.order_scope", "By size or date", "", kind="choice",
              options=(("all", "All the files of a transfer together"), ("folder", "One folder at a time")),
              keywords="order sort global within folder scope"),
            S("transfers.order_group_mb", "By size: keep files together below", "Files smaller than this count as "
              "equally big, and go folder by folder: a disk is much quicker with them that way.", kind="int", minimum=0,
              maximum=10_000, suffix=" MB", special="Off: strictly by size", keywords="order group small tiny strict"),
            S("transfers.folders_first", "Make all folders first", "The whole folder structure, before the first "
              "file. Off: each folder is made when its first file comes, so that a copy that was stopped doesn't look "
              "complete.", keywords="order directory tree structure empty"),
        )),
        G("Transfer window", (
            _opens_in("transfers.show_in"),
            S("transfers.popup", "Opens by itself", "It never takes the keyboard away from what you are doing, and "
              "Ctrl+J opens it any time. Whatever you choose, it opens when a file fails.", kind="choice",
              options=(("long", "When a copy or move takes longer"), ("always", "For every copy and move"),
                       ("problems", "Only when something goes wrong")), keywords="pop up popup show focus"),
            S("transfers.popup_seconds", "“Longer” means more than", "For the choice above. The time a question waits for you "
              "doesn't count.", kind="int", minimum=1, maximum=600, suffix=" s",
              keywords="pop up popup delay"),
            S("transfers.flash", "Flash the taskbar when all is done", "While another program is in front.",
              keywords="notify notification alert finished"),
            S("transfers.close_when_done", "Close the window when everything went fine", ""),
            S("transfers.show_files", "List every file", "With a ✓ or ✗ for each."),
            S("transfers.plot", "Speed graph", "", kind="choice",
              options=(("smooth", "Smooth curve"), ("lines", "Straight lines")), keywords="plot chart"),
            S("transfers.keep_log", "Keep the list of transfers after closing", "Saved in transfers.json, and the "
              "files of each in the folder transfers beside it."),
        )),
    )),
)
