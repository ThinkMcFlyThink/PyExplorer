# Sync

Keeps two or more folders the same: a laptop and a NAS, a project and its copy on a stick, photos and their backup.
You see every difference side by side first. Nothing is copied or deleted until you have seen what will happen and
pressed *Start*.

*Tools → Synchronise folders…* takes the folders that are open in the panels. Or select two to five folders, and
right-click → **Synchronise these folders**. Each can be on this computer, a stick, a network drive or a server (SMB,
SFTP, FTP).

<p align="center"><img src="images/sync.png" alt="Two folders side by side: new, changed, renamed and deleted files in colours, with arrows between them"></p>

It takes the place of the panels, because it needs the width. *Back to the panels* brings them back as they were, and so
does opening any folder. Sync stays as it is too: open it again from the menu. If you prefer, it can be a window of its
own (the button, or *Settings → Behaviour → Utilities open in*).

## Three ways to do it

| | |
|---|---|
| **Two-way** | What you changed, added, renamed or deleted in any of the folders happens in the others |
| **Mirror** | The others become exact copies of one folder. What only they have is deleted |
| **Update** | New and newer files go from one folder to the others. Nothing is deleted |

## Reading it

Every line is the same file in every folder. The colours are those of your theme, and the sign says the same:

| Sign | In this folder the file |
|---|---|
| ● | is the version that is used |
| + | is new: it is copied here |
| ↻ | is replaced by the version used |
| ✎ | is renamed, as it was in the other folder: nothing has to be copied |
| ✕ | is deleted |
| ! | changed, and so it did elsewhere: you decide |

The arrows between the folders show where a file comes from, `=` is the same on both sides, and `⊘` is left alone.
*Show* filters the list: *Changes*, *To decide*, *New*… and *The same*. Columns sort, move and resize like everywhere
else, in all the folders together.

**To decide otherwise**

- **Click a version** to use it in every folder.
- **Click an arrow** to leave that file alone, and again to undo.
- **Right-click** for more, also for several files or a whole folder at once: use A's or B's version, delete it
  everywhere, leave it alone, undo, show it in its folder, always leave out `*.tmp`.
- A double-click opens the file.

If a file changed in more than one folder, Sync asks you. *Changed in more than one: use newest* decides for all of them.

## How it knows what was deleted

A file that is in A and not in B: is it new in A, or did you delete it from B? Looking at the folders can't tell. So
after a sync PyExplorer remembers what they held.

- **The first time nothing is known yet, so nothing is deleted.** What is missing is copied, and you are asked about
  files that differ.
- **It only trusts that memory for the very same folders.** A two-way sync leaves a small hidden file,
  `.pyexplorer-sync`, in each of them to recognise them by. With another stick in the slot, a drive that isn't mounted or
  a folder put back from a backup, the memory doesn't count: it is like the first time, and nothing is deleted. Mirror
  and Update need no such file, and leave none.
- **What failed, or wasn't decided, comes up again** the next time.

Two files are the same if they have the same size and date (within two seconds: some drives keep no better). *Compare by:
content* reads them and compares checksums instead, which is slower, and sure.

## Before it starts

*Synchronise…* shows what will happen in each folder, and asks where replaced and deleted files go:

- **The trash.** Where there is none (a server, a network drive, a stick on Windows) they go to a hidden folder
  `.sync-trash` in the synchronised folder, sorted by date.
- **A folder you choose**, with the date in each name: `report (2026-12-19 184002).pdf`.
- **Nowhere**: gone for good.

If much of a folder would be deleted (half of it, or everything), you have to confirm that separately.

It runs as a [transfer](transfers.md), so you can pause and cancel it, and see what happened to every file. The same
things hold as for any other copy made in PyExplorer:

- Every copy is checked against the original, and only then takes the place of the old version.
- Deleting comes last, and only if everything else went well.
- Only what you saw is replaced, renamed or deleted. If a file changed after it was compared, it is left as it is.

## Saved syncs

*Saved syncs…* keeps a name, the folders, how they are synchronised and how it went last time. Opening one compares its
folders straight away. One whose stick isn't plugged in is marked. To change one, open it, change it, and save it under
the same name.

## What it leaves alone

These are listed under *Left alone*, with the reason:

- Links. They are never followed or copied.
- Folders that can't be read, and everything missing in them.
- Another drive mounted inside a folder. If it weren't plugged in the next time, its files would look deleted.
- A file here that is a folder there.
- Two names that differ only in capitals, where not every one of the folders can tell them apart.
- Names that one of the drives can't hold, like `notes: May.txt` on a stick.

*Leaves out* is the list of names that take no part at all: `Thumbs.db`, `.DS_Store`, `$RECYCLE.BIN/` and the like.
*Change…* edits it: one name a line, with `*` and `?`. `logs/` means folders only, and `Website/cache/` only that one.

## Good to know

- Nothing runs by itself: you start every sync.
- Permissions, owners and tags aren't compared. A copy gets the date and, on this computer, the permissions of the original.
- A sync isn't in the [History](history-and-activity.md), so it can't be undone there. What it replaced and deleted is
  where you chose.

---

← [Duplicates](duplicates.md) · [All pages](README.md) · [Checksums](checksums.md) →
