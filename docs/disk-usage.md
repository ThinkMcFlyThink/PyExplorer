# Disk usage

What takes up the space? In the spirit of WizTree.

<p align="center"><img src="images/disk-usage.png" alt="Disk usage: a folder tree with bars, file types and a treemap"></p>

Right-click a folder or a drive (also in the Computer view) → **Analyse disk usage**, or *Tools →
Disk usage…* for the current folder. It reads everything below - links not followed (nothing
counts twice), staying on that drive - and shows:

- **the tree**, biggest first, folders and files together, each with a bar for its share of its
  folder, its size, the space it really takes on the disk, and how many files and folders it holds;
- **Types**: every extension with its total size, share and count. Choose one and its files light
  up in the treemap;
- **Largest files**: the thousand biggest, wherever they are;
- **the treemap**: every file a block as big as the space it takes, folders as frames around their
  files, coloured by kind of file. It shows the folder selected in the tree; click a block to select
  it, double-click a folder to go into it, ▲ to go back up.

Right-click anything for the menu every file has, to open it, delete it or [send it](send-to.md) to another utility, and
to rescan a folder. The totals follow straight away, and what you had opened in the tree stays open.
*Change folder…* and *Rescan* are at the top. It opens in a window of its own (or as a tab: its button).

**Shared with Search.** Disk usage reads through the [search index](search.md), so
nothing is read twice:

- a folder that Search has indexed opens at once, with "read 12 min ago, shared with Search"
  shown at the top, and so does a folder inside it;
- a folder Disk usage has read can then be searched without reading it again;
- an index older than *Settings → Utilities → Search → Re-read the disk after* is shown at once and read
  again behind it, and the figures update when that is done;
- *Rescan* always reads the disk.

Folders the index leaves out (*Never index*) are still read, so the totals are always complete.
*Settings → Utilities → Disk usage → Share what is read with Search* turns sharing off; Disk usage then
reads on its own every time.

---

← [History and Activity](history-and-activity.md) · [All pages](README.md) · [Duplicates](duplicates.md) →
