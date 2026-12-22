# The right-click menu, and Send to

Every list of files has the same right-click menu: a folder, the results of a search, the largest files of Disk usage, a
group of duplicates, the differences of a sync, a transfer, History. A utility puts its own actions at the top. The rest
is what you know from the file views.

<p align="center"><img src="images/send-to.png" alt="The right-click menu of files in Disk usage, with Send to opened"></p>

**Send to** hands the files on to another utility, however many there are and wherever they are:

| Send to | What happens |
|---|---|
| **Rename…** | [Rename](rename.md) opens with exactly these files |
| **Compress…** | They are in the list of [Compress](archives.md) |
| **Checksums…** | A [checksum list](checksums.md) of them is made |
| **Copy / Move to a folder…** | You choose where, and it runs as a [transfer](transfers.md) |
| **New Pod…**, or one of your Pods | A [Pod](pods.md) gets links to them. The files stay where they are |

So a Pod can be a collecting place: send it files from three different searches, then compress them together, make a
checksum list of them, or copy them all to a stick. These tools get the files themselves, not the links.

*File → Send to* does the same for what is selected. In [Duplicates](duplicates.md), *Send ticked to* takes the files that
are ticked.

## What it leaves out

- **Nothing is taken away by mistake.** A row that stands for every copy of a file, or for a whole transfer, has no *Cut*,
  *Move to trash* or *Delete*. Nor has a whole drive.
- Only what can work is offered: files on a server can't be compressed, and files in the trash can't be renamed.
- Before something is done there is only *Open* and *Copy path*: in the list of what a sync, an extraction or a merge will
  change.

## If files change meanwhile

A utility shows what it found when it looked. If its files are changed, renamed or deleted afterwards, by you or by another
program, it says so or brings its list up to date. Nothing is done to a file that is no longer what it was.

---

← [Pods](pods.md) · [All pages](README.md) · [Network places and servers](network.md) →
