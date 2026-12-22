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
Its icon has a small green pod in the corner, the Type column says *Pod*, and its items carry the
link arrow; right-click one → *Show the original*. A hidden `.pyexplorer-pod` file inside marks it,
so it stays a Pod when moved or renamed, even by other programs.

**Collect from anywhere:** right-click files in any list (a search, Disk usage, duplicates...) → [Send to](send-to.md) puts
them into a new Pod or one you have.

**Hand them on:** *Compress*, *Checksums* and *Send to → Copy to a folder…* take the files themselves, so a zip of a Pod is a
zip of everything in it. A plain Ctrl+C, Ctrl+V to another folder makes links there too.

Links are symbolic links on Linux and macOS. On Windows, folders become directory junctions (no
special rights needed) and files symbolic links when Windows allows them (Developer Mode),
otherwise hard links (which only work on the same drive).

---

← [Archives](archives.md) · [All pages](README.md) · [Send to](send-to.md) →
