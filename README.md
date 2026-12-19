# PyExplorer

A fast, modular, cross-platform file explorer written in Python with Qt (PySide6).

![PyExplorer on its own source folder: two panels (the active one outlined), pinned items and the Badges column, Disk usage with its treemap, the Info panel and the terminal](docs/screenshots/overview.png)

Built around one idea: **every part is a separate, replaceable piece**. Views,
file systems, search, file operations, the terminal and the sidebar each live in
their own module and talk to the rest through a small, documented interface.
New features (say, "multi-layer tabs") are added by writing a new piece, not by
rewriting the backend.

## Installing and running

You need Python 3.9 or newer.

```bash
pip install -r requirements.txt
python main.py              # restores your last session (or opens your home folder)
python main.py ~/Projects   # also opens an extra tab there
```

On Linux, if your distribution's Python complains about "externally managed"
packages, use a virtual environment first:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

**Required:** `PySide6` (the interface) and `pyte` (the terminal).
**Optional:** `xxhash` for faster checksums in Duplicates, `smbprotocol` for SMB/Samba shares (TrueNAS, Synology, Windows...),
`paramiko` for SFTP, `send2trash` for the most reliable trash, `pillow` for camera
details (EXIF) in the Info panel, and on Windows `pywinpty` for a full terminal.
Without them everything else still works. The network libraries are only loaded at the
first connection, so they take no memory until you use them.

