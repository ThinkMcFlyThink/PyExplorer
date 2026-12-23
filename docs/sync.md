# Sync

Keeps two or more folders the same: a laptop and a NAS, a project and its copy on a stick, photos and their backup.
You see every difference side by side first. Nothing is copied or deleted until you have seen what will happen and
pressed *Run*.

*Tools → Synchronise folders…* takes the folders that are open in the panels. Or select two to five folders, and
right-click → **Synchronise these folders**. Each can be on this computer, a stick, a network drive or a server (SMB,
SFTP, FTP).

<p align="center"><img src="images/sync.png" alt="Two folders side by side: new, changed, renamed and deleted files in colours, with arrows between them"></p>

It opens in a window of its own, like the other [utilities](panels-and-tabs.md#utilities-in-a-window-or-a-tab). *Open as
tab* moves it into the main window, and *Settings → Utilities → Sync* chooses which it is from the start.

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
*Show* filters the list: *Changes*, *To decide*, *New*, *Overwrite*… and *The same*. Columns sort, move and resize like
everywhere else, in all the folders together.

**To decide otherwise**

- **Click a version** to use it in every folder.
- **Click an arrow** to leave that file alone, and again to undo.
- **Right-click** for more, also for several files or a whole folder at once: use A's or B's version, delete it
  everywhere, leave it alone, undo, always leave out `*.tmp`. Below that is the menu every file has, with
  [Send to](send-to.md).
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

*Synchronise…* lists what will happen in each folder, in the words every utility uses: *New*, *Overwrite*, *Rename* and
*Delete*. The buttons above the list show only one kind. It asks where replaced and deleted files go:

- **The trash.** Where there is none (a server, a network drive, a stick on Windows) they go to a hidden folder
  `.sync-trash` in the synchronised folder, sorted by date.
- **A folder you choose**, with the date in each name: `report (2026-12-19 184002).pdf`.
- **Nowhere**: gone for good.

If much of a folder would be deleted (half of it, or everything), you have to confirm that separately.

*Order*, beside *Synchronise…*, says [which files go first](transfers.md#in-which-order) in this sync: the smallest, the
newest… A saved sync keeps it. While the sync runs, *Details* opens the window where it can still be changed.

## While it runs

<p align="center"><img src="images/sync-running.png" alt="A sync at work: ticks on what is done, a bar in the row of a large file, and the speed plot below"></p>

The list stays where it is, and every row shows how far it is: waiting, being copied (**blue**), being checked
(**green**), done, or failed with the reason. A large file has a bar in its row, and a folder says how much of it is
done. *Show* narrows the list down: with *To go* it gets shorter as the work gets done.

The panel below has the whole of it: the bar, the time left, the speed plot, *Pause* and *Cancel*. *Details* opens the
[Transfers](transfers.md) window with every file. That one stays closed otherwise, unless a file fails while Sync isn't
open.

You can close the window. The sync goes on, and Sync opened again for these folders shows it again.

**When it is done**, the list still says what became of each file, and the button in the middle is what comes next:
*Undo…*, *Try again…* for what failed, *Continue…* after a cancel, or the files that are still to decide. *Compare again*
reads the folders again.

It runs through the same copy engine as every paste, so the same things hold as for any other copy made in PyExplorer:

- Every copy is checked against the original (unless that is switched off in *Settings → Utilities → Transfers*), and only then takes
  the place of the old version.
- Deleting comes last, and only if everything else went well.
- Only what you saw is replaced, renamed or deleted. If a file changed after it was compared, it is left as it is.

## Undoing a sync

A sync is in the [History](history-and-activity.md) like everything else, and *Undo* there (or *Undo…* right after it)
puts every folder back as it was: copies go, old versions and deleted files come back, renamed files get their old names.
Single files can be undone too.

- What changed since is left as it is, and nothing is overwritten.
- What was replaced or deleted comes back from where you had it put. If that was *Nowhere*, it can't.
- What Sync remembers goes back too, so the next sync doesn't take the undone copies for deleted files.

## Saved syncs

*Saved syncs…* keeps a name, the folders, how they are synchronised, in which order, and how it went last time. Opening one compares its
folders straight away. One whose stick isn't plugged in is marked. To change one, open it, change it, and save it under
the same name.

## What it leaves alone

These are listed under *Skip*, with the reason:

- Links. They are never followed or copied.
- Folders that can't be read, and everything missing in them.
- Another drive mounted inside a folder. If it weren't plugged in the next time, its files would look deleted.
- A file here that is a folder there.
- Two names that differ only in capitals, where not every one of the folders can tell them apart.
- Names that one of the drives can't hold, like `notes: May.txt` on a stick.

*Leaves out* is the list of names that take no part at all: `Thumbs.db`, `.DS_Store`, `$RECYCLE.BIN/` and the like.
*Change…* edits it: one name a line, with `*` and `?`. `logs/` means folders only, and `Website/cache/` only that one.
*Show: Left out* lists what it applies to.

## Good to know

- Nothing runs by itself: you start every sync.
- Permissions, owners and tags aren't compared. A copy gets the date and, on this computer, the permissions of the original.

---

← [Duplicates](duplicates.md) · [All pages](README.md) · [Checksums](checksums.md) →
