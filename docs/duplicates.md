# Duplicates

Finds **copies of folders**, even when they aren't exact, and duplicate files. A `Thumbs.db` or a few extra photos
don't hide a backup.

*Tools → Duplicates…*, or right-click one or more folders (or empty space) → **Find duplicates**. It
looks in any number of places (*Choose where to look…*), read like Disk usage reads them: through
the [search index](search.md) when there is one, so an indexed folder opens at once.

> **Test build.** Merging, moving to the trash, moving and hard links are worked out and shown,
> but not carried out: those buttons say what they would do and change nothing (`CHANGES_ENABLED`
> in `services/duplicates.py`). *Export list…* and *Send ticked to* work, and so does the right-click menu
> every file has, with *Move to trash* for a single copy.

## Folders: the largest matches

<p align="center"><img src="images/duplicates.png" alt="The list of matching folders"></p>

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

## Merging copies

<p align="center"><img src="images/duplicates-merge.png" alt="Merging three copies of a folder: a card per copy, the files that differ, and a treemap of the result"></p>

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
trash) and **Merge B and C into A**. Both show the plan first, file by file, with the same words, colours and *Run* button
as [Sync](sync.md), Extract and Rename. Merging copies in what the copy merged into lacks, checks each
copy, and only then moves the other copies to the trash - one failure and nothing is trashed.
Replaced versions go to the trash too. It is done by the [copy engine](transfers.md) that does every copy, and can be undone
from the [History](history-and-activity.md).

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

## Files

<p align="center"><img src="images/duplicates-files.png" alt="Duplicate files in groups, all but one ticked"></p>

Duplicate files in **three steps, cheapest first**: the same size (from the index, free), the same
start and end (64 KB each), the same checksum (xxHash3 if installed, else BLAKE2b). Only files still
alike after a step are read further, with progress, *Pause* and *Stop*. Files in the matching
folders are skipped (merging those deals with them, so nothing counts twice), cloud-only files are
never read (it would download them), and hard links aren't counted as duplicates (they are one file).
**In each group, keep the** oldest copy, newest copy, copy with the shortest path or first copy
found **and tick the rest** - always keeping a copy in the folders you list - and every group keeps
at least one copy unticked whatever you tick. *Send ticked to* hands the ticked files to
[another utility](send-to.md).

Beside the list is the selected file: its picture as the [thumbnails](views.md#thumbnails) show it (a photo, a frame of a video, the
first page of a PDF, a cover), its size and date, and which copy is kept.

The right-click menu is the one of every file, with *Keep this one, tick the others* at its top. For a whole group, or
when every copy of a file is selected, it has nothing that takes files away.

---

← [Disk usage](disk-usage.md) · [All pages](README.md) · [Sync](sync.md) →
