# Pods

Collect files from anywhere in one place, without moving or copying them.

<p align="center"><img src="images/pods.png" alt="A Pod with links to files and folders from different places"></p>

A **Pod** is a folder of links. *Right-click empty space → Create new → Pod…* (or *File → New Pod…*)
makes one. Copy, paste or drop files and folders **into** it and PyExplorer puts a **link** there
to each instead of a copy: every program sees them in the Pod, but they stay where they are, and
changing one changes the original. Deleting the Pod removes **only the links** - the files and
folders they lead to are never touched (anything saved straight into the Pod, not a link, is kept).
Deleting or renaming an item inside a Pod is about that link only.

A Pod is a normal folder otherwise: colour it, pin it, add it to the sidebar, rename or move it.
Its icon has a small pod in the corner, the Type column says *Pod*, and its items carry the
link arrow; right-click one → *Show the original*. A hidden `.pyexplorer-pod` file inside marks it,
so it stays a Pod when moved or renamed, even by other programs.

**Collect from anywhere:** right-click files in any list (a search, Disk usage, duplicates...) → [Send to](send-to.md) puts
them into a new Pod or one you have.

**Hand them on:** *Compress*, *Checksums* and *Send to → Copy to a folder…* take the files themselves, so a zip of a Pod is a
zip of everything in it. A plain Ctrl+C, Ctrl+V to another folder makes links there too.

## All your Pods, in one window

<p align="center"><img src="images/pods-window.png" alt="The Pods window: a card for each Pod, and what is in one of them at the side"></p>

*Tools → Pods…* shows every Pod you have, as cards: pictures of what is in it, how many links, how big the originals
are together, when it was last changed, and whether every link still leads somewhere.

- **Click a card** and a panel opens at the side with everything in that Pod and the folder each original is in.
  Click beside the cards, or press Esc, to close it. **Double-click** (or Enter) opens the Pod in the main window.
- **Drop files on a card** and they are linked into that Pod. Dropped on *New Pod…*, or beside the cards, they start a new one.
  Dropping on the panel, or Ctrl+V, puts them into the Pod it shows.
- **Find a Pod or a file** looks in the names of the Pods and in what they hold: type the name of a file to see which Pods have it.
- **Right-click** has everything the menu has for a folder (colour, rename, compress, delete…), and *Take off this list*,
  which forgets the Pod but leaves its folder alone.

**Look for Pods** finds those that aren't in the list, for example from another computer or a stick: in your home
folder, on the whole computer, or in a folder you choose. Right-click a Pod anywhere in PyExplorer → *Show in Pods*
opens this window with it on show.

### When an original isn't there

| The card says | What it means | What you can do |
|---|---|---|
| *1 original is missing* | It was moved, renamed or deleted | *Fix…* looks for it by its name, in the History and in your folders, and points the link to where it is now. Or remove the link |
| *Travel stick is not connected* | The original is on a drive that isn't there now | Nothing: the link works again when the drive is back |
| *This folder is gone* | The Pod itself was moved or deleted by another program | *Look for it…*, or *Forget it* |

Nothing is changed before you have seen where each original was found and agreed. Links you remove go to the trash.

### Its settings

*Settings → Utilities → Pods*: open it in a window or as a tab, pictures on the cards or lower cards without them, and
whether the size of linked folders is worked out on this computer's drives only, on network drives too, or never.

## How the links are made

Links are symbolic links on Linux and macOS. On Windows, folders become directory junctions (no
special rights needed) and files symbolic links when Windows allows them (Developer Mode),
otherwise hard links (which only work on the same drive). A hard link *is* the file, under a second name: deleting the
original leaves it in the Pod, so it is never reported as missing.

---

← [Archives](archives.md) · [All pages](README.md) · [Send to](send-to.md) →
