# Rename many files

In the spirit of Bulk Rename Utility: combine rules and see every new name before anything changes.

<p align="center"><img src="images/rename.png" alt="The Rename utility: current and new names above, the rules below"></p>

Ctrl+F2 opens it for the current folder, with the selected items ticked if there are any.
F2 with **several** items selected, or right-click → *Bulk rename*, opens it for exactly
those items, including search results from many folders. Any other list of files can [send](send-to.md) its files here.

The list shows **Name**, **New name** and **What happens** side by side, updating as you type, also with many thousands of
files. A name that can't be used is shown in red and says why. *Rename* and *Skip* above the list show only those.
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

**Safety:** nothing is renamed until you press *Run*. Two items can't end up with
the same name, an existing file is never overwritten, and invalid names are refused (`/`,
plus `<>:"\|?*` and reserved names on Windows). Swaps and chains (a → b while b → c)
and case-only changes are done safely via temporary names. If one rename fails, the others
still happen and that file keeps its old name. It is listed in [Transfers](transfers.md) while it runs, and
**Undo last rename** (or the [History](history-and-activity.md), at any time) puts everything back.

---

← [Search](search.md) · [All pages](README.md) · [Transfers](transfers.md) →
