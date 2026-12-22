# Network places and servers

**SMB/Samba** (a NAS such as TrueNAS, Synology or QNAP, Windows PCs), **SFTP**, **FTP** and **FTPS**. Copying, dragging,
search and the filter work as in any other folder.

<p align="center"><img src="images/connect.png" alt="Saving a network location" width="460"></p>

SMB needs the Python package `smbprotocol`, and SFTP needs `paramiko`. They are loaded at the first connection, so they
take no memory until then.

PyExplorer talks SMB 2/3 itself, so nothing has to be mounted first and it works the
same on Linux, Windows and macOS.

- **Quick:** type `smb://nas.local/` (or the NAS's IP address) in the address bar.
  You are asked for your NAS username and password, and its shares appear as folders.
  `\\nas\media` typed Windows-style also works, even on Linux.
- **Saved:** click **Connect…**, choose `smb`, enter the host, user and (optionally) a
  share as the start folder, e.g. `/media`. It's added to the sidebar's Network category.
- **Already mounted shares:** shares you opened in Nemo/Nautilus (GVFS), mounted SMB/NFS
  shares and those in `/etc/fstab` appear by themselves in the sidebar's **Network**
  section and under **Computer**. Opening an `/etc/fstab` share that isn't mounted mounts it automatically, if its
  fstab line has the `user` option. Otherwise PyExplorer tells you how to allow that.

## Remembered logins

Tick **Remember this login** in the password box (it's ticked by default) and you
won't be asked again: next time PyExplorer logs in by itself. This works for SMB,
SFTP and FTP.

- Passwords go into your **system keyring**: GNOME Keyring or KWallet on Linux, Credential Manager on Windows, Keychain on macOS.
  This needs the `keyring` package (`pip install -r requirements.txt`). Without it,
  they go into `credentials.json`, a file only your user account can read. The password
  box says which one is in use.
- A login is saved only once the server has **accepted** it, so a typo is never remembered.
- If the password changes on the NAS, you are simply asked again, and the new one is saved.
- **Forget** a login on *Settings → Network* (also *Tools → Saved network logins…*), or
  right-click the server in the sidebar → *Forget saved login*.
- Older versions kept "remembered" passwords as plain text in `connections.json`.
  They are moved into the keyring automatically the first time this version starts.

## Opening files on a share (no downloading first)

Double-clicking a video on your NAS starts mpv (or whatever your default app is)
straight away. The app streams the file and can seek, just like from Nemo. PyExplorer
picks the best way to hand it over:

1. **A real path**, if the share is mounted: by Nemo (GVFS), by `/etc/fstab`, or by
   PyExplorer itself, which mounts it the same way Nemo does (`gio mount`). Works with
   every app, and keeps working after PyExplorer closes. On Windows: `\\server\share\…`.
2. **A private stream address** (`http://127.0.0.1:…/<random>/file.mkv`) for apps that
   accept web addresses (mpv, VLC, Celluloid, browsers…). Also used for SFTP/FTP files.
   Only your own computer can reach it, and it stops when PyExplorer closes.
3. **Download a copy first**, only if neither is possible (or if you choose it in
   *Settings → Network*).

On Linux, right-click a file → **Open With ▸** lists every installed app for that file
type (your default first), like Nemo.

Tips for a NAS (TrueNAS and others):
- Log in with a user that has **SMB access** enabled (not `root`).
- "Access denied" inside a share comes from the permissions set on the NAS
  (on TrueNAS: Datasets → your dataset → Permissions). The file manager can't override it.
- Names such as `nas.local` need mDNS (on by default on most desktops). Otherwise use the IP address.

---

← [Send to](send-to.md) · [All pages](README.md) · [Cloud files](cloud-files.md) →
