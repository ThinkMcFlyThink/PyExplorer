# Working with files

Copying and moving have a page of their own: [Transfers](transfers.md).

| | |
|---|---|
| **Copy, cut, paste** | Ctrl+C, Ctrl+X, Ctrl+V, **shared with other file managers** (Explorer, Finder, Dolphin, Nautilus). What was pasted is selected when it arrives. |
| **Copy / move to the other panel** | Shift+F5 / Shift+F6 |
| **Duplicate** | Ctrl+D: a copy next to each selected item, as "photo (2).jpg" |
| **Rename** | F2. With several items selected, the [Rename](rename.md) utility opens |
| **Delete** | Delete moves to the [trash](trash.md), from where it can be restored. Shift+Delete deletes for good |
| **New** | A folder (Ctrl+Shift+N), an empty file, or a [Pod](pods.md) |
| **Copy path** | Ctrl+Shift+C |
| **Properties** | Alt+Return: sizes of folders, a SHA-256 checksum, and the [permissions and owner](permissions.md) |

If a name is already taken you are asked: replace, skip or keep both. Most of it can be undone in the
[History](history-and-activity.md).

## Dragging files

Files can be dragged from and to every view, the address bar's folders, the sidebar, and other programs (dropped on a mail program, files are attached).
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

- *Settings → Files → Opening and dragging* can make the first two the same: always moved, or always copied. The line
  at the bottom goes by it, and Ctrl and Shift still do what they do.
- In Details and Tree, a folder is aimed at by its **Name** column. Its other columns, files and empty space
  mean the folder on show, so a full list still has room for a drop. (If the files are in that folder
  already, the whole row is the folder.)
- A **selected** row can be dragged by any of its columns. Beside the name of a row that isn't selected, a drag
  draws a selection box.
- Only the **left** button drags. The right button always means the menu, for the item it went down on.
- What was dragged stays selected; what arrives is selected where it went, and the keyboard goes there.
- Hold the files near an edge to scroll, or over a tab for half a second to open it.

## Open with any application

<p align="center"><img src="images/open-with.png" alt="The Open with dialog" width="520"></p>

Right-click a file → *Open With* lists the applications for that kind of file, your default first. *Other
application…* lists **every** installed application. Type to filter the list, or type a command. A file that no
application is known for asks by itself.

---

← [Tabs, panels and windows](panels-and-tabs.md) · [All pages](README.md) · [The trash](trash.md) →
