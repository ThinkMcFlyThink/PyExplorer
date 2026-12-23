# Tabs, panels and windows

<p align="center"><img src="images/panels.png" alt="Three panels: one big, two on the right"></p>

## Tabs

| | |
|---|---|
| Ctrl+T / Ctrl+W | Open / close a tab |
| Ctrl+Shift+T | Reopen the tab closed last |
| Ctrl+Tab / Ctrl+Shift+Tab | Next / previous tab |
| Middle-click a folder | Open it in a new tab |

Drag tabs to reorder them, or to another panel. A tab on another computer (SFTP, SMB, FTP, a mounted network share or
a mapped drive) has a small globe on its icon.

## Split view and panel layouts

F3 turns one panel into two (the current tab moves to the
right), and F3 again puts every tab back into one panel. Beyond that, panels can be split
like terminals in Terminator:

| | |
|---|---|
| **Split right** (Ctrl+Shift+E) | Cuts the current panel in two, side by side. The new half opens the same folder. |
| **Split down** (Ctrl+Shift+O) | The same, one above the other. Split any panel again, in either direction. |
| **Close panel** (Ctrl+Shift+W) | Its tabs move to the panel you used before it, so nothing is lost. |
| **Layouts** | *One panel*, *Two side by side*, *Two, one above the other*, *Three side by side*, *Four (2 × 2)*, *One big, two on the right*. Panels and tabs are kept; panels that don't fit hand their tabs over. |

They are in *View → Panels* and in the menu of the **split button** at the right end of each
panel's tab bar, next to "+" (it acts on that panel; *Settings → Window → Toolbar* can also put a
split button on the toolbar). With more than one panel, the active one has an **outline** in
the theme's accent colour (*Settings → Window → Layout* turns it off). Drag the lines between panels to resize them. "The other panel"
(Shift+F5 / Shift+F6, *Move tab to other panel*) is the one you used last; F6 goes round them
all. When panels are put back together (F3, fewer panels, closing one), a folder that is
already open there isn't added twice, so splitting and joining never leaves copies of the
same tab. The layout, sizes and every panel's tabs come back next time.

**Moving tabs between panels.** Drag a tab out of its bar - down, up, or sideways past its
end towards the panel next door - and it leaves for another panel: drop it on that panel's tabs
(an accent mark shows where it will go) or anywhere on its folder (it goes at the end). The
panel it is over lights up. A panel left with no tabs closes. *Move to other panel* in a tab's
right-click menu does the same without the mouse.

**Vertical tabs.** *Settings → Window → Tabs → Tab bar*:

- *Down the left side* / *Down the right side*: the same tabs as along the top, turned on
  their side (the names read upwards on the left, downwards on the right), with "+" and the
  split button above them;
- *A list on the left* / *A list on the right*: a row for each tab with its icon, its name and a
  close button (drag the list's edge to make it wider).

**To your taste.** The same page sets what a tab says (the folder, the folder with the one it is in, or the whole path),
how wide it gets, whether it has a close button, whether the wheel goes through the tabs, and how long files must be held
over a tab before it opens. A folder you middle-click opens behind the one you are in, or in front.

<p align="center"><img src="images/vertical-tabs.png" alt="Tabs as a list on the left"></p>

## Utilities: in a window or a tab

Search, Rename, History, Activity, Settings, Disk usage, Duplicates, Checksums and Sync open in **a window of their own**
by default, like Transfers and Compress. Each has a button to move it into the main window **as a
tab** ("Open as tab") and back ("Open in a window"), and *Opens in* on its page under *Settings →
Utilities* chooses where it starts. As tabs they sit in the tab bar beside folder tabs, can be
moved between panels, are saved with the session and reopen with Ctrl+Shift+T; they look
different on purpose: an accent-tinted tab, and a tinted header band across the top. A
utility in a window opens folders in the main window's current panel; Ctrl+W or Esc closes
the window.

Every list of files in them has the right-click menu of the file views, and can hand its files on: see
[Send to](send-to.md).

## Side panes

The sidebar (F9), the [terminal](terminal.md) (F4) and the [Info panel](info-panel.md) (Alt+P) can be dragged by their
title bars to any edge of the window, or out of it. *Settings → Window → Layout → Lock the side panes* keeps them put.

## The next start

Tabs (Search, Rename and History with their settings included), panels, each tab's history, scroll position,
selection, opened tree folders, the window's layout and the terminal all come back at the next start. They are saved
every 20 seconds, so a crash costs little. *Settings → Window → Tabs* can make PyExplorer start in
your home folder instead, or in any **start folder** you choose there (Alt+Home goes to it too).

---

← [Views, columns and zoom](views.md) · [All pages](README.md) · [Working with files](files.md) →
