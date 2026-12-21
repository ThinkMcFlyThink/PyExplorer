# Permissions and owner

Who may read, change and run a file. Right-click one or more items → *Properties* → **Permissions**
(or *File → Permissions…*).

<p align="center"><img src="images/permissions.png" alt="The Permissions page of Properties" width="560"></p>

## Linux, macOS and SFTP servers

- **Owner and group**, and a box each for *Read*, *Write* and *Run* (for folders: *Open*), for the owner, the group
  and everybody else. Below them is the same as a number (`644`) and as letters (`rw-r--r--`). You can type the number.
- **Several items at once:** where they differ, a box shows a dash. Only what you touch is changed.
- **Also for everything in the folder** carries the change to all that is inside. *Run* is then only given to folders
  and to files that can be run already, so text files don't turn into programs. Links are never followed.
- **Not yours?** PyExplorer offers to do it with the administrator's rights. Your system asks for the password;
  PyExplorer never sees it.
- Further rules (ACLs) are shown, but can't be changed here.

## Windows

- The **attributes** (read-only, hidden, archive…) and the **owner**.
- The **rules**: who may do what, and which ones come from the folder above. Add one, change it or remove it, or
  stop taking over the folder's rules.
- If Windows doesn't let you, it asks for the administrator.

This page is written for Windows but tested only with a simulated one so far
(see [Known limitations](limitations.md)).

## Undo

Nothing happens before *Apply*. Every change is in the [History](history-and-activity.md), where Undo puts back what
was there before.

---

← [Tags](tags.md) · [All pages](README.md) · [Git](git.md) →
