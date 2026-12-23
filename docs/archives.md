# Archives: zip, 7z, tar and more

Archives open like folders, and you see what extracting does before it happens.

<p align="center"><img src="images/extract.png" alt="The Extract dialog previews the folder as it will look afterwards" width="780"></p>

**Open them like folders.** Double-click a zip, 7z, RAR or tar archive and you are inside
it: the address bar shows it as a step (`Downloads › photos.zip › 2024`), and Up leads back
out. Typing `/home/me/photos.zip/2024` in the address bar works too. Inside you can open
files (an app gets a temporary copy), copy or drag things out (to another folder, the
desktop, an email…) and search. Other formats 7-Zip reads (ISO, CAB, DMG, WIM, DEB…) and zip-based files (APK, EPUB, DOCX…)
open with *Open as folder* in the right-click menu. *Settings → Utilities → Archives* can make a
double-click open archives in their app instead.

**Change them like folders.** Drop files into an open zip, tar or 7z, or paste them, and they
are in it, in the folder you dropped them on. Delete, rename, new folder, and moving things about inside work as in
any folder, and so does moving files in or out with cut and paste. The bar above the files has
*Add files…* and *Extract…*, and says so if an archive can't be changed.

<p align="center"><img src="images/archive-edit.png" alt="Inside a zip archive, with the bar to add and extract files"></p>

- What was in the archive already is taken over as it is, not packed again, so adding a photo to a big
  zip is quick. (A compressed tar, such as `.tar.gz`, has to be packed again as a whole.)
- **The old archive is safe until the new one is whole.** The change is written to a new file beside it; every
  file added is read back and compared; only then does the new archive take the old one's place, in one step. A
  cancel, a full drive or a power cut leaves the old one as it was. It needs room for both for a moment.
- If a name is taken in the archive, you are asked: replace, skip or keep both.
- An archive with a password keeps it: what you add is encrypted too (with 7-Zip).
- **There is no trash inside an archive:** deleting from it asks first, and can't be undone. A file opened from
  an archive is a copy; to change it in there, save it somewhere and drop it back in.
- RAR, ISO and the others can only be read.

**Extract.** Right-click an archive:
- *Extract here*: an archive with one folder at its top goes right next to it; one with
  several items goes into a new folder named after it, so nothing spills out.
- *Extract to “name/”*: always into its own folder.
- *Extract…*: choose where, whether to make a new folder, what to do with **files that
  already exist** (ask, overwrite, skip, keep both), and a password if needed. The dialog
  **previews the destination folder as it will look afterwards**, with what is there already in
  between, in the words and colours every utility uses: *New*, *Overwrite*, *To decide* (you will be
  asked) and *Skip*. The buttons above the list show only one kind. It also says how much space is
  needed and how much is free. What it shows is exactly what *Run* does.

*Extract here* makes a folder for the files if the archive holds several items, so they don't end up all over the place;
*Settings → Utilities → Archives* can make it always or never do so.

Inside an archive, right-click selected items for *Extract…*. Extracting is a
[transfer](transfers.md) like a copy: it is listed there, can be paused and cancelled, and one damaged
file doesn't stop the others. It never writes outside the
destination (names like `../x` are refused), and goes into the History tab: Undo removes
what was new, never anything that was already there. The old version of a file it overwrites isn't kept.

**Compress.** Right-click files or folders:
- *Compress to “name.zip”*: in one go, next to them, in the format from *Settings → Utilities → Archives*.
- *Compress…* (also *File → Compress…*): the **Compress** panel, in its own window or, with its
  *Open as tab* button, as a tab (like Transfers). Choose the items (drop more on it), where
  and under which name, the **format** (ZIP, 7z, TAR + gzip / XZ / bzip2, plain TAR), the
  **level** (store … ultra), a **password** (with 7z, the file names can be hidden too),
  **split** into parts of so many MB, what to **leave out** (`*.tmp; .git; node_modules`) and
  whether to include hidden files. It counts what will go in before you start, lists the
  archives made with their progress, size before → after and result, and can cancel or
  show them. A half-made archive never stays behind. Any list of files can [send](send-to.md) its files here, however many.

ZIP and TAR need nothing extra. 7z, RAR, ISO and the other formats, passwords and split
archives use **7-Zip** when it is installed (free: 7-zip.org on Windows, the `7zip` or
`p7zip` package on Linux, `brew install sevenzip` on macOS).

<p align="center"><img src="images/compress.png" alt="The Compress panel" width="780"></p>

---

← [Checksums](checksums.md) · [All pages](README.md) · [Pods](pods.md) →
