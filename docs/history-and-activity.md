# History and Activity

**History** keeps what you did to your files, and undoes it. **Activity** shows what is running now.

## History

<p align="center"><img src="images/history.png" alt="The History utility with a bulk rename opened"></p>

Ctrl+H (or *Tools → History…*) opens the History tab. If it's already open, Ctrl+H goes to it.
Each row is one action, with the newest at the top. Expand an action to see every file in it.
*Show* narrows the list to one kind of action, or to what can still be undone. *Find* matches any part of a path.

| Action | Undo does |
|---|---|
| **Renamed** (F2, or the Rename tab) | renames back. Swaps and chains are handled safely |
| **Moved** (cut/paste, drag, Shift+F6) | moves back to the original folder and name, across drives and servers too |
| **Copied** | removes the copies (to the trash where there is one). The originals are not touched |
| **Created** (new folder / new file) | removes it, but only while it is still empty |
| **Moved to trash** | restores it to where it was, for as long as it is in the [trash](trash.md) |
| **Changed permissions** | puts back the [permissions and owner](permissions.md) from before |
| **Synchronised** | puts every folder back as it was before the [sync](sync.md#undoing-a-sync) |
| **Extracted** | removes what came out of the [archive](archives.md) (to the trash). Files it replaced aren't kept |
| **Deleted permanently** | can't be undone. It is listed only |

Select actions or single files and press **Undo** (or Ctrl+Z in the list, or right-click).
Several actions are undone newest first, because a later step may depend on an earlier one.
**Undo never overwrites anything.** If something is already back at the old name, or the item has moved
on since, that file is skipped with the reason in the status bar. You can retry once the
way is clear. Some cases can't be undone and say so in the *Status* column:

- a folder moved or copied **into an existing folder** of the same name. Taking it back would take the folder's old contents too.
- a **copy that replaced** an existing file, because the replaced file is gone.
- something that isn't in the trash any more.

What is done inside an [archive](archives.md) isn't in the History.

Double-click a file (or right-click → *Open containing folder*) to go to where it is now. The right-click menu is the one
of every file, for where the files are now, so what you moved last week can be [sent to](send-to.md) another utility.

**Kept between sessions** in `history.json` next to `settings.json`, for 30 days and up to 1,000 actions
(*Settings → Utilities → History*). To keep the file small, it saves the newest actions up to a budget
of 20,000 file paths, which is a few MB at most. A single bigger action (say, a 50,000-file bulk rename) is kept for the current session only,
and is marked *this session only*. Untick **Keep after closing** to have the history forgotten
when PyExplorer closes. *Clear history* empties the list. It never touches your files.

## Activity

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

---

← [Transfers](transfers.md) · [All pages](README.md) · [Disk usage](disk-usage.md) →
