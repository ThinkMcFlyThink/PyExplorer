# Views, columns and zoom

Five ways to look at a folder. Switch with the buttons on the toolbar, *View*, or Ctrl+1 to Ctrl+5. The view
mode is **global**: switching changes every tab.

| View | Good for |
|---|---|
| **Icons** | Photos, videos, books and music: [thumbnails](#thumbnails), up to a large size |
| **List** | Many names at once: across and then down, or down and then across (*Settings → Views → List view*) |
| **Details** | Size, type, date and other columns |
| **Tree** | Folders opened in place, like Konqueror and Dolphin |
| **Columns** | The folders above the current one side by side, like the macOS Finder |

<p align="center"><img src="images/view-icons.png" alt="Icons view with picture thumbnails"></p>

<p align="center"><img src="images/view-tree.png" alt="Tree view with folders opened in place"></p>

## Getting around

- **Address bar:** click a folder in it to go there, or a `›` for a menu of its sub-folders. Click the empty space
  or press Ctrl+L to type a path (local paths complete themselves) or an address such as `sftp://user@host/path`.
  Files can be dropped on any folder in it. A path that is too long folds its first folders into a `«`; point at the
  bar to see all of it. In a Git repository, the [branch](git.md) is at its right end.
- **Filter:** just start typing in a folder (or press Ctrl+I) to show only the names that match. It understands the
  [search syntax](search.md#name-search-syntax).
- **Back, forward, up:** Alt+Left, Alt+Right, Alt+Up, and the side buttons of a mouse.
- **Hidden files:** Ctrl+Shift+H or Alt+. shows and hides them.
- **Folder colours:** right-click a folder → *Folder colour*, from the palette or any other.
- Folders refresh by themselves when something changes on the disk.

## Zoom

Ctrl + mouse wheel, Ctrl +/−/0, or the slider in the status bar. Each view mode remembers its own size.
Rows are as tall as the icon or the text needs, with a little air that grows with the font, the same in Details,
Tree, List and Columns. *Settings → Views → All views* makes them more compact, or roomier; the page of each view has its
icon size, and what else there is to set for it.

The files you are looking at stay in view when the icons, the window or the view mode change, and so does the one you
have selected.

**List view** fills **across, then down** (it scrolls up and down), or **down, then across** (it scrolls sideways,
as Windows Explorer's List does): *Settings → Views → List view*. In a folder shown in
[groups](#groups), the items always go across.

## Thumbnails

Files show a picture of what is in them instead of their type's icon: in the Icons view, and in List, Details, Tree
and Columns once their icons are 32 px or bigger. *Settings → Views → Thumbnails* sets both sizes, and can leave out
network drives and very big pictures.

| Kind | Shows |
|---|---|
| **Pictures** | The picture. AVIF, JPEG 2000 and Photoshop files need Pillow; HEIC needs pillow-heif too |
| **Camera RAW** (CR2, CR3, NEF, ARW, DNG, RAF, ORF…) | The preview the camera stored inside, turned the way the camera was held |
| **Videos** | The cover the video carries, or else a picture from 10% in, with a film strip down its sides. Needs FFmpeg |
| **Music** | The album art inside the file (MP3, FLAC, M4A, Ogg, WAV; other formats with FFmpeg), or else the folder's cover.jpg or folder.jpg |
| **Books and comics** | The cover of EPUB and Kindle books, the first page of comics (CBR and CB7 need 7-Zip) |
| **Documents** | The first page of PDFs; the preview Word, Excel, PowerPoint, LibreOffice, Pages, Krita and others save in their files |
| **Fonts** | “Aa” in the font |

Each kind has a switch in *Settings → Views → Thumbnails*. Videos, books and big photos are kept on disk, so a folder
opens with its thumbnails already there. On Linux they go in `~/.cache/thumbnails`, where GNOME's Files, Dolphin and
Thunar keep theirs: a thumbnail one of them made shows here at once, and the other way round. A file that is only in
the cloud (a OneDrive placeholder) never gets one, since reading it would download it.

## Sorting and columns

**Click a header to sort** by that column, and again for the other way round. Sizes, numbers, percentages and dates
sort in their own order, and names naturally ("file 9" before "file 10"). Folders come first (can be switched off).

Drag a header to move its column, Name included. Right-click a header to tick columns on and off and drag them into
order (Name is always shown). Every column can be resized, and the last one also fills the room left when the window
is resized.

Every list in PyExplorer works this way (Disk usage, Duplicates, History, Activity, Rename, Transfers, Compress and
Extract too), and each remembers its own columns, their order, widths and sort.

## Groups

*View → Group by* (also in a folder's right-click menu and the toolbar's *Sort* menu) puts headings between the files:
*Today*, *Yesterday*, *Last week* by date, or by name, type, size or [tag](tags.md).

<p align="center"><img src="images/groups.png" alt="A folder grouped by date, with headings like Today and Last week"></p>

- It works in every view, for every folder.
- The order inside a group is the folder's own sorting, and the groups follow it: sorted by date with the newest first,
  the newest group is on top.
- **Click** a heading to select what is under it. Its **arrow**, or a double-click, folds the group away. *Fold all
  groups* and *Unfold all groups* are in the same menu.
- The keyboard goes past the headings, and a drop on one means the folder on show.

## Selecting with a box

Press on empty space and drag: everything the shaded box touches is selected. In Details and Tree, anywhere beside an
item's icon and name counts as empty. Ctrl or Shift adds to the selection, and holding the box past an edge scrolls.

## Columns view

<p align="center"><img src="images/view-columns.png" alt="Columns view: the folders above the current one on the left, the selected folder's contents on the right"></p>

*View → Columns* (or the last button of the view switch, Ctrl+5) shows the current folder
with the folders above it as columns on its left, the way here highlighted in each, and the
selected folder's contents in a column on its right, as in macOS Finder.

- The current folder is a normal file view: select, drag, rename, right-click as usual.
- Click anything in another column to go there (the item is selected). Double-click a
  folder to open it straight away. Middle-click opens it in a new tab.
- **Right** (or Enter) opens the selected folder, **Left** goes back up.
- As many columns as fit are shown on the left; the address bar always shows the whole way.
- Files can be dropped on folders in any column.

## Pinning items to the top

Right-click files or folders → **Pin to top** (or *Edit → Pin to top / unpin*, which you can
give a shortcut in *Settings → Keyboard and mouse → Keyboard*). Pinned items come first in their folder whatever the
sort order, like a small group of their own:

- among themselves they follow the sorting (by name, size, type or date, ascending or
  descending, folders first or not), so they behave like the rest, just above it;
- a **pin** marks them (see Badges below); in Details, Tree and Columns a thin line
  separates them from the rest;
- it works in every view, inside folders opened in Tree view, in the Columns view's other
  columns, on network shares and inside archives;
- a pin belongs to its folder: the same name elsewhere isn't pinned. Renaming an item in
  PyExplorer keeps its pin. Right-click → **Unpin** puts it back in its place.

Pins are saved in `pins.json` (see [Where settings live](settings.md#where-settings-live)).

## Badges

**Badges** are the small marks an item can carry: the pin, its cloud state (OneDrive, Dropbox…:
faded when it is only online, a dot when it is always kept on this device), a link arrow
(links, like everything in a Pod), what [Git](git.md) says about it, and a dot for each of its
[tags](tags.md). In Details and Tree they have a **Badges** column of their
own (after Name), so the icons stay clean; point at one to see what it means. Hide that column
(right-click the column header) - or use Icons, List or Columns - and the badges go back on the
icons, each in its own corner.

## Big folders

Listings, search and the filter run in the background and show results as they come in, and only what is on the
screen is drawn. A folder of 100,000 files or a slow network share doesn't freeze the window: the longest pause
measured while 100,000 files come in is about 0.1–0.2 s. (Tree view is slower at that size, see
[Known limitations](limitations.md).)

---

[All pages](README.md) · [Tabs, panels and windows](panels-and-tabs.md) →