**Optional programs** for the [Info panel](#the-info-panel-altp): FFmpeg (or MediaInfo)
for video and audio, 7-Zip for 7z/RAR/ISO archives, poppler-utils for PDFs. All are
free and in every Linux distribution, Homebrew, winget and Chocolatey.

## Features

| | |
|---|---|
| **Views** | Icons, List, Details, **Tree** (expandable folders, like Konqueror/Dolphin), **Columns** (the folders above the current one side by side, like macOS Finder; see [Columns view](#columns-view)). The view mode is **global**: switching changes every tab. **Drag box**: press on empty space (in Details and Tree, anywhere beside an item's icon and name) and drag. Everything the shaded box touches is selected; Ctrl or Shift adds to the selection, and holding it past an edge scrolls. It uses the theme's accent colour. **Columns**: drag a header to move its column - any column, Name too - or right-click a header to tick columns on and off and drag them into order (Name is always shown). Every column can be resized; the last one also fills the room left when the window is resized. **Click a header to sort** by that column, again for the other way - sizes, numbers, percentages and dates in their order, names naturally ("file 9" before "file 10"). Every list with columns works the same way - Disk usage, Duplicates, History, Activity, Rename, Transfers, Compress and Extract too - and each remembers its own columns, their order, widths and sort. **Pin** files and folders to the top of their folder (right-click → *Pin to top*); see [Pinning and badges](#pinning-items-to-the-top-and-badges). |
| **Zoom** | Ctrl + mouse wheel, Ctrl +/−/0, or the status-bar slider. Each view mode remembers its own size. Image thumbnails appear in Icons view. |
| **Speed** | Listings, search and the filter run off the UI thread and *stream* results in. Qt's views only draw what is on screen, so 100,000-file folders and slow network shares don't freeze the window (measured worst pause ≈ 0.1–0.2 s while 100k files stream in). |
| **Tabs** | Ctrl+T / Ctrl+W / Ctrl+Shift+T (reopen). Middle-click a folder to open it in a new tab. Drag tabs to reorder. **Drag a tab to another panel** (out of its bar - sideways towards the panel next door works too) and drop it on that panel's tabs, where a mark shows its place, or anywhere on its folder. A tab on another computer (SFTP, SMB, FTP, a mounted network share or mapped drive) has a small globe on its icon. **Vertical tabs**: the same tabs turned on their side, down the left or right of each panel, or a list with a row per tab (*Settings → Behaviour → Tabs*). |
| **Split view (F3)** | Commander-style two panels, or **any layout you like** (as in Terminator): split any panel right (Ctrl+Shift+E) or down (Ctrl+Shift+O), close one (Ctrl+Shift+W), or pick a ready-made layout (two side by side, two stacked, three, 2 × 2, one big + two). New tabs open on the side they were opened from. Shift+F5 / Shift+F6 copy / move to the other panel. F6 goes round the panels. See [Split view and panel layouts](#split-view-and-panel-layouts). |
| **Info panel (Alt+P)** | Details about the selected item on the right, far beyond size and date: every stream of a video (codec, resolution, HDR, audio languages, subtitles, chapters) with a frame from it, book covers and series, page counts, camera EXIF, PDF pages, what is inside archives, fonts drawn in their own face, and more. Does nothing at all while closed. See [The Info panel](#the-info-panel-altp). |
| **Terminal (F4)** | Your real shell (bash/zsh/fish; cmd/PowerShell on Windows with `pywinpty`) in a dock at the bottom, with colours and scroll-back. It `cd`s as you navigate (not while a program runs in it, and never into a name it can't type safely: see [Security](#security)). Ctrl+Shift+C / Ctrl+Shift+V copy/paste. It fits between the sidebar and the Info panel, or spans the whole width (*Settings → Terminal*). Its **colours** are the theme's; any of them can be one of your own (*Settings → Terminal → Colours*). |
| **Side panes** | The sidebar, terminal and Info panel can be dragged by their title bars to any edge of the window, or out of it (*Settings → Appearance → Lock the side panes* keeps them put). |
| **Sidebar** | Entirely user-defined categories. Add any folder, drive or network location to any category. Rename, reorder and delete categories. Drag items between them. Drag folders in from a view (or another app). Click a category's header (▾ / ▸ at its end) to fold it away. F9 toggles it. **Cloud, Drives and Network are live**: they show what is synced, plugged in or mounted *right now*. See [Drives, mounts and cloud storage](#drives-mounts-and-cloud-storage). |
| **Search (Ctrl+F)** | A **Search tab**: one or many folders/drives/shares, or the whole computer. Searches names as you type, Voidtools-Everything style, from an index: milliseconds over millions of files. Also text **inside** files, size, date, type, extensions, hidden files and excluded folders. Results are a normal file list: open, drag, copy, delete, rename. See [Search tab](#the-search-tab-ctrlf). |
| **Rename (Ctrl+F2)** | A **Rename tab** in the spirit of Bulk Rename Utility: Replace, Case, Remove, Move/Copy, Add, Numbering and Extension rules, with **Before / After** columns, conflict checks, safe renaming (swaps and chains) and Undo. F2 with several items selected opens it too. See [Rename tab](#the-rename-tab-ctrlf2). |
| **Transfers (Ctrl+J)** | PyExplorer's own copy/move, in the spirit of TeraCopy. **Verifies every file** by default, keeps going when a file fails, stops only if the drive fills up, and **won't start a transfer that wouldn't fit**. Per-file ✓/✗ list, speed plot, and a list of past transfers. Shows in a window or a tab whose tab is shaded with the progress, plus progress on the taskbar. See [Transfers](#transfers-ctrlj). |
| **Activity (Ctrl+Shift+J)** | An **Activity tab** listing everything running in the background (copies, moves, deletes on a server, downloads, undo) with a progress bar each, and the last ones that finished. Cancel any of them. Click the job in the status bar to open it. See [Activity tab](#the-activity-tab-ctrlshiftj). |
| **History (Ctrl+H)** | A **History tab** listing what you did to files: renames (also from the Rename tab), moves, copies, new folders/files, trash and permanent deletes. Undo a whole action or single files, newest first. Deletes are listed but can't be undone. See [History tab](#the-history-tab-ctrlh). |
| **Instant filter** | Just start typing in a folder (or Ctrl+I). |
| **Address bar** | Clickable breadcrumbs. Click a `›` for a sub-folder menu. Click empty space or press Ctrl+L to type a path (local paths auto-complete) or `sftp://user@host/path`. Drop files on a crumb to copy them there. |
| **Folder colours** | Right-click a folder → Folder colour (palette or custom). |
| **Cloud files** | OneDrive, Dropbox, Google Drive and iCloud folders are detected automatically. Each file gets a small badge showing the sync app's own icon, taken from the installed program: **greyed out + faded file** = cloud only, **full colour** = on this device, **full colour + dot** = always kept on this device. The tooltip and an optional **Status** column (right-click the column header) say it in words. On Windows, right-click → *Always keep on this device* / *Free up space*. Thumbnails and checksums never download cloud-only files by accident. *Show in system file manager* opens Explorer/Finder for OneDrive extras like Share or Version history. See [Cloud files](#cloud-files) below. |
| **Network** | **SMB/Samba** (TrueNAS, Synology, QNAP, Windows PCs), SFTP, FTP and FTPS, saved like WinSCP's site manager (Connect… button), or just typed in the address bar. Copy, paste, drag, search and the filter work like on any other folder. Shares already mounted by your system (Nemo/GVFS, `/etc/fstab`, `mount`, rclone) show up by themselves under Computer and in the sidebar's Network section. See [Network shares](#network-shares-smb--truenas). |
| **Disk usage** | What takes up the space, in the spirit of WizTree: a folder tree biggest first with % bars, file types, the largest files and a **treemap**. Right-click a folder or drive → *Analyse disk usage*. See [Disk usage](#disk-usage). |
| **Duplicates** | **Copies of folders**, even when they aren't exact (a Thumbs.db or a few extra photos don't hide a backup), listed as the **largest match** found, then **merged into one**: choose the copy to merge into, which version to keep when a file is different, and check every file in a table and a treemap. Also **duplicate files**, found in three passes. Right-click folders → *Find duplicates*. **Test build: nothing is merged or deleted yet.** See [Duplicates](#duplicates). |
| **Pods** | Folders of **links**: copy or drop files and folders into a Pod and they appear there without moving; deleting a Pod removes only the links. See [Pods](#pods). |
| **Archives** | Zip, 7z, RAR, tar, ISO… **open like folders** (double-click): browse, open files, copy things out. **Extract** with a preview of the result (new folders, files that already exist, what is renamed), or *Extract here*. **Compress** to zip, 7z or tar in a window or a tab, with level, password, split volumes and exclusions. See [Archives](#archives-zip-7z-tar). |
| **Files** | Copy/cut/paste **shared with other file managers** (Explorer, Finder, Dolphin, Nautilus), drag & drop **to and from other apps** (dropped on a mail app, files are attached; see [Dragging files](#dragging-files)), **Duplicate** (Ctrl+D: a copy next to each selected item, as "photo (2).jpg"), inline rename (F2), trash (Del) / permanent delete (Shift+Del), new folder/file, **Open with…** any installed application (right-click → *Open With* → *Other application…*; type to filter the list, or type a command - files no application is known for ask by themselves), conflict dialog (replace / skip / keep both), **pasted items are selected** when they arrive, progress + cancel in the status bar, properties with folder size and SHA-256. |
| **Session** | Tabs (including Search, Rename and History tabs with their settings), panels, split, per-tab history, scroll position, selection, expanded tree folders, window/dock layout and terminal state are all restored on the next start, and autosaved every 20 s. |
| **Toolbar** | Buttons for what you do most: *New ▾*, cut/copy/paste, rename, trash, *Sort ▾*, the view modes as one switch, hidden files, sidebar/split (with a menu of layouts)/terminal, the utility tabs (Rename, History, Transfers, Activity) and a search box. **Customizable**: right-click it, or *Settings → Toolbar* to add, remove and reorder buttons. See [The toolbar](#the-toolbar). |
| **Settings (Ctrl+,)** | A **Settings tab** with every option, applied as you change it, a search box that finds any setting, ↺ to put one back, editable **keyboard shortcuts** (F1), export / import / reset. See [Settings](#settings-ctrl). |
| **Gestures** | Optional extra shortcuts, each off until you switch it on in *Settings → Gestures*: double-click empty space to go up a folder, type `cmd` in the address bar to open a terminal there, double-click a tab to close it. See [Gestures](#gestures). |
| **Other** | Back/forward/up (also mouse back/forward buttons), show hidden (Ctrl+Shift+H or Alt+.), sort by name/size/type/date with folders first, auto-refresh when folders change on disk, **50 colour themes** (see [Themes](#themes)), a "Computer" view of drives + connections, and the current folder's name in the window title. |

### Name search syntax

| Query | Meaning |
|---|---|
| `holiday photo` | name contains both words |
| `jpg\|png` | either word |
| `!thumb` | name must *not* contain it |
| `"two words"` | exact phrase |
| `*.py`, `IMG_????.jpg` | wildcards (match the whole name) |
| `ext:jpg;png` | by extension |
| `file:` / `folder:` | only files / only folders |
| `size:>10mb`, `size:1mb..50mb` | by size |
| `dm:today`, `dm:7d`, `dm:>2024-01-31` | by date modified |
| `path:music` | match the full path |
| `regex:^IMG_\d+` | regular expression |

The same syntax works in the Search tab's Name box and in the instant filter (type in a
folder). `Aa` makes it case-sensitive, and the `?` button lists the syntax (click an
entry to insert it).

## Utility tabs

Search, Rename, History, Activity, Settings, Disk usage and Duplicates open in **a window of their own** by
default, like Transfers and Compress. Each has a button to move it into the main window **as a
tab** ("Open as tab") and back ("Open in a window"), and *Settings → Behaviour → Utilities open
in* chooses where each one starts. As tabs they sit in the tab bar beside folder tabs, can be
moved between panels, are saved with the session and reopen with Ctrl+Shift+T; they look
different on purpose: an accent-tinted tab, and a tinted header band across the top. A
utility in a window opens folders in the main window's current panel; Ctrl+W or Esc closes
the window.

### The Search tab (Ctrl+F)

Ctrl+F (or the magnifier in the address bar, or right-click a folder → *Search in this
folder…*) opens a Search tab for the current folder. Ctrl+F in the *Computer* view
searches the whole computer.

- **Look in:** any number of folders, drives, network shares or cloud folders
  (*+ Folder…*, *+ Drive*), or tick **Whole computer**: every local drive, plus network
  drives if you allow it in *Settings → Search*. The toolbar's search box (type, then Enter)
  opens a Search tab for the current folder too.
- **Name:** searched **as you type**, using the syntax above.
- **Contains:** text inside the files. Press Enter to run it; *Aa* matches case, *.\**
  makes it a regular expression, *W* matches whole words only. Results get a
  *Matching line* column with the matched text in ***bold italic***. Binary files are skipped.
- **Filters:** files and/or folders, extensions, size (at least / at most / between),
  date modified (today, last 7/30 days, last year, before / after / between dates),
  hidden files, and folders to skip (e.g. `node_modules, .git`).
- **Results** use the normal views (Details, List, Icons, Tree), so you can open, drag,
  copy, delete, use Open With and right-click as usual. *Open containing folder* opens a
  folder tab with the file selected. Select several and press F2 to bulk-rename them.

**How it's so fast:** the first search of a place reads it once and builds an **index**
of every name, size and date. All the names are stored in *one* long string, so a name
search is a single C-speed scan rather than a Python loop over millions of files. This
is the same idea that makes Voidtools' Everything fast. Measured on a test machine with
2.5 million files:

| | |
|---|---|
| Building the whole-computer index (first time only) | ~23 s, in the background |
| Loading it at the next start | ~0.5 s |
| A typical name search (`invoice`, `*.pdf`, `report 2024`) | 30–70 ms |
| Common words / filters (`python`, `ext:jpg;png`, "over 100 MB") | 0.1–0.4 s |
| Memory while loaded | ~80 MB per million files |

**Memory:** the saved index is loaded when PyExplorer starts, so the first search is
instant. Turn off *Settings → Search → Load the index when PyExplorer starts* and it takes
no memory until your first search, which then waits a moment while it loads.

**Keeping it current:** the index is saved in `~/.cache/pyexplorer/index` (or `index` inside
`PYEXPLORER_CONFIG_DIR` when that is set). An index inside a bigger one is dropped: the
bigger one answers for it. Changes made
by PyExplorer, and changes in folders open in a tab, are patched in within about 2
seconds. Anything else is caught by a background re-read when the index is older than
*Settings → Search → Re-read the disk after* (default 30 minutes). Searches still answer
instantly from the old index in the meantime, and open Search tabs refresh by themselves
when the new one is ready. *Tools → Update search index* (or the button in the tab)
re-reads now. Network folders are indexed too, but only for the session.

**Shared with Disk usage:** both read folders through the same indexes, so the disk is read
once for both. Search a folder, then open Disk usage on it (or the other way round), and the
second one answers straight away. If both start reading the same folder at the same moment,
one waits for the other and uses what it read. *Settings → Search → Share what is read with
Disk usage* turns this off.

### The Rename tab (Ctrl+F2)

Ctrl+F2 opens it for the current folder, with the selected items ticked if there are any.
F2 with **several** items selected, or right-click → *Bulk rename*, opens it for exactly
those items, including search results from many folders.

The list shows **Current name** and **New name** side by side, updating as you type.
New names are highlighted; a name that can't be used is shown in red (point at it to see why).
The rules panel opens exactly as tall as its contents; drag the divider to change that. Untick rows to
leave them alone (Space toggles the selected rows; *Tick: All / None / Invert / Selected*).
In folder mode you can show files and/or folders, filter by pattern (`*.jpg;*.png`) and
include subfolders.

The rules work on the name **without** its extension and apply in this order:

| Rule | What it does |
|---|---|
| **Case & Name** | Name: keep / remove / replace with fixed text / reverse. Case: lower, UPPER, Title, Sentence, iNVERT |
| **Replace** | Find → replace (optionally case-sensitive, or a regular expression with `\1` groups) |
| **Remove** | first N, last N, characters From–To, crop before/after a text, given characters, digits, trim ends, double spaces |
| **Move / Copy** | move or copy the first/last N characters to the start, end or a position, with a separator |
| **Add** | prefix, insert at a position, suffix, spaces between words (`HolidayPhoto` → `Holiday Photo`) |
| **Numbering** | prefix / suffix / insert; start, step, minimum digits (`001`), separator |
| **Extension** | same, lower, UPPER, Title, remove, new, add an extra one (`.tar` → `.tar.gz`) |

Positions count from 1, and negative positions count from the end.

**Safety:** nothing is renamed until you press *Rename N items*. Two items can't end up with
the same name, an existing file is never overwritten, and invalid names are refused (`/`,
plus `<>:"\|?*` and reserved names on Windows). Swaps and chains (a → b while b → c)
and case-only changes are done safely via temporary names. If one rename fails, the others
still happen and that file keeps its old name. **Undo last rename** puts everything back.

### Transfers (Ctrl+J)

Every paste, drag-and-drop and *copy/move to other panel* goes through PyExplorer's own
transfer engine. Its **transfer window** opens by itself when a copy or move takes more than a second, or
when a file fails (*Settings → Transfers → Opens by itself*: also for every one, or only for problems), and
it never takes the keyboard away from what you are doing. Ctrl+J or *Tools → Transfers…* opens it at any time.
When it is done, what arrived is **selected** in the folder it went to, under the names it got
("photo (2).jpg" after *Keep both*), unless you selected something else there meanwhile.
PyExplorer can't replace copies made by *other* programs.

- **Verified by default.** Each file is checksummed while it's copied, then the copy is read
  back and checked against it. On local drives the copy is flushed to disk first and read back past the
  system's memory, so the check reads the disk itself (on Windows: for files up to 64 MB; bigger ones are read
  back from memory there). A copy that came out different is removed and marked. The default checksum is
  BLAKE2b; xxHash3, MD5, SHA-1 and SHA-256 are in *Settings → Transfers*. Verification can be turned off there.
- **Many small files are quick.** See [Many small files](#many-small-files).
- **One bad file doesn't stop the rest.** It gets a red ✗ with the reason, and the next one starts.
  A folder with failures inside gets a ✗ too, saying how many failed. Only a **full drive**
  stops a transfer, and then the files not reached are marked *not copied*.
- **Space is checked first.** A transfer that would fill the destination drive doesn't start at
  all. You're told how much it needs and how much is free.
- **Moves are safe.** An original is deleted only after its copy is verified, and not if it changed in the
  meantime (a download that is still running): then both stay. A move within one drive is
  a rename, which is instant. Emptied source folders are removed. Half-written files are never left behind.
- **Replacing a file never risks the old one.** The new version is written beside it (as a hidden
  `.name.….part` file), verified, and then takes its place in one step. Cancel, a full drive or a lost
  connection: the old version is still there. This needs room for both for a moment, and a folder that
  allows new files.
- **Only a file you said may be replaced is replaced.** If a name is taken by the time a file arrives (another
  program was quicker, or you picked two files of one name from different folders), both are kept:
  "photo (2).jpg".
- **Folders of the same name are merged**, moved or copied: everything that was there stays, and files
  in both are asked about. A file never replaces a folder, nor a folder a file.
- **What you see:** a big progress bar, the current file, current and average speed, time left,
  ✓/✗ counts, a **speed plot**, Pause/Resume/Cancel, and the file list with a ✓ or ✗ per file.
  *Show: Problems* lists just what needs attention. The file list can be hidden with the *Files* checkbox.
  Double-click a file to open its folder.
- **A transfer log.** A new copy never wipes the earlier ones. Every transfer stays listed with its
  date and time, number of files, size, average speed and result, until you press *Clear finished*.
  The list is kept between sessions in `transfers.json`. Full file lists are saved for the newest
  transfers, up to 50,000 rows. Failed and not-copied files are always saved.
- **Window or tab.** The window is the default, and it **stays open when done** (both changeable
  under *Settings → Transfers*). *Open as tab* moves it into the main window as a
  Transfers tab, **shaded like a progress bar** while copying. *Open in a window* moves it back.
  A transfer that starts shows the window or tab without taking the keyboard focus.
- **Taskbar progress**, in window or tab mode: Windows (the taskbar button), KDE Plasma /
  GNOME docks / Plank through the Unity launcher API (needs PyExplorer installed with a
  `pyexplorer.desktop` file), and Cinnamon / MATE / Xfce through the XApp window hint.
- Quitting while something is copying asks first.
- *Settings → Transfers → Copy and move with: The simple copier* switches back to the older copier,
  which shows only status-bar progress and doesn't verify.

#### Many small files

Copying a small file is mostly waiting. Before it can be checked, the disk has to confirm that it has the
file, and that takes as long for 1 KB as for a few MB: a spinning disk turns several times. One by one, ten
thousand files are ten thousand waits. So small files (up to 64 MB) wait together, in groups:

1. Every file of a group is copied, under a temporary name (`.photo.jpg.….part`), and checksummed on the way.
2. The whole group is flushed to the disk.
3. Each copy is read back from the disk and compared with its checksum.
4. Only then does it get its name. In a move, the originals are deleted last of all.

Nothing is left out: every file is flushed, read back and checked as before. And a small file with its
real name is always a whole one. If the power goes, you find the files that were finished; the hidden
temporary ones are removed the next time PyExplorer starts, and copying again (*skip* what is there)
brings the rest.

On Linux the system is told which files come next, and reads them in the order that suits the disk. On
Windows several are read at once from an SSD, and one after the other from a spinning disk or a USB stick.
Network drives can't flush a group, so there four files go side by side, each flushed and checked by itself.
Servers (`sftp://`, `smb://`, `ftp://`) get one file at a time. On these, and for files over 64 MB, a new file
grows under its own name.

Measured on Linux with files of 1 to 64 KB, everything verified:

| | before | now |
|---|---|---|
| 10,000 files within one SATA SSD | 40 s | 6 s |
| 2,000 files from one hard disk to another (simulated, NTFS on Linux) | 165 s | 15 s |
| the same within one hard disk (simulated) | 167 s | 17 s |

`python tests/bench_transfers.py <folder to copy from> <folder to copy to>` measures it on your own disks.
*Settings → Transfers → Small files: One at a time* goes back to the old way.

### The History tab (Ctrl+H)

Ctrl+H (or *Tools → History…*) opens the History tab. If it's already open, Ctrl+H goes to it.
Each row is one action, with the newest at the top. Expand an action to see every file in it.
*Show* narrows the list to one kind of action, or to what can still be undone. *Find* matches any part of a path.

| Action | Undo does |
|---|---|
| **Renamed** (F2, or the Rename tab) | renames back. Swaps and chains are handled safely |
| **Moved** (cut/paste, drag, Shift+F6) | moves back to the original folder and name, across drives and servers too |
| **Copied** | removes the copies (to the trash where there is one). The originals are not touched |
| **Created** (new folder / new file) | removes it, but only while it is still empty |
| **Moved to trash / Deleted permanently** | can't be undone. These are listed only |

Select actions or single files and press **Undo** (or Ctrl+Z in the list, or right-click).
Several actions are undone newest first, because a later step may depend on an earlier one.
**Undo never overwrites anything.** If something is already back at the old name, or the item has moved
on since, that file is skipped with the reason in the status bar. You can retry once the
way is clear. Two cases can't be undone and say so in the *Status* column:

- a folder moved or copied **into an existing folder** of the same name. Taking it back would take the folder's old contents too.
- a **copy that replaced** an existing file, because the replaced file is gone.

Double-click a file (or right-click → *Open containing folder*) to go to where it is now.

**Kept between sessions** in `history.json` next to `settings.json`, for 30 days. To keep the file small,
it saves the newest actions up to a budget of 20,000 file paths, which is a few MB at most. A
single bigger action (say, a 50,000-file bulk rename) is kept for the current session only,
and is marked *this session only*. Untick **Keep after closing** to have the history forgotten
when PyExplorer closes. *Clear history* empties the list. It never touches your files.

### The Activity tab (Ctrl+Shift+J)

Everything PyExplorer is doing in the background, in one list: copies and moves, deletes
(on a server each file is a separate request, so a big folder shows *Counting… n items*, then
*1,234 of 5,000*), trashing, downloads for opening, undo. Open it with Ctrl+Shift+J,
*Tools → Activity…*, or a click on the job shown in the status bar ("Copying 3 items (+1 more)").

- **Running first**, newest at the top, each with a progress bar (a sliding one while the size
  isn't known yet), what it is working on now, when it started and how long it has run.
- **Then the last 50 that finished**: *Done* and how long it took, *Cancelled*, or *Failed* with the reason.
- Select some and press **Cancel** (or Delete). *Clear finished* empties the finished part.
- A copy or move opens its **transfer window** on double-click (right-click → *Show in the transfer window*).
- While something runs, the tab is **shaded with the overall progress**, like the Transfers tab.

The list is for this session only. Your file actions are recorded for good in the History tab.

## Themes

*View → Theme* (or *Settings → Appearance*) offers **System** (your desktop's own look)
plus 50 colour themes in *Dark* and *Light* groups. Most are modelled on popular VS Code
themes: Dark Modern, Dark+, One Dark Pro, Dracula, Monokai (+ Pro), GitHub (Dark, Dimmed,
Light), Tokyo Night (Night, Storm, Light), Catppuccin (Mocha, Macchiato, Frappé, Latte),
Night Owl (+ Light), Gruvbox, Ayu (Dark, Mirage, Light), Material (Ocean, Palenight),
Cobalt2, Shades of Purple, SynthWave '84, Rosé Pine (+ Moon, Dawn), Everforest, Kanagawa,
Horizon, Andromeda, Poimandres, Moonlight, Panda, Oceanic Next, Vitesse, Nord, Solarized,
Quiet Light, One Light, Light Modern…

**Fonts:** *Settings → Appearance* has an **Interface font** picker listing every font installed
on your computer, each shown in its own typeface. It changes the font of the whole
interface: menus, sidebar, tabs, file views, dialogs and status bar. The terminal has its
own font (*Settings → Terminal*), which lists only monospace fonts, since a terminal needs
equal-width letters. *Font size* applies to both. "System default" follows your desktop's
font settings.

Every theme is drawn the same way, VS Code style:
- the sidebar, toolbar and tab strip share one colour; the current tab, address bar and
  file list share another, so the open folder reads as one sheet;
- areas are separated by 1-pixel lines (splitters included), and the current tab of the
  active panel gets an accent line along its top;
- every text field, drop-down, number box and button in a row has the same height, worked
  out from the font, so rows line up at any font size; column titles line up with their
  column's text (sizes on the right);
- the title bar follows the theme's light or dark mode (Windows 11, macOS, GNOME/KDE);
- the terminal uses the theme's own 16 colours, background and text - each can be swapped for
  one of your own in *Settings → Terminal → Colours* (click a swatch; right-click it, or *Use
  the theme's colours*, to go back), and the rest keep following the theme;
- scroll bars are a quiet grey, or, with *Settings → Appearance → Theme-coloured scroll bars*,
  the soft accent of buttons that are on (like Show hidden files), made just as easy to spot.

**Icons:** toolbar, menu and button icons are PyExplorer's own **line icons**, drawn in the
theme's colours, so they look the same on Linux, Windows and macOS and stay readable even when
your desktop's icon set is meant for the opposite light/dark mode. They are drawn as vectors,
so they stay sharp at any size and screen scaling (125 %, 150 %, 200 %…). Checkable commands
show a check mark in menus, so you always see whether they are on. *Settings → Appearance →
Toolbar and menu icons* can switch to your desktop's icon theme instead.

Icons that come from your desktop (drives, the Computer view, file types, and the toolbar
with your desktop's icon theme) follow the desktop's light or dark mode, not PyExplorer's
theme. A one-colour ("symbolic") icon that would be hard to see, such as KDE's dark grey
icons or Windows 11's black glyphs on a dark theme, is drawn in the theme's text colour
instead. Colourful icons are left exactly as they are.

## The toolbar

    [+ New v] | cut copy paste rename trash | [Sort v] [icons|list|details|tree] hidden |
      sidebar split terminal | rename history transfers  .......  [Search Downloads] server settings

*New ▾* (folder, empty file, tab) · cut, copy, paste, rename, move to trash · *Sort ▾* and the
four view modes as one switch · hidden files · sidebar, split view, terminal · Bulk rename,
History, Transfers · a search box (type a name, press Enter: a Search tab for this folder) ·
Connect to server · Settings. Every button's tooltip says its shortcut. Buttons that toggle
something are tinted while it is on.

**Make it yours:** right-click the toolbar for *Labels* (icons only, icons and labels, labels
under icons, or icons with labels on the menu buttons), *Icon size*, and *Customize toolbar…*,
which opens *Settings → Toolbar*: add any command (there are about 70), remove, reorder (drag,
or *Move up/down*), add separators or a flexible space, or *Reset*. Changes show at once.

## Settings (Ctrl+,)

*Tools → Settings…* (Ctrl+,, or ⚙ on the toolbar) opens the **Settings tab**: every option
PyExplorer has, on fifteen pages: Appearance, Toolbar, Views, Behaviour, Archives, Gestures,
Sidebar, Terminal, Info panel, Network, Search, Transfers, History, Keyboard and Advanced.

- **Changes apply straight away.** There is no OK button: switch a theme, a font, the view
  mode, the date format… and you see it.
- **Find a setting:** type in the search box (e.g. `trash`, `font`, `date`, `ctrl+shift`)
  to see the matching settings from every page, and matching commands on the Keyboard page.
- **↺** appears next to a setting you changed: click it to put back the default.
- **Keyboard** (F1): every command, grouped like the menus. Double-click a shortcut and press
  the new keys; Backspace leaves it without one. Keys another command used are *moved* (two
  commands sharing keys would both stop working), and the page says so.
- **Advanced:** open the settings folder or `settings.json`, **export** your settings to a file
  (e.g. for another computer), **import** them, or **reset** everything (your sidebar,
  connections, history and tabs are kept).

Options added with the Settings tab: date format (relative, ISO, day-first, month-first,
or your own `strftime` pattern), file size units (1024 like Windows, 1000 like macOS/GNOME/KDE,
or KiB), striped rows on/off, where new tabs open (next to the current one or at the end) and
what they show (the current folder or home), reopening your tabs at start-up (off: start at
home, last time's tabs stay in Ctrl+Shift+T), the folder-watch interval, the maximum number
of search results, and the toolbar and icon styles.

Each theme is a dozen key colours in `ui/themes.py`. The rest (borders, hover, row striping,
inputs, scroll bars, terminal colours) is derived by the same rules for every theme. Those
rules also check WCAG contrast: text must be readable and lines and selections visible. A
colour that falls short is nudged just enough to pass, so every theme keeps its character.

## Columns view

*View → Columns* (or the last button of the view switch, Ctrl+5) shows the current folder
with the folders above it as columns on its left, the way here highlighted in each, and the
selected folder's contents in a column on its right, as in macOS Finder:

    / ──────────┬ home ────────┬ me (current) ─────────┬ Documents ──────
      bin       │▌ me        › │  Desktop            › │  letter.odt
    ▌ home    › │  other     › │▌ Documents          › │  taxes        ›

- The current folder is a normal file view: select, drag, rename, right-click as usual.
- Click anything in another column to go there (the item is selected). Double-click a
  folder to open it straight away. Middle-click opens it in a new tab.
- **Right** (or Enter) opens the selected folder, **Left** goes back up.
- As many columns as fit are shown on the left; the address bar always shows the whole way.
- Files can be dropped on folders in any column.

## Pinning items to the top and badges

Right-click files or folders → **Pin to top** (or *Edit → Pin to top / unpin*, which you can
give a shortcut in *Settings → Keyboard*). Pinned items come first in their folder whatever the
sort order, like a small group of their own:

- among themselves they follow the sorting (by name, size, type or date, ascending or
  descending, folders first or not), so they behave like the rest, just above it;
- a **pin** marks them (see Badges below); in Details, Tree and Columns a thin line
  separates them from the rest;
- it works in every view, inside folders opened in Tree view, in the Columns view's other
  columns, on network shares and inside archives;
- a pin belongs to its folder: the same name elsewhere isn't pinned. Renaming an item in
  PyExplorer keeps its pin. Right-click → **Unpin** puts it back in its place.

Pins are saved in `pins.json` (see [Where settings live](#where-settings-live)).

**Badges** are the small marks an item can carry: the pin, its cloud state (OneDrive, Dropbox…:
faded when it is only online, a dot when it is always kept on this device) and a link arrow
(links, like everything in a Pod). In Details and Tree they have a **Badges** column of their
own (after Name), so the icons stay clean; point at one to see what it means. Hide that column
(right-click the column header) - or use Icons, List or Columns - and the badges go back on the
icons, each in its own corner.

## Dragging files

Files can be dragged from and to every view, the address bar's folders, the sidebar, and other programs.
While you drag, the place they would go to is lit up and a line at the bottom of the view says what
letting go will do: *Move 3 items to “Photos” · Ctrl: copy*. The drop does exactly that.

| Where | What happens |
|---|---|
| Another folder on the same drive or share | moved |
| Another drive, share or server | copied |
| With **Ctrl** / **Shift** held | copied / moved, wherever it is. Ctrl in the same folder makes a second copy |
| Where they already are, or onto one of the dragged items | nothing |
| A whole drive | never moved, only copied |
| A Pod | links |

- In Details and Tree, a folder is aimed at by its **Name** column. Its other columns, files and empty space
  mean the folder on show, so a full list still has room for a drop. (If the files are in that folder
  already, the whole row is the folder.)
- A **selected** row can be dragged by any of its columns. Beside the name of a row that isn't selected, a drag
  draws a selection box.
- Only the **left** button drags. The right button always means the menu, for the item it went down on.
- What was dragged stays selected; what arrives is selected where it went, and the keyboard goes there.
- Hold the files near an edge to scroll, or over a tab for half a second to open it.

## Split view and panel layouts

F3 still does what it always did: one panel becomes two (the current tab moves to the
right), and F3 again puts every tab back into one panel. Beyond that, panels can be split
like terminals in Terminator:

| | |
|---|---|
| **Split right** (Ctrl+Shift+E) | Cuts the current panel in two, side by side. The new half opens the same folder. |
| **Split down** (Ctrl+Shift+O) | The same, one above the other. Split any panel again, in either direction. |
| **Close panel** (Ctrl+Shift+W) | Its tabs move to the panel you used before it, so nothing is lost. |
| **Layouts** | *One panel*, *Two side by side*, *Two, one above the other*, *Three side by side*, *Four (2 × 2)*, *One big, two on the right*. Panels and tabs are kept; panels that don't fit hand their tabs over. |

They are in *View → Panels* and in the menu of the **split button** at the right end of each
panel's tab bar, next to "+" (it acts on that panel; *Settings → Toolbar* can also put a
split button on the toolbar). With more than one panel, the active one has an **outline** in
the theme's accent colour. Drag the lines between panels to resize them. "The other panel"
(Shift+F5 / Shift+F6, *Move tab to other panel*) is the one you used last; F6 goes round them
all. When panels are put back together (F3, fewer panels, closing one), a folder that is
already open there isn't added twice, so splitting and joining never leaves copies of the
same tab. The layout, sizes and every panel's tabs come back next time.

**Moving tabs between panels.** Drag a tab out of its bar - down, up, or sideways past its
end towards the panel next door - and it leaves for another panel: drop it on that panel's tabs
(an accent mark shows where it will go) or anywhere on its folder (it goes at the end). The
panel it is over lights up. A panel left with no tabs closes. *Move to other panel* in a tab's
right-click menu does the same without the mouse.

**Vertical tabs.** *Settings → Behaviour → Tabs → Tab bar*:

- *Down the left side* / *Down the right side*: the same tabs as along the top, turned on
  their side (the names read upwards on the left, downwards on the right), with "+" and the
  split button above them;
- *A list on the left* / *A list on the right*: a row for each tab with its icon, its name and a
  close button (drag the list's edge to make it wider).

## Disk usage

Right-click a folder or a drive (also in the Computer view) → **Analyse disk usage**, or *Tools →
Disk usage…* for the current folder. It reads everything below - links not followed (nothing
counts twice), staying on that drive - and shows, in the spirit of WizTree:

- **the tree**, biggest first, folders and files together, each with a bar for its share of its
  folder, its size, the space it really takes on the disk, and how many files and folders it holds;
- **Types**: every extension with its total size, share and count. Choose one and its files light
  up in the treemap;
- **Largest files**: the thousand biggest, wherever they are;
- **the treemap**: every file a block as big as the space it takes, folders as frames around their
  files, coloured by kind of file. It shows the folder selected in the tree; click a block to select
  it, double-click a folder to go into it, ▲ to go back up.

Right-click anything to open it, show it in its folder, rescan a folder or delete it: the totals
follow straight away. *Change folder…* and *Rescan* are at the top. It opens in a window of its own
(or as a tab: its button).

**Shared with Search.** Disk usage reads through the [search index](#the-search-tab-ctrlf), so
nothing is read twice:

- a folder that Search has indexed opens at once, with "read 12 min ago, shared with Search"
  shown at the top, and so does a folder inside it;
- a folder Disk usage has read can then be searched without reading it again;
- an index older than *Settings → Search → Re-read the disk after* is shown at once and read
  again behind it, and the figures update when that is done;
- *Rescan* always reads the disk.

Folders the index leaves out (*Never index*) are still read, so the totals are always complete.
*Settings → Search → Share what is read with Disk usage* turns sharing off; Disk usage then
reads on its own every time.

## Duplicates

*Tools → Duplicates…*, or right-click one or more folders (or empty space) → **Find duplicates**. It
looks in any number of places (*Choose where to look…*), read like Disk usage reads them: through
the [search index](#the-search-tab-ctrlf) when there is one, so an indexed folder opens at once.

> **Test build.** Merging, moving to the trash, moving and hard links are worked out and shown,
> but not carried out: those buttons say what they would do and change nothing (`CHANGES_ENABLED`
> in `services/duplicates.py`). *Export list…* works.

### Folders: the largest matches

**Folders match when at least 80 % alike**, by size: the bytes in files both have, out of the bytes
in either. A 90 KB `Thumbs.db` next to 6 GB of photos can't spoil a match, and the files on the list
under *Leave out these files when comparing* (`Thumbs.db; desktop.ini; .DS_Store; ._*`…) and files
smaller than 4 KB don't count at all. A folder whose files are all in another folder (an old backup)
matches too. Files are compared by **name and size** - straight from the index, nothing is read - or
by **content** (checksums: slower, but renamed files still match).

**Match the parent folders instead when they are at least 90 % alike**: then the parents are the
match, and the smaller matches inside them are included in it. So each row is the largest matching
folder found, and a grey line under it says why it is where it is:

| Match | Means |
|---|---|
| = **Identical** | every file identical (×3, ×4… for more copies) |
| ≈ **Identical (ignored files differ)** | identical apart from files left out of the comparison |
| ⊂ **One contains the other** | everything in one copy is also in the other |
| ~ **Similar** | at least as alike as the 80 %, with differences |
| ◫ **Parent folders partly match** | the parents aren't alike enough, but several folders in them match: those are listed under them, and a click merges the parent folders |
| ↳ **Copy nested inside** | `Recipes\backup\Recipes`: nothing to merge; right-click → *Remove the nested copy* |

Three copies or more are one row (A, B, C under it). A match whose copies are all inside a larger
match is listed inside it; one with a copy outside it is listed separately, and says so.
*Verify with checksums* reads the files that name and size say are identical, and marks the row
*✓ Checksums* (or *Checksums differ*). *Files in every copy*: "1,840 of 1,902". *Merging frees*: what
merging would move to the trash, counted once.

### Merging copies

A click on a row opens it. First **choose the copy to merge into**: a card per copy shows what it
has, what only it has, and what happens to it; *Merge into this copy* picks it (the one with the
most data and the newest changes is suggested). The other copies are merged into it, then moved to
the trash. Then: **If a file is different in the copies, keep** the newest version, the largest
version, *C's version (the copy you merge into)*, every version (the extra ones renamed), or the
version you click in the table. **When more than one version is kept**, the extra ones get the
copy's letter (`report (B).pdf`), the date (`report (2025-06-02).pdf`) or go in `Other versions\B\`.

The **table** is the merged folder as a tree: a column per copy, the version kept **outlined**.
Click a version to keep it instead, Ctrl+click to keep it as well. The **treemap** below (*▾ Treemap* hides it) is
the merged folder itself: what the copy you merge into will hold after merging - only that (files
left out, renamed or moved files not copied again and ignored files it doesn't have aren't in it),
each file as big as the version kept, and a folder it doesn't have yet marked *(new, from B)*. Click
a name (or a block of the treemap) for a panel with a **tick box per version** (or *Keep this
file in the merged folder*), *Open*, *Show in folder* and *Use the rule again*. It opens in the
middle of the page; drag its title to move it (it stays there for the next file). *Show* (All, Changes, Copied in, Different, Renamed or
moved, Already in C, Ignored) filters both.

**Browse the result** (the tab beside *Changes, file by file*) shows the merged folder as it will be,
to browse like any folder - Icons, List, Details, Tree or Columns, the address bar, opening files -
before anything is merged. Names are coloured by what happens to them, in the theme's colours: copied
in or a new folder, a different version kept (or one still to choose), ignored, or already there.
Point at a name to see where it comes from; opening a file opens the version that would be kept.
It follows every change of the plan, and nothing in it can be changed (it is `merged://`, a
read-only place like an archive: `vfs/merged.py`).

At the bottom, what merging does in words, then **Cancel**, **Merge into a new folder…** (instead of
merging into C: the merged result goes to a new folder you choose, and all the copies go to the
trash) and **Merge B and C into A**. Merging copies in what the copy merged into lacks, checks each
copy, and only then moves the other copies to the trash - one failure and nothing is trashed.
Replaced versions go to the trash too.

**Comparing without reading everything.** Being sure two files are identical means reading every
byte of both, so the Merge page does it in two steps:

- **Quick comparison, at once:** files with the same size and the same modification time are
  assumed identical (what rsync and robocopy trust) - nothing is read. Where the dates differ, only
  the start and end of the files (64 KB each) are read: an edited file almost always differs there.
  The line above the table says how many files are assumed identical.
- **Verify with checksums** (the button beside it): checksums of every file in more than one copy -
  and of every file that has a twin of its size anywhere in the copies, which finds files that were
  **renamed or moved** ("Already in A as report-final.pdf (renamed): not copied again"; tick one to
  copy it in anyway). A file whose size no other file has is never read; hard links to one file
  are read once; checksums already worked out this session (by Verify, Files or an earlier merge)
  aren't read again; four files are read at a time, with *Pause* and *Stop*. The checksum is
  xxHash3 when the optional `xxhash` package is installed (several times less work for the
  processor), otherwise BLAKE2b. Merging always verifies first.
- **What it found** is said in a line of its own: how many files are identical, how many are
  different, and which **results changed** from the quick comparison ("1 assumed identical is
  different after all (app.js)", "3 are renamed or moved copies") - with *Show them* to list just
  those, marked ⚑.
- The **Compared** column says for every file how its copies were compared, and whether that is
  sure: *identical (checksum)*, *different (size)*, *different (start or end)*, or - not verified yet -
  *probably identical (same size and date)*. A folder row counts what isn't verified yet. Sizes are
  shown to the byte wherever rounding would make two different sizes look the same (2,730,000 B
  and 2,730,017 B, not 2.6 MB twice); the panel for one file always gives the exact bytes, which
  versions are identical ("identical to A"), and *newest* / *largest* only when one really is.

### Files

Duplicate files in **three steps, cheapest first**: the same size (from the index, free), the same
start and end (64 KB each), the same checksum (xxHash3 if installed, else BLAKE2b). Only files still
alike after a step are read further, with progress, *Pause* and *Stop*. Files in the matching
folders are skipped (merging those deals with them, so nothing counts twice), cloud-only files are
never read (it would download them), and hard links aren't counted as duplicates (they are one file).
**In each group, keep the** oldest copy, newest copy, copy with the shortest path or first copy
found **and tick the rest** - always keeping a copy in the folders you list - and every group keeps
at least one copy unticked whatever you tick.

## Pods

A **Pod** is a folder of links. *Right-click empty space → Create new → Pod…* (or *File → New Pod…*)
makes one. Copy, paste or drop files and folders **into** it and PyExplorer puts a **link** there
to each instead of a copy: every program sees them in the Pod, but they stay where they are, and
changing one changes the original. Deleting the Pod removes **only the links** - the files and
folders they lead to are never touched (anything saved straight into the Pod, not a link, is kept).
Deleting an item inside a Pod removes that link only.

A Pod is a normal folder otherwise: colour it, pin it, add it to the sidebar, rename or move it.
Its icon has a small green pod in the corner, the Type column says *Pod*, and its items carry the
link arrow; right-click one → *Show the original*. A hidden `.pyexplorer-pod` file inside marks it,
so it stays a Pod when moved or renamed, even by other programs.

Links are symbolic links on Linux and macOS. On Windows, folders become directory junctions (no
special rights needed) and files symbolic links when Windows allows them (Developer Mode),
otherwise hard links (which only work on the same drive).

## Archives (zip, 7z, tar…)

**Open them like folders.** Double-click a zip, 7z, RAR or tar archive and you are inside
it: the address bar shows it as a step (`Downloads › photos.zip › 2024`), and Up leads back
out. Typing `/home/me/photos.zip/2024` in the address bar works too. Inside you can open
files (an app gets a temporary copy), copy or drag things out (to another folder, the
desktop, an email…) and search. Archives are read-only here: to change one, extract it.
Other formats 7-Zip reads (ISO, CAB, DMG, WIM, DEB…) and zip-based files (APK, EPUB, DOCX…)
open with *Open as folder* in the right-click menu. *Settings → Archives* can make a
double-click open archives in their app instead.

**Extract.** Right-click an archive:
- *Extract here*: an archive with one folder at its top goes right next to it; one with
  several items goes into a new folder named after it, so nothing spills out.
- *Extract to “name/”*: always into its own folder.
- *Extract…*: choose where, whether to make a new folder, what to do with **files that
  already exist** (ask, replace, skip, keep both), and a password if needed. The dialog
  **previews the destination folder as it will look afterwards**: new folders and files in
  green, folders that already exist in blue, files that will be replaced or asked about in
  yellow, renamed ones (and their new name) in purple, skipped ones struck through.
  Long lists are shortened ("… 120 more"); folders with conflicts are always opened, so
  no conflict is hidden. It also says how much space is needed and how much is free.
  What it shows is exactly what happens.

Inside an archive, right-click selected items for *Extract…*. Extracting runs in the
background (status bar and Activity tab, with Cancel), never writes outside the
destination (names like `../x` are refused), and goes into the History tab: Undo removes
what was new, never anything that was already there.

**Compress.** Right-click files or folders:
- *Compress to “name.zip”*: in one go, next to them, in the format from *Settings → Archives*.
- *Compress…* (also *File → Compress…*): the **Compress** panel, in its own window or, with its
  *Open as tab* button, as a tab (like Transfers). Choose the items (drop more on it), where
  and under which name, the **format** (ZIP, 7z, TAR + gzip / XZ / bzip2, plain TAR), the
  **level** (store … ultra), a **password** (with 7z, the file names can be hidden too),
  **split** into parts of so many MB, what to **leave out** (`*.tmp; .git; node_modules`) and
  whether to include hidden files. It counts what will go in before you start, lists the
  archives made with their progress, size before → after and result, and can cancel or
  show them. A half-made archive never stays behind.

ZIP and TAR need nothing extra. 7z, RAR, ISO and the other formats, passwords and split
archives use **7-Zip** when it is installed (free: 7-zip.org on Windows, the `7zip` or
`p7zip` package on Linux, `brew install sevenzip` on macOS).

## Gestures

*Settings → Gestures* has optional mouse and typing shortcuts, as found in other file managers.
**Each one is off** until you switch it on:

| Gesture | What it does |
|---|---|
| Double-click empty space | Goes up to the folder above, as in Directory Opus and XYplorer. Double-clicking a file or folder still opens it. |
| Type `cmd` in the address bar | Click the address bar (or Ctrl+L), type `cmd` or `terminal`, press Enter: a terminal window opens in the current folder, as in Windows Explorer. On Windows, `cmd` opens the Command Prompt, and `powershell`, `pwsh` or `wt` open those. Other terminals come from *Settings → Terminal → External terminal command*. |
| Double-click a tab | Closes it, as in Total Commander. Middle-click closes a tab whether this is on or not. |

Each gesture is one small function in `core/gestures.py`. See
[Extending it](#extending-it-recipes).

## The Info panel (Alt+P)

A panel on the right with everything PyExplorer can find out about the selected item.
Alt+P, the toolbar's ⓘ button or *View → Info panel* opens and closes it. Like the
sidebar and terminal, you can drag it to another edge or float it.

| Selected | Shown |
|---|---|
| **Video** | container, duration, bit rate; for every video stream the codec and profile, resolution (720p / 1080p / 4K), aspect ratio, frame rate, bit depth, **HDR10 / HDR10+ / HLG / Dolby Vision**, colour space, scan type; every audio track (codec, channels, sample rate, language, title, default/forced); subtitles; chapters. Picture: a frame from 10% in. |
| **Audio** | tags (artist, album, track, year, genre…), then the same stream details. Picture: the embedded cover. |
| **E-book** (EPUB, MOBI/AZW3) | title, authors, **series and number**, publisher, date, language, ISBN, subjects, DRM, description; **pages** (the print edition's page list when the book has one, otherwise an estimate from the word count), words and reading time. Picture: the cover. |
| **Comic** (CBZ/CBR/CB7) | page count and ComicInfo.xml (series, issue, writer, artist…). Picture: the first page. |
| **PDF** | title, author, dates, producer, PDF version, encryption, forms, page count and **paper size** (A4, Letter…). Picture: the first page. |
| **Image** | size in pixels and megapixels, format, frames of animations, colour mode, DPI, colour profile; with Pillow, the **camera, lens, exposure, aperture, ISO, focal length, date taken and GPS position**; text embedded in PNGs. Picture: the image. |
| **Office** (Word, Excel, PowerPoint, OpenDocument) | title, author, last edited by, dates, revision, application, macros warning; pages / words / slides / **sheet names**. Picture: the thumbnail the office app saved. |
| **Archive** (ZIP, TAR, 7z, RAR, ISO…) | files and folders inside, unpacked size, how much it saves, method, solid, encryption, the top-level items. Wheels, JARs, `.deb` and `.rpm` packages also show their name, version and description. |
| **Font** | family, style, version, glyph count, weight, variable-font axes, colour glyphs, embedding rights, designer and licence, and a sample drawn in the font. |
| **Torrent** | name, size, files, pieces, trackers, private flag, info hash and a **magnet link**. |
| **Program** (ELF, .exe/.dll, Mach-O, AppImage, Java class) | CPU, 32/64-bit, program or library, console or windowed, .NET or native, how it is linked. |
| **Text and code** | language, encoding, line endings, lines, words, the first lines in a fixed-width font. CSV: columns, rows and header. JSON: valid or not (and where it breaks). Subtitles: number of cues and length. Files without an extension are checked to see if they are text. |
| **Folder** | what is directly inside (folders, files, hidden), and a *Calculate size* button for the whole tree. |
| **Several items** | how many files and folders, their size, the oldest and newest, a count per type and per extension. |

Every item also gets its full dates, permissions, owner and MIME type. *SHA-256* calculates
a checksum, the copy button puts all the details on the clipboard as text, and clicking a
section's title folds it (remembered, so you can hide e.g. *Chapters* for good).

**It is built to stay out of the way.** While the panel is closed it does nothing at all:
no file is read and none of its code is even loaded. While it is open, the name, size and
date appear at once; the details are read in the background after a short pause, so
holding an arrow key through a folder of videos starts no programs, and moving on cancels
the work for the previous file (external programs are stopped). Results are cached, so
going back to a file is instant. Files that are only in the cloud are not read, so nothing
is downloaded by accident, and network files show the details that can be read cheaply.

Options are in *Settings → Info panel*: pictures, video frames, and how many lines of text
to preview. To add a new kind of file, see the recipe in [Extending it](#extending-it-recipes).

## Drives, mounts and cloud storage

Plug in a USB stick, run `rclone mount`, open a share in Nemo or start a sync app, and it
appears in the sidebar and the Computer view straight away. It disappears again when
it's removed. The status bar says what was connected or removed.

| Sidebar section | What appears there |
|---|---|
| **Cloud** | rclone mounts of cloud remotes (OneDrive, Google Drive, Dropbox, pCloud, MEGA, Proton Drive, S3…), onedriver, pCloud Drive, Google Drive from GNOME Online Accounts, and the folders of sync apps: the `onedrive` client, Dropbox, Nextcloud/ownCloud, Insync, MEGA. On Windows/macOS: every registered sync app. Hidden when there is none. |
| **Drives** | Disks and partitions, USB sticks and SD cards, DVDs, phones and cameras (MTP), and other mounts in `/mnt` or your home folder (mergerfs, gocryptfs…). On Linux, disks that are plugged in but **not mounted** are listed too, with a dimmed name. Click one to mount it, as in Nemo. |
| **Network** | Your saved connections, plus SMB/NFS/SSHFS mounts, rclone mounts of SFTP/SMB/FTP/WebDAV remotes, shares opened in Nemo, and `/etc/fstab` shares (greyed "not mounted" until opened). |

**Network drives (Windows).** *File → Map network drive…* (also in the right-click menus of the
sidebar's Network section and the Computer view) gives a shared folder a drive letter, with another login if
the server needs one. Right-click a network drive → **Edit network drive…** (letter, folder, login;
if the new settings don't work, the old drive is put back) or **Remove network drive…** (only
disconnects it: the files stay on the server). They are Windows' own drives, so every program sees
them. A drive Windows remembers but isn't connected to is listed dimmed; opening it connects it.

**Mounting (Linux).** Drives that are there but not mounted (a second internal disk, the Windows
partition, a USB stick that wasn't auto-mounted) show a dimmed name in the sidebar and as *Drive (not
mounted)* in the Computer view. Mounted drives that can be unmounted have a small **eject button (⏏)**
at the end of their row (sidebar and Computer view), as in Nemo and Nautilus: click it to unmount
(USB drives and discs are also powered off, so they are safe to remove). Opening one mounts it through UDisks2 (`udisksctl`), the same
service Nemo uses. It goes under `/media/<you>/`, and the desktop asks for your password if the
system requires it. Right-click a mounted drive (in the sidebar, a sidebar shortcut to it, or the Computer view) for
**Unmount**, or **Eject (safe to remove)** for USB drives.
System partitions (EFI, Microsoft reserved, Windows recovery, swap, RAID/LVM members, locked
encrypted volumes, snap images) are never listed. The status bar says *Mounted*, *Unmounted* or
*Plugged in (not mounted)*. Windows only shows volumes that have a drive letter, like Explorer.
macOS isn't covered yet.

**How full is it?** Every drive in the sidebar and in the Computer view has a thin bar under
its name, filled in the theme's accent colour, or its error colour (usually red) above 90 % full.
Point at the drive to see "X free of Y". The Computer view's Size column shows the free space.
Turn the bars off under *View → Drive usage bars* (or *Settings → Sidebar*). The numbers are
measured in the background, so a slow or stuck network share never holds up the window.

| Kind of drive | Where the numbers come from |
|---|---|
| Disks, USB sticks, SMB/NFS/SSHFS mounts, shares opened in Nemo (GVFS) | the drive or share itself, refreshed every 20 s while shown and after file operations |
| rclone mounts (OneDrive, Google Drive, Dropbox…) | the cloud account's quota, which rclone reports for the mount. If a backend has no quota, `rclone about` is asked instead |
| Sync app folders (OneDrive, Dropbox, Google Drive, MEGA apps, on any OS) | `rclone about <remote>:` when `rclone.conf` has a remote for the same service, refreshed every 10 min. With two accounts of one service, the remote's name must appear in the folder's label. **No matching remote = no bar.** The local disk's numbers would be wrong for a cloud folder |
| `/etc/fstab` shares that aren't mounted, SFTP/FTP connections | not measured. Nothing is mounted or connected just for a bar |

- **rclone:** PyExplorer reads your `rclone.conf` to see what each remote really is, so
  `rclone mount onedrive: ~/OneDrive` shows under Cloud with OneDrive's name. It also
  looks through `crypt`, `alias` and `union` remotes. If your rclone config is
  encrypted, it guesses from the remote's name ("gdrive", "onedrive"…).
- **Sync apps** that aren't running are shown greyed out. The tooltip says so.
- **Right-click** a live entry → *Hide from sidebar*, or *Keep a shortcut in* another
  category (so it stays when unplugged). Dragging it into a category does the same.
  Right-click the section → *Show hidden entries again*. A deleted live section can be
  brought back with right-click → *Add live section*.
- **How it notices:** on Linux, the kernel announces every mount and unmount, so mounts show
  up instantly and an idle PyExplorer does no work. GVFS shares and sync apps are checked
  every 2 seconds (each check takes under a millisecond). The checks never touch
  the mounted folders themselves, so a NAS that has gone offline can't freeze anything.

Your existing sidebar is upgraded once: the copy of your drives made on first run is
replaced by the live list. Your own shortcuts stay where they were.

## Network shares (SMB / TrueNAS)

PyExplorer talks SMB 2/3 itself, so nothing has to be mounted first and it works the
same on Linux, Windows and macOS.

- **Quick:** type `smb://truenas.local/` (or the NAS's IP address) in the address bar.
  You are asked for your NAS username and password, and its shares appear as folders.
  `\\truenas\media` typed Windows-style also works, even on Linux.
- **Saved:** click **Connect…**, choose `smb`, enter the host, user and (optionally) a
  share as the start folder, e.g. `/media`. It's added to the sidebar's Network category.
- **Already mounted shares:** shares you opened in Nemo/Nautilus (GVFS), mounted SMB/NFS
  shares and those in `/etc/fstab` appear by themselves in the sidebar's **Network**
  section and under **Computer**. Opening an `/etc/fstab` share that isn't mounted mounts it automatically, if its
  fstab line has the `user` option. Otherwise PyExplorer tells you how to allow that.

### Remembered logins

Tick **Remember this login** in the password box (it's ticked by default) and you
won't be asked again: next time PyExplorer logs in by itself. This works for SMB,
SFTP and FTP.

- Passwords go into your **system keyring**: GNOME Keyring on Linux Mint (the same
  place Nemo and Firefox keep theirs), Credential Manager on Windows, Keychain on macOS.
  This needs the `keyring` package (`pip install -r requirements.txt`). Without it,
  they go into `credentials.json`, a file only your user account can read. The password
  box says which one is in use.
- A login is saved only once the server has **accepted** it, so a typo is never remembered.
- If the password changes on the NAS, you are simply asked again, and the new one is saved.
- **Forget** a login on *Settings → Network* (also *Tools → Saved network logins…*), or
  right-click the server in the sidebar → *Forget saved login*.
- Older versions kept "remembered" passwords as plain text in `connections.json`.
  They are moved into the keyring automatically the first time this version starts.

### Opening files on a share (no downloading first)

Double-clicking a video on your NAS starts mpv (or whatever your default app is)
straight away. The app streams the file and can seek, just like from Nemo. PyExplorer
picks the best way to hand it over:

1. **A real path**, if the share is mounted: by Nemo (GVFS), by `/etc/fstab`, or by
   PyExplorer itself, which mounts it the same way Nemo does (`gio mount`). Works with
   every app, and keeps working after PyExplorer closes. On Windows: `\\server\share\…`.
2. **A private stream address** (`http://127.0.0.1:…/<random>/file.mkv`) for apps that
   accept web addresses (mpv, VLC, Celluloid, browsers…). Also used for SFTP/FTP files.
   Only your own computer can reach it, and it stops when PyExplorer closes.
3. **Download a copy first**, only if neither is possible (or if you choose it in
   *Settings → Network*).

On Linux, right-click a file → **Open With ▸** lists every installed app for that file
type (your default first), like Nemo.

TrueNAS tips:
- Log in with a TrueNAS user that has **SMB access** enabled (not `root`).
- "Access denied" inside a share comes from the **dataset's ACL** in the TrueNAS web
  UI (Datasets → your dataset → Permissions). The file manager can't override it.
- `truenas.local` names need mDNS (on by default in Linux Mint). Otherwise use the IP address.

## Cloud files

| | Windows 10/11 | macOS | Linux |
|---|---|---|---|
| Detect cloud folders | ✓ every registered sync app (OneDrive personal + work, Dropbox, Google Drive, iCloud…) | ✓ `~/Library/CloudStorage` + iCloud Drive | ✓ rclone, onedriver, `onedrive` client, Dropbox, Nextcloud… (no per-file states) |
| Cloud only / on this device | ✓ | ✓ | — |
| Always kept on this device | ✓ | — (macOS doesn't report it) | — |
| Keep on device / Free up space | ✓ (same as `attrib +P` / `attrib +U`) | — | — |
| App icon in the badge | ✓ read from the installed app | ✓ | plain cloud badge |

The states come free with each folder listing, so this costs no speed. After *Keep* /
*Free up space*, the sync app does the work in the background, and PyExplorer re-checks the
states a few times over the next 30 seconds.

## Security

A file manager opens whatever arrives: downloads, archives, USB sticks, servers. PyExplorer
assumes any of them may have been made to cause trouble.

- **Names are only names.** A file name, a name inside an archive or one sent by a server
  can never lead a copy, an extraction or a download outside its folder (`../../.bashrc`,
  `/etc/x`, on Windows `a\..\b` or `name:stream`). It is never shown as HTML either: a
  file called `<img src=…>` is shown as those characters.
- **Archives:** links inside archives are not extracted, and absurd headers (a "file name"
  of gigabytes) are refused. Archive passwords reach 7-Zip through its input, not its
  command line, where other users of the computer could read them.
- **The terminal** follows your folder by typing `cd` into the shell. It doesn't follow a
  folder whose name holds control characters (the shell would read them as keys: Ctrl+U,
  Enter), and it quotes the way your shell reads quotes (bash/zsh, fish, PowerShell,
  cmd). Nothing is typed while a program runs in it. Pastes are marked as pastes when the
  shell asks for that, so a line break in copied text doesn't run anything.
- **The Info panel** reads every file you select, so its readers stop at sensible limits:
  a small ZIP that unpacks to gigabytes, an endless record in an e-book, a font that
  decompresses forever. FFmpeg may read only local files, so a media file can't make it
  contact the internet.
- **Servers:** SFTP server keys and FTPS certificates that no authority vouches for are
  shown to you once, then remembered. If one changes later, PyExplorer refuses to connect.
  Names that would leave their folder are left out of listings. Deleting a link on an SFTP
  server removes the link, never what is in the folder it leads to.
- **Imported settings:** if a settings file would change a program PyExplorer runs (the
  terminal's shell, the external terminal), you're asked first. Say no and everything
  else is imported.
- **Your files:** temporary copies (files opened from a server or an archive) go in a
  private folder in your own cache, never the shared `/tmp`. The settings folder is
  readable by you only, and the saved search indexes can't run code. A failed delete never
  changes permissions on anything outside the folder being deleted. A move never deletes
  an original that wasn't copied.

## Where settings live

`%APPDATA%\PyExplorer` (Windows) · `~/Library/Application Support/PyExplorer` (macOS) · `~/.config/pyexplorer` (Linux).
They are all plain JSON: `settings.json`, `categories.json`, `folder_colors.json`, `pins.json`, `pods.json`, `connections.json`, `session.json`.
`saved_logins.json` lists which servers have a remembered login (no passwords; those are in
the system keyring, or in `credentials.json` if there is no keyring).
`known_hosts` and `ftps_certificates.json` hold the SFTP servers and FTPS certificates you
chose to trust (delete a line to be asked again).
Search indexes and temporary copies are in your cache folder: `%LOCALAPPDATA%\PyExplorer`,
`~/Library/Caches/PyExplorer` or `~/.cache/pyexplorer`. Copies of opened files are kept for
two days, because some apps read them later.
Set `PYEXPLORER_CONFIG_DIR` to use another folder (e.g. a portable install).
*Settings → Advanced* opens the folder or `settings.json`, and exports / imports your settings.

## How the code is organised

```
main.py                    start here
explorer/
  app.py                   composition root: creates & wires everything (read this second)
  context.py               AppContext: the bag of shared services handed to every widget
  commands.py              every user operation (open, copy, split, zoom...)
  actions.py               action table: id -> label, shortcut, icon, command (become QActions)
  core/                    plain Python, no Qt, unit-testable
    events.py              EventBus (publish/subscribe) + list of event topics
    tasks.py               thread/process pools, cancel tokens, UI-thread dispatcher, jobs
    settings.py            all settings + defaults          storage.py   atomic JSON files
    settings_schema.py     the Settings tab as data: pages -> groups -> settings (kind, help, apply)
    gestures.py            optional gestures (Settings -> Gestures): one decorated function each
    fileinfo.py            FileEntry (one file/folder)      query.py     search/filter language
    search_spec.py         what a search asks for (locations, name, contents, filters)
    rename_rules.py        the Rename tab's rules + conflict checks (pure functions)
    folder_model.py        sorted + filtered list for a tab sorting.py   natural sort keys
    transfer_model.py      transfers + per-file states + the saved transfer log (no I/O)
    file_history.py        the History tab's record of renames/moves/copies/deletes, saved within a budget
    history.py  categories.py  folder_colors.py  connections.py  session.py  clipboard.py
    pins.py                items pinned to the top of their folder (by folder; follows renames)
    pods.py                Pods: folders of links (the list of Pods + the marker file)
    terminal_colors.py     the terminal's colours: the theme's, with yours on top
    cloud.py               cloud file states (cloud only / on device / pinned) from OS attributes
  vfs/                     "virtual file systems"
    base.py                the FileSystem interface every location implements
    archive.py             archive:///path/x.zip!/inside - a zip, 7z, tar... as a read-only folder
    merged.py              merged://… - a merge of folder copies (Duplicates), browsable before it is done
    local.py  computer.py  sftp.py  ftp.py   registry.py (path -> FileSystem)
    smb.py                 SMB/Samba shares (smb://)     smb_shares.py  lists a server's shares
    automount.py           mounts /etc/fstab network shares when you open them (Linux)
  services/                background work (no Qt)
    metadata/              the Info panel's details: one provider per kind of file (registry.py, base.py,
                           media.py, books.py, documents.py, archives.py, fonts.py, torrent.py, binary.py, text.py)
    scanner.py             streaming folder listing     walker.py   parallel tree walker
    search.py              runs searches: index -> fast name scan -> filters -> contents
    file_index.py          the compact "Everything-style" index (one big name string + arrays)
    index_manager.py       which indexes exist, building, saving, background refresh, patching
    content_search.py      text inside files (memory-mapped regex; chunked for network files)
    bulk_rename.py         safe batch renaming (swaps, chains, case-only) + undo
    archives.py            zip / tar / 7-Zip: list, read, plan + extract (safely), create
    disk_usage.py          Disk usage: totals per folder, types, largest files - from a search index
                           (from_index, shared with Search) or its own parallel scan
    duplicates.py          Duplicates: matching folders (votes that climb to parents), duplicate files in
                           three passes, merge plans and carrying them out (switched off: CHANGES_ENABLED)
    pod_links.py           the links in a Pod (symlinks; junctions / hard links on Windows)
    transfer_engine.py     PyExplorer's copy/move: plan, space check, copy+checksum, verify, continue on errors
    group_copy.py          ...many small files: copied, flushed, checked and named in groups
    disk_kind.py           SSD, spinning disk, stick or network? how many files at once each of them likes
    disk_io.py             flushing files together, reading past the system's memory, renaming without replacing
    unfinished.py          notes where temporary files are, and removes them after a crash or power cut
    block_devices.py       disks plugged in but not mounted (lsblk); mount / unmount / eject (udisksctl)
    drive_usage.py         how full each drive is: statvfs, rclone mounts, `rclone about` for cloud folders
    safe_replace.py        a new version takes an old file's place: beside it first, then in one step
    fileops.py             copy/move/delete jobs; records them for the History tab, and undoes them
    watcher.py             auto-refresh                   terminal.py (shell back-ends), platform_ops.py
    cloud_providers.py     finds OneDrive/Dropbox/... folders; keep-on-device / free-up-space
    devices.py             drives, mounts, phones, cloud storage -> Drives / Network / Cloud
    device_monitor.py      notices them coming and going (kernel mount events + light polling)
    rclone_config.py       what kind of storage an rclone remote is (from rclone.conf)
    remote_open.py         how to hand a network file to an app: path, stream or download
    network_paths.py       real paths for network files (GVFS, fstab, UNC); mounting like Nemo
    stream_server.py       private local streaming address with seeking, for media players
    desktop_apps.py        installed Linux apps (.desktop files), defaults, "Open With"
    credential_store.py    remembered logins: system keyring, or a private file as fallback
  ui/                      Qt
    qt_bridge.py           hands background results to the UI thread
    models/file_model.py   ONE Qt model used by all four views
    views/                 base.py (shared behaviour) + details.py, grids.py, columns.py (Finder-style); registry.py;
                           host.py (what the folder tab and the Search tab answer the views alike);
                           header.py (bold column titles + scroll bar below them, for every list with columns)
    tab.py                 one tab (controller)          panel.py  a tab bar and its tabs
    panel_area.py          the panels: any mix of splits (a tree of splitters), ready-made layouts
    tab_container.py       tab bar (top; down a side, turned or as a list) + "+" and split buttons + pages
    columns.py             every list's columns: drag a header to move, right-click to tick and drag into order,
                           remembered per list (manage_columns); the file views' through views/details.py
    badges.py              pin / cloud / link marks: on the icons, or in the Badges column
    elided_label.py        labels that shorten their text instead of widening their bar
    archive_ops.py         what menus do with archives: browse, extract (here / to / dialog), compress
    extract_dialog.py      the Extract dialog and its preview     archive_mime.py  files from archives for other apps
    compress/              the Compress panel: panel.py, controller.py (window / tab, the archives made), tab.py
    breadcrumb.py  sidebar.py  terminal_widget.py  terminal_pane.py  statusbar.py
    main_window.py  menubar.py  context_menu.py  dialogs.py  icons.py
    safe_text.py           file names and tags shown as text, never HTML (labels, tooltips, dialogs)
    icon_cache.py          thumbnails and badged icons kept in memory up to a size in bytes
    toolbar.py             the main toolbar: its layout as data, New/Sort/view-switch/search widgets
    symbols.py             PyExplorer's line icons: one small drawing function per icon
    eject_button.py        the ⏏ button on mounted drives' rows (sidebar, Computer view)
    settings/              the Settings tab: tab.py (pages + search), editors.py (one per kind),
                           keyboard.py, toolbar_page.py, logins.py, terminal_colours.py (the parts that
                           are more than rows)
    qt_messages.py         Qt's own warnings -> our log; known-harmless ones (desktop portal) hushed
    utility/               utility tabs: base.py (UtilityTab + header), search_tab.py, rename_tab.py, history_tab.py,
                           activity_tab.py, usage_tab.py (Disk usage + its treemap; load_tree), window.py (any of
                           them in a window of its own) (+ the registry that also lists the Transfers and Settings tabs)
    duplicates/            the Duplicates utility: tab.py, folders_page.py, files_page.py, merge_page.py (cards,
                           table, treemap, the panel for one file), common.py (the theme's colours for it)
    treemap_layout.py      squarified treemap layout, shared by Disk usage and Duplicates
    transfers/             the transfer window: panel.py, files_model.py, speed_plot.py, window.py, tab.py, controller.py
    taskbar.py             taskbar / dock progress (Windows, Unity launcher API, XApp)
    theme.py               applies a theme + the chosen fonts: Qt palette + style sheet for the window chrome
    font_picker.py         drop-down of installed fonts (all, or monospace only), each shown in its own face
    themes.py              the 50 colour themes as data, + contrast rules (no Qt)
    thumbnails.py  system_clipboard.py
    info_panel.py          the Info panel (Alt+P): draws what services/metadata finds; info_providers.py adds images + PDF
tests/                     python tests/test_core.py · python tests/test_gui.py
```

**The rules that keep it modular**
1. `core/`, `vfs/` and `services/` never import Qt. They could drive a different UI.
2. Widgets don't call each other. They get an `AppContext` and either call
   `ctx.commands.something()` or react to events on `ctx.bus`.
3. Only the UI thread touches widgets. Background code hands results back
   through `ctx.dispatcher.post(...)` (see `ui/qt_bridge.py`).
4. Every file access goes through `ctx.vfs.resolve(path)`, so local
   disks and servers are interchangeable.
5. Views never load files. The tab gives them a finished list through the shared
   `FileModel`, which is why view modes can be swapped instantly.

**How a double-click becomes a folder listing:** view → `tab.on_view_activate`
→ `tab.navigate` → `ctx.scanner.scan` (a worker thread streams batches) →
`tab._on_batch` → `FolderModel.add` (sort + filter) → `FileModel.set_entries` → the
Qt view draws only the visible rows.

**How drawing stays fast:** the file views paint all their visible items in one pass
(`ViewBehaviour.paint_items`, `DetailsView._paint_rows`) with `FileDelegate.draw_cell`,
instead of Qt calling the delegate once per cell: icons are kept as pixmaps, shortened and
wrapped names as `QStaticText`, and the cell layout is asked of Qt's style once per cell size.
The picture is pixel-for-pixel what Qt's own drawing gives (`tests/test_gui.py` compares the
two in every view mode). Qt draws instead for the "system" theme, the drives view and during a
drag. No style-sheet background, border or margin may go on the item views themselves: that
stops Qt from scrolling by moving pixels (`tests/test_themes.py` checks). The drag box and
the terminal repaint only what changed.

### Extending it: recipes

| You want… | Do this |
|---|---|
| A new view mode | Subclass one in `ui/views/` (or combine `ViewBehaviour` with any Qt item view) and add it to `VIEW_TYPES` in `ui/views/registry.py`. It appears in the toolbar's view switch, the menus and Settings, and gets a Ctrl+<number> shortcut automatically. |
| A new location type (WebDAV, S3, zip…) | Implement `vfs/base.FileSystem` and call `ctx.vfs.register_scheme("webdav", YourClass)`. Copy/paste, search and the views work with it automatically. |
| A new command + shortcut | Add a method to `commands.py`, then one `reg.add(...)` line in `actions.register_all` (with a line icon). Add the id to `ui/menubar.py` to show it in a menu. It can be put on the toolbar and given other keys in Settings automatically. |
| A new setting | Add it to `DEFAULTS` in `core/settings.py`, plus one `Setting(...)` line in `core/settings_schema.py` to show it in the Settings tab (pick its `kind`; name an `apply` command if it must take effect at once). `tests/test_settings.py` checks that every setting is listed. |
| A new gesture | One function decorated with `@gesture(id, trigger, group, label, help)` in `core/gestures.py`. It gets the trigger's details and returns True when it handled the event. Its switch on the Settings page and its default (off) come from that list. The triggers are a double-click on empty space in a view, Enter in the address bar, and a double-click on a tab. A new trigger is one `gestures.run(ctx, TRIGGER, ...)` call where the interface sees the event. `tests/test_gestures.py` tests each gesture switched off and on. |
| A new archive format | Add a reader to `services/archives.py` (`_index_*` and a branch in `open_member` / extraction) and its extensions to `kind_of`. Browsing, copying out, Extract and the preview work from that. `tests/test_archives.py` round-trips every format. |
| A new panel layout | One line in `LAYOUTS` in `ui/panel_area.py` (a tree of "h"/"v" splits and "P" panels) and a `layout-<name>` icon in `ui/symbols.py`. It appears in *View → Panels* and the split button's menu. |
| A list with columns (in a utility, a dialog...) | Once it has its columns (`setHeaderLabels` / `setModel`), call `manage_columns(view, ctx, "<name>", fixed=1, widths={...}, stretch=...)` from `ui/columns.py`. Its headers can then be dragged and right-clicked like the file views', with bold titles, and it remembers its columns. `tests/test_chrome.py` checks that every list with a header has this. |
| A new icon | One small function decorated with `@shape("name")` in `ui/symbols.py`, drawn on a 16 × 16 grid; then `ctx.icons.symbol("name")` anywhere. |
| A new toolbar widget | A factory in `WIDGETS` in `ui/toolbar.py` (like the search box); it appears in *Settings → Toolbar*. |
| A new Settings page | A `Page(...)` in `core/settings_schema.py`; for more than rows of settings, a widget in `ui/settings/` named by the page's `custom` (see `tab.py`). |
| Info for a new kind of file | Subclass `InfoProvider` in `services/metadata/base.py`: set `exts`, write `extract(src)` returning an `Info` of `Section`s (and optionally a preview: image bytes, a path, or a function run later). Add it to the list in `services/metadata/registry.py`. It runs in a worker thread and the panel draws whatever it returns. |
| A new theme | Add a spec (about a dozen colours) to `SPECS` in `ui/themes.py`. `tests/test_themes.py` checks its contrast. |
| A new utility tab (e.g. "Compare folders") | Subclass `ui/utility/base.UtilityTab` (build the widgets, `get_state`/`restore`) and add it to `_REGISTRY` in `ui/utility/__init__.py`. The tab bar, styling, session and Ctrl+Shift+T then work for it. |
| A new rename rule | Add fields to `RenameRules` and a step to `new_name` in `core/rename_rules.py`, then a card in `ui/utility/rename_tab.py`. |
| Multi-layer tabs | Only `ui/panel.py` changes. Tabs are self-contained widgets that serialise themselves with `get_state()`, so the session format keeps working. |
| React to something (e.g. "folder opened") | `ctx.bus.subscribe(Topics.ACTIVE_LOCATION_CHANGED, your_function)`. |

## Testing

```bash
python tests/test_core.py          # non-GUI parts
python tests/test_cloud.py         # cloud-file states, with simulated OneDrive attributes
python tests/test_mounts.py        # Linux mount detection, with fake /proc/mounts, fstab, GVFS
python tests/test_smb.py           # SMB against a real server (see the top of the file)
python tests/test_open_remote.py   # streaming, mounting, Open With; plays a video in mpv if installed
python tests/test_saved_logins.py  # remembered logins (keyring + fallback file, migration, SMB)
python tests/test_open_with.py     # "Open with…": the list, the filter, the cache; Windows registry and .lnk files (simulated)
python tests/test_network_drives.py # Windows network drives: add, edit, remove, connect (Windows simulated)
python tests/test_devices.py       # live drives/mounts/cloud; does real rclone + disk-image mounts
python tests/test_themes.py        # contrast rules for every theme, no Qt warnings, readable desktop icons, tab dragging; fonts
python tests/test_settings.py      # Settings tab (every setting listed, search, apply, ↺), toolbar, icons, formats
python tests/test_gestures.py      # each gesture off (nothing happens) and on, in every view mode
python tests/test_archives.py      # every archive format made, listed, read back, extracted; preview = result; UI
python tests/test_layouts.py       # Columns view, and panel layouts (split right/down, close, presets, restart)
python tests/test_pins.py          # pinning: the store, pinned-first sorting, icons, Tree / Columns, renames
python tests/test_pods.py          # Pods: links not copies, deleting never touches the originals, the UI
python tests/test_usage.py         # Disk usage: totals, links not followed, rescans, treemap, sharing with Search, the UI
python tests/test_duplicates.py    # Duplicates: climbing, grouping, three passes, merge rules and steps, nothing changed, UI
python tests/test_chrome.py        # utility windows, vertical tabs, tab dragging, split button, outline, panes,
                                   # badges, graph, column order, terminal colours, pasted items selected
python tests/test_search.py        # index search == slow reference search (297 combinations), contents, speed
python tests/test_rename.py        # every rename rule, conflict checks, swaps/chains/undo on disk
python tests/test_block_devices.py # unmounted drives: which partitions, names, mount/unmount (udisksctl faked)
python tests/test_drive_usage.py   # drive bars: disk / rclone mount / rclone about, cache (rclone faked; --real asks yours)
python tests/test_transfers.py     # transfer engine: verify, failures, full drive, space check, moves, pause, log
python tests/test_many_files.py    # many small files, every way they can go: faults, cancelled or killed at any moment
python tests/bench_transfers.py A B  # (not a test) how fast it copies small files from folder A to folder B here
python tests/test_dragging.py      # real drags with the mouse in every view, the drop rules, focus and selection, Duplicate
python tests/test_safe_replace.py  # replacing, merging, links: what was there is never lost; with a local SFTP server
python tests/test_history.py       # History: recording, undo of every kind, never overwriting, size budget
python tests/test_info_panel.py    # Info panel: every provider, previews, and that it idles while closed
python tests/test_security.py      # what a file, archive, server or other user could try: each one stopped
python tests/test_gui.py           # the real interface, no screen needed; views draw as Qt would, terminal repaints
python tests/test_gui.py --shots   # ...and save screenshots to tests/screenshots/
```

## Known limitations

- **Tree view on gigantic folders:** Qt's tree has to visit every row, so with
  100,000+ items *in one folder* it pauses for about a second each time the list
  refreshes. Details, Icons and List stay smooth at that size.
- **The Windows terminal** needs `pip install pywinpty` to be a full console.
  Without it, each line you type runs as a separate command.
- **No undo** for file operations yet.
- Tested on Linux. Windows- and macOS-specific code paths (drive list, recycle
  bin, Windows terminal, cloud-folder detection and keep/free-up, opening pictures in
  Photos with next/previous, the taskbar icon, Pods' junctions and hard links, files
  opened through Explorer) are written but not tested on those systems. The cloud logic
  is tested with simulated attributes.
- Servers aren't discovered automatically yet: type the address once or save it with Connect….
- Archives are read-only when browsed: files can't be added to or removed from an existing
  archive (extract, change, compress again). Archives on network shares open in their app;
  copy them to this computer to browse them. Archives with encrypted contents can be
  browsed and extracted with their password; 7z archives whose file NAMES are encrypted
  can't be opened yet.
- Permissions/ACLs can't be viewed or edited from PyExplorer yet.
- Disk usage reads folders one by one (about a million files in 10 s on an SSD, or none at
  all when Search has indexed the folder); it can't read the NTFS master file table the way
  WizTree does.
- Duplicates is a test build: nothing is merged, moved, linked or deleted. It looks in folders on
  this computer and mounted drives (not SFTP / SMB addresses). Renamed and moved files are found by
  *Verify with checksums*, not by the quick comparison.
- Utility windows (Search, Rename… in a window of their own) are not reopened at start-up;
  as tabs they are.
- Cloud "syncing" and "sync error" states aren't shown yet: Windows only exposes them
  through a more complex API.
