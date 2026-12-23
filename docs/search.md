# Search

Finds files by name **as you type**, over millions of files, and by the text inside them.

<p align="center"><img src="images/search.png" alt="The Search utility with its filters open"></p>

Ctrl+F (or the magnifier in the address bar, or right-click a folder → *Search in this
folder…*) opens a Search tab for the current folder. Ctrl+F in the *Computer* view
searches the whole computer.

- **Look in:** any number of folders, drives, network shares or cloud folders
  (*+ Folder…*, *+ Drive*), or tick **Whole computer**: every local drive, plus network
  drives if you allow it in *Settings → Utilities → Search*. The toolbar's search box (type, then Enter)
  opens a Search tab for the current folder too.
- **Name:** searched **as you type**, using the [syntax below](#name-search-syntax).
- **Contains:** text inside the files. Press Enter to run it; *Aa* matches case, *.\**
  makes it a regular expression, *W* matches whole words only. Results show as they are found, with a
  *Matching line* column that has the matched text in ***bold italic***. Binary files are skipped.
- **Filters:** files and/or folders, extensions, size (at least / at most / between),
  date modified (today, last 7/30 days, last year, before / after / between dates),
  hidden files, folders to skip (e.g. `node_modules, .git`), and [tags](tags.md).
- **Results** use the normal views (Details, List, Icons, Tree), so you can open, drag,
  copy, delete, use Open With and right-click as usual. *Open containing folder* opens a
  folder tab with the file selected. Select several and press F2 to bulk-rename them, or
  [send them](send-to.md) to Compress, Checksums, another folder or a Pod.

**How it's so fast:** the first search of a place reads it once and builds an **index**
of every name, size and date. The names are kept in long strings, two thousand in each, so a name
search is a C-speed scan rather than a Python loop over millions of files. This
is the same idea that makes Voidtools' Everything fast. Measured on a test machine with
2.5 million files:

| | |
|---|---|
| Building the whole-computer index (first time only) | ~23 s, in the background |
| Loading it at the next start | ~0.2 s |
| A typical name search (`invoice`, `*.pdf`, `report 2024`) | 30–70 ms |
| Common words / filters (`python`, `ext:jpg;png`, "over 100 MB") | 0.1–0.4 s |
| Memory while loaded | ~40 MB per million files |

**Memory:** the saved index is loaded when PyExplorer starts, so the first search is
instant. Turn off *Settings → Utilities → Search → Load the index when PyExplorer starts* and it takes
no memory until your first search, which then waits a moment while it loads. *Let go of the index after* gives the
memory back when there was no search for a while.

**Keeping it current:** the index is saved in `~/.cache/pyexplorer/index` (or `index` inside
`PYEXPLORER_CONFIG_DIR` when that is set). An index inside a bigger one is dropped: the
bigger one answers for it. Changes made
by PyExplorer, and changes in folders open in a tab, are patched in within about 2
seconds. Anything else is caught by a background re-read when the index is older than
*Settings → Utilities → Search → Re-read the disk after* (default 30 minutes). Searches still answer
instantly from the old index in the meantime, and open Search tabs refresh by themselves
when the new one is ready. *Tools → Update search index* (or the button in the tab)
re-reads now. Network folders are indexed too, but only for the session.

**Shared with Disk usage:** both read folders through the same indexes, so the disk is read
once for both. Search a folder, then open Disk usage on it (or the other way round), and the
second one answers straight away. If both start reading the same folder at the same moment,
one waits for the other and uses what it read. *Settings → Utilities → Disk usage → Share what
is read with Search* turns this off.

## Name search syntax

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
| `tag:work`, `tag:"to do"`, `tag:` | has this [tag](tags.md); has any tag |
| `regex:^IMG_\d+` | regular expression |

It works in the *Name* box and in the [filter](views.md#getting-around) of a folder. `Aa` makes it case-sensitive, and the `?` button lists the syntax (click an
entry to insert it).

---

← [Info panel](info-panel.md) · [All pages](README.md) · [Rename](rename.md) →
