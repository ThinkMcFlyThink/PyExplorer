# Transfers: copying and moving

PyExplorer copies and moves files with an engine of its own, in the spirit of TeraCopy. It **checks every file** by
default, goes on when one fails, and never puts an existing file at risk.

<p align="center"><img src="images/transfers.png" alt="The Transfers window during a copy: progress, speed plot and a tick per file"></p>

Every paste, drag-and-drop and *copy/move to other panel* goes through it, and so does everything the
[utilities](README.md#utilities) do to files: a [sync](sync.md), an [extraction](archives.md), a [bulk rename](rename.md).
They are all listed here, can be paused and cancelled here, and are in the [History](history-and-activity.md).

Its **transfer window** opens by itself when a copy or move takes more than a second, or
when a file fails (*Settings → Utilities → Transfers*: after longer, for every one, or only for problems), and
it never takes the keyboard away from what you are doing. Ctrl+J or *Tools → Transfers…* opens it at any time.
A sync shows its progress in its own window instead.
When it is done, what arrived is **selected** in the folder it went to, under the names it got
("photo (2).jpg" after *Keep both*), unless you selected something else there meanwhile.
PyExplorer can't replace copies made by *other* programs.

**A file of that name is there already?** You are asked, for one or for all of them. *Files that already exist* on the same
page answers for you: keep both, skip, or overwrite (then nothing warns you before a file is replaced).

- **Verified by default.** Each file is checksummed while it's copied, then the copy is read
  back and checked against it. On local drives the copy is flushed to disk first and read back past the
  system's memory, so the check reads the disk itself (on Windows: for files up to 64 MB; bigger ones are read
  back from memory there). A copy that came out different is removed and marked. The default checksum is
  BLAKE2b; xxHash3, MD5, SHA-1 and SHA-256 are in *Settings → Utilities → Transfers*. Verification can be turned off there.
- **Many small files are quick.** See [Many small files](#many-small-files).
- **You choose which files go first.** See [In which order](#in-which-order).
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
- **What you see:** a big progress bar, the current file, current and average speed, the time **elapsed** and the
  time **remaining**, ✓/✗ counts, a **speed plot**, Pause/Resume/Cancel, and the file list with a ✓ or ✗ per file.
  In the bar and in a large file's row, **blue** is what is copied and **green** what is checked. Checking counts as half
  of the work, so the percentage doesn't stand still at the end.
  Nothing moves while files go by: a path that is too long loses its start (point at it to see all of it).
  *Show: Problems* lists just what needs attention. The file list can be hidden with the *Files* checkbox.
  Double-click a file to open its folder.
- **A transfer log.** A new copy never wipes the earlier ones. Every transfer stays listed with its
  date and time, number of files, size, average speed and result, until you press *Clear finished*.
  The list is kept between sessions in `transfers.json`, and the files of each transfer in the folder `transfers` beside
  it. Full file lists are saved for the newest transfers, up to 50,000 rows. Failed and not-copied files are always saved.
- **Window or tab.** The window is the default, and it **stays open when done** (both changeable
  under *Settings → Utilities → Transfers*). *Open as tab* moves it into the main window as a
  Transfers tab, **shaded like a progress bar** while copying. *Open in a window* moves it back.
  A transfer that starts shows the window or tab without taking the keyboard focus.
- **Taskbar progress**, in window or tab mode: Windows (the taskbar button), KDE Plasma /
  GNOME docks / Plank through the Unity launcher API (needs PyExplorer installed with a
  `pyexplorer.desktop` file), and Cinnamon / MATE / Xfce through the XApp window hint.
- Quitting while something is copying asks first.
- There is one way to copy, and everything uses it: pasting, dropping, *Duplicate*, Sync, undoing a move, and
  fetching a file from a server to open it.

## In which order

*Settings → Utilities → Transfers → Order* says which files go first. The *Order* drop-down in the transfer window changes
it while files are being copied, also while it is paused: what was begun stays, and the rest is put in the new
order. A [sync](sync.md) can have an order of its own.

| | |
|---|---|
| **Automatic** | Folder by folder, as the disk lists them. The quickest way with a hard disk, and the default |
| **By name** | Folder by folder, in the order of the names. If it stops, you know how far it came |
| **Smallest first** | Most files are there soon |
| **Largest first** | Most of the data is there soon |
| **Newest first**, **Oldest first** | By the date the files were changed |

- **All together, or folder by folder.** By size and date, all the files of a transfer are put in one order, whatever
  folder they are in. *One folder at a time* takes the folders by name, and the order holds in each.
- **Small files stay together.** By size, files below 1 MB count as equally big and go folder by folder. Sorted strictly,
  nearly every file is in another folder than the last one, and a disk spends more time looking for them than reading them.
  You choose the size; at 0 the order is strict.
- **Folders come with their files.** A folder is made when its first file is copied, so a copy that was stopped has no empty
  folders that look as if they were done. *Make all folders first* makes the whole structure at the start instead.

Good to know:

- A hard disk is slower in any order by size or date: it has to look for every file in another place. An SSD doesn't mind.
- Stopped halfway, a copy by size or date leaves most folders incomplete. *By name* and *Automatic* finish one after the
  other.
- What is renamed comes before what is copied, and what is deleted comes last, in every order. Two transfers that run at
  the same time each have their own.
- The time remaining takes into account that a small file takes longer than its size says. It is still a guess, and less
  sure at the start of an order by size.

## Many small files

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
*Settings → Utilities → Transfers → Small files: One at a time* goes back to the old way.

---

← [Rename](rename.md) · [All pages](README.md) · [History and Activity](history-and-activity.md) →
