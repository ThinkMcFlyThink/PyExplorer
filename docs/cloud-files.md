# Cloud files

See which files are on this computer and which are only online, in OneDrive, Dropbox, Google Drive and iCloud folders.

<p align="center"><img src="images/cloud.png" alt="A OneDrive folder: the Badges and Status columns show what is on this device"></p>

Each file gets a small badge with the sync program's own icon:

| Badge | Means |
|---|---|
| Greyed out, and the file faded | only in the cloud |
| Full colour | on this device |
| Full colour with a dot | always kept on this device |

The tooltip says it in words, and so does the **Status** column (right-click the column header). On Windows, right-click
→ *Always keep on this device* / *Free up space*. Thumbnails and checksums never download a cloud-only file by accident.
*Show in system file manager* opens Explorer or Finder for extras such as OneDrive's Share and Version history.

| | Windows 10/11 | macOS | Linux |
|---|---|---|---|
| Detect cloud folders | ✓ every registered sync app (OneDrive personal + work, Dropbox, Google Drive, iCloud…) | ✓ `~/Library/CloudStorage` + iCloud Drive | ✓ rclone, onedriver, `onedrive` client, Dropbox, Nextcloud… (no per-file states) |
| Cloud only / on this device | ✓ | ✓ | — |
| Always kept on this device | ✓ | — (macOS doesn't report it) | — |
| Keep on device / Free up space | ✓ (same as `attrib +P` / `attrib +U`) | — | — |
| App icon in the badge | ✓ read from the installed app | ✓ | plain cloud badge |

The states come free with each folder listing, so this costs no speed. After *Keep* /
*Free up space*, the sync app does the work in the background, and PyExplorer re-checks the
states a few times over the next 30 seconds.

---

← [Network places and servers](network.md) · [All pages](README.md) · [Appearance](appearance.md) →
