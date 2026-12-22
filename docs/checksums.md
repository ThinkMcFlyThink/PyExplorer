# Checksums

A list of every file in a folder with its checksum. Later, or on another computer, it tells you whether all of them
are still there and still the same: after a download, on a backup drive, before you throw the originals away.

<p align="center"><img src="images/checksums.png" alt="A checksum list being verified: most files are the same, one changed, one is missing"></p>

## Making a list

Right-click a folder or some files → **Checksums…** (or *Tools → Checksums…*). Choose the kind (SHA-256, MD5 and
others); **Save** puts the list into the folder as `Photos.sha256`.

To check one download, paste the checksum from its web page into *Compare with*.

## Checking a list

Right-click a list (`.sha256`, `.md5`, `SHA256SUMS`…) → **Verify the checksums in it**. Every file gets a result:

| Result | Meaning |
|---|---|
| ✓ The same | It is what it was |
| ✗ Changed | Its contents are different now |
| ✗ Missing | It isn't there any more |
| + Not in the list | It was added since |

The buttons above the list show only one kind, or only the problems. Right-click files in it to open them, or to
[send them](send-to.md) to another utility. If files are changed or deleted while the list is open, it says so.

The lists are the ones that `sha256sum` and `md5sum` write and check, so anybody can use them without PyExplorer. It
also reads the BSD form and `.sfv` files. Names in a list that lead out of its own folder are only looked up if you say so.

For one file, [Properties](files.md) and the [Info panel](info-panel.md) have its SHA-256. Copies are checked by
themselves: see [Transfers](transfers.md).

---

← [Sync](sync.md) · [All pages](README.md) · [Archives](archives.md) →
