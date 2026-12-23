# Sidebar and drives

<p align="center"><img src="images/drives.png" alt="The Computer view: every drive with how full it is"></p>

## The sidebar

The sidebar is entirely yours (F9 shows and hides it). Add any folder, drive or network place to any category: drag
it in from a view or from another program, or right-click it. Rename, reorder and delete categories, and drag items
between them. A click on a category's header folds it away.

**Cloud, Drives and Network are live**: they show what is synced, plugged in or mounted right now. **Trash** is at the
end of the drives ([The trash](trash.md)), and the [tags](tags.md) you use have a section of their own. Files can be
dropped on both.

## Drives, mounts and cloud storage

Plug in a USB stick, run `rclone mount`, open a share in Nemo or start a sync app, and it
appears in the sidebar and the Computer view straight away. It disappears again when
it's removed. The status bar says what was connected or removed.

| Sidebar section | What appears there |
|---|---|
| **Cloud** | rclone mounts of cloud remotes (OneDrive, Google Drive, Dropbox, pCloud, MEGA, Proton Drive, S3…), onedriver, pCloud Drive, Google Drive from GNOME Online Accounts, and the folders of sync apps: the `onedrive` client, Dropbox, Nextcloud/ownCloud, Insync, MEGA. On Windows/macOS: every registered sync app. Hidden when there is none. |
| **Drives** | Disks and partitions, USB sticks and SD cards, DVDs, phones and cameras (MTP), and other mounts in `/mnt` or your home folder (mergerfs, gocryptfs…). On Linux, disks that are plugged in but **not mounted** are listed too, with a dimmed name. Click one to mount it, as in Nemo. |
| **Network** | Your saved connections, plus SMB/NFS/SSHFS mounts, rclone mounts of SFTP/SMB/FTP/WebDAV remotes, shares opened in Nemo, and `/etc/fstab` shares (greyed "not mounted" until opened). |

**Network drives (Windows).** *File → Map network drive…* (also in the right-click menus of the
sidebar's Network section and the Computer view) gives a shared folder a drive letter, with another login if
the server needs one. Right-click a network drive → **Edit network drive…** (letter, folder, login;
if the new settings don't work, the old drive is put back) or **Remove network drive…** (only
disconnects it: the files stay on the server). They are Windows' own drives, so every program sees
them. A drive Windows remembers but isn't connected to is listed dimmed; opening it connects it.

**Mounting (Linux).** Drives that are there but not mounted (a second internal disk, the Windows
partition, a USB stick that wasn't auto-mounted) show a dimmed name in the sidebar and as *Drive (not
mounted)* in the Computer view. Mounted drives that can be unmounted have a small **eject button (⏏)**
at the end of their row (sidebar and Computer view), as in Nemo and Nautilus: click it to unmount
(USB drives and discs are also powered off, so they are safe to remove). Opening one mounts it through UDisks2 (`udisksctl`), the same
service Nemo uses. It goes under `/media/<you>/`, and the desktop asks for your password if the
system requires it. Right-click a mounted drive (in the sidebar, a sidebar shortcut to it, or the Computer view) for
**Unmount**, or **Eject (safe to remove)** for USB drives.
System partitions (EFI, Microsoft reserved, Windows recovery, swap, RAID/LVM members, locked
encrypted volumes, snap images) are never listed. The status bar says *Mounted*, *Unmounted* or
*Plugged in (not mounted)*. Windows only shows volumes that have a drive letter, like Explorer.
macOS isn't covered yet.

**How full is it?** Every drive in the sidebar and in the Computer view has a thin bar under
its name, filled in the theme's accent colour, or its error colour (usually red) above 90 % full.
Point at the drive to see "X free of Y". The Computer view's Size column shows the free space.
Turn the bars off under *View → Drive usage bars* (or *Settings → Window → Sidebar*). The numbers are
measured in the background, so a slow or stuck network share never holds up the window.

| Kind of drive | Where the numbers come from |
|---|---|
| Disks, USB sticks, SMB/NFS/SSHFS mounts, shares opened in Nemo (GVFS) | the drive or share itself, refreshed every 20 s while shown and after file operations |
| rclone mounts (OneDrive, Google Drive, Dropbox…) | the cloud account's quota, which rclone reports for the mount. If a backend has no quota, `rclone about` is asked instead |
| Sync app folders (OneDrive, Dropbox, Google Drive, MEGA apps, on any OS) | `rclone about <remote>:` when `rclone.conf` has a remote for the same service, refreshed every 10 min. With two accounts of one service, the remote's name must appear in the folder's label. **No matching remote = no bar.** The local disk's numbers would be wrong for a cloud folder |
| `/etc/fstab` shares that aren't mounted, SFTP/FTP connections | not measured. Nothing is mounted or connected just for a bar |

- **rclone:** PyExplorer reads your `rclone.conf` to see what each remote really is, so
  `rclone mount onedrive: ~/OneDrive` shows under Cloud with OneDrive's name. It also
  looks through `crypt`, `alias` and `union` remotes. If your rclone config is
  encrypted, it guesses from the remote's name ("gdrive", "onedrive"…).
- **Sync apps** that aren't running are shown greyed out. The tooltip says so.
- **Right-click** a live entry → *Hide from sidebar*, or *Keep a shortcut in* another
  category (so it stays when unplugged). Dragging it into a category does the same.
  Right-click the section → *Show hidden entries again*. A deleted live section can be
  brought back with right-click → *Add live section*.
- **How it notices:** on Linux, the kernel announces every mount and unmount, so mounts show
  up instantly and an idle PyExplorer does no work. GVFS shares and sync apps are checked
  every 2 seconds (each check takes under a millisecond). The checks never touch
  the mounted folders themselves, so a NAS that has gone offline can't freeze anything.

Your existing sidebar is upgraded once: the copy of your drives made on first run is
replaced by the live list. Your own shortcuts stay where they were.

---

← [Git](git.md) · [All pages](README.md) · [Terminal](terminal.md) →
