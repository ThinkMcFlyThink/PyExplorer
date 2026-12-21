# Security

A file manager opens whatever arrives: downloads, archives, USB sticks, servers. PyExplorer
assumes any of them may have been made to cause trouble.

- **Names are only names.** A file name, a name inside an archive or one sent by a server
  can never lead a copy, an extraction or a download outside its folder (`../../.bashrc`,
  `/etc/x`, on Windows `a\..\b` or `name:stream`). It is never shown as HTML either: a
  file called `<img src=…>` is shown as those characters.
- **Archives:** links inside archives are not extracted, and absurd headers (a "file name"
  of gigabytes) are refused. Archive passwords reach 7-Zip through its input, not its
  command line, where other users of the computer could read them.
- **Git repositories** can name programs in their own settings, and `git status` runs them. PyExplorer
  reads the settings first and switches those off before it asks for the [branch and the changes](git.md), so
  opening a folder from a stranger runs nothing.
- **Checksum lists:** a name in a list that leads out of its folder isn't looked up unless you say so, and only
  ordinary files are read.
- **The trash of a USB stick** comes from whoever used it before. A note in it that says a file belongs somewhere
  else, or a trash folder that is really a link, isn't followed: things can only go back to the drive they are on.
- **The terminal** follows your folder by typing `cd` into the shell. It doesn't follow a
  folder whose name holds control characters (the shell would read them as keys: Ctrl+U,
  Enter), and it quotes the way your shell reads quotes (bash/zsh, fish, PowerShell,
  cmd). Nothing is typed while a program runs in it. Pastes are marked as pastes when the
  shell asks for that, so a line break in copied text doesn't run anything.
- **The Info panel** reads every file you select, so its readers stop at sensible limits:
  a small ZIP that unpacks to gigabytes, an endless record in an e-book, a font that
  decompresses forever. FFmpeg may read only local files, so a media file can't make it
  contact the internet.
- **Servers:** SFTP server keys and FTPS certificates that no authority vouches for are
  shown to you once, then remembered. If one changes later, PyExplorer refuses to connect.
  Names that would leave their folder are left out of listings. Deleting a link on an SFTP
  server removes the link, never what is in the folder it leads to.
- **Imported settings:** if a settings file would change a program PyExplorer runs (the
  terminal's shell, the external terminal), you're asked first. Say no and everything
  else is imported.
- **The administrator's password** (to change [permissions](permissions.md) of files that aren't yours) is asked for by
  your system, never by PyExplorer, and only the one change is done with it. File names reach that command as data, so
  a file called `x; rm …` is only a file.
- **Your files:** temporary copies (files opened from a server or an archive) go in a
  private folder in your own cache, never the shared `/tmp`. The settings folder is
  readable by you only, and the saved search indexes can't run code. A failed delete never
  changes permissions on anything outside the folder being deleted. A move never deletes
  an original that wasn't copied.

---

← [Settings, shortcuts and gestures](settings.md) · [All pages](README.md) · [Known limitations](limitations.md) →
