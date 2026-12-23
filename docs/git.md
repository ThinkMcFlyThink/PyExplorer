# Git

A little help for folders that are in a Git repository. For commits, branches and the rest there is the
[terminal](terminal.md), or a Git program.

<p align="center"><img src="images/git.png" alt="A project folder: the branch in the address bar, and marks on changed files"></p>

- **The branch** is at the right end of the address bar, with how many commits are to push (↑) and to pull (↓). Point
  at it for more. Click it for a menu: show only the changes, go to the top of the repository, copy the branch's name.
- **Marks** show what Git says about each file, among the other [badges](views.md#badges):

  | Mark | Meaning |
  |---|---|
  | Yellow, with a dot | Modified since the last commit. On a folder: something in it is |
  | Green, with a plus | New: Git doesn't have it yet |
  | Red, with an exclamation mark | In conflict, to be resolved |
  | Grey ring | Ignored |

- **Changes only** (*View → Changes only*, or the branch's menu) shows just the files and folders with changes, hidden
  ones too. It stays on while you move about in the repository. Files that were deleted are counted in the bar above.

The marks follow what you do in your editor or the terminal within a few seconds. The numbers to push and pull are as
of your last `git fetch`: PyExplorer never contacts a server for them.

**It is safe to look.** A repository's own settings can name programs that `git status` runs, so just opening a folder
from somebody else could run something. PyExplorer reads those settings first and switches such programs off (only
Git LFS's own are let through). It never changes anything in a repository.

It needs `git` installed, and leaves network drives alone, as they would be too slow. *Settings → Views → Git* turns
it off, or only the branch, the marks, or the marks on what Git ignores.

---

← [Permissions and owner](permissions.md) · [All pages](README.md) · [Sidebar and drives](drives.md) →
