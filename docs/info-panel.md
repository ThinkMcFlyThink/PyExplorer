# The Info panel

Far more than size and date: what is in a video, a book, a photo, an archive or a program. Alt+P opens it.

<p align="center"><img src="images/info-panel.png" alt="The Info panel showing a video's picture, streams and chapters"></p>

A panel on the right with everything PyExplorer can find out about the selected item.
Alt+P, the toolbar's ⓘ button or *View → Info panel* opens and closes it. Like the
sidebar and terminal, you can drag it to another edge or float it.

| Selected | Shown |
|---|---|
| **Video** | container, duration, bit rate; for every video stream the codec and profile, resolution (720p / 1080p / 4K), aspect ratio, frame rate, bit depth, **HDR10 / HDR10+ / HLG / Dolby Vision**, colour space, scan type; every audio track (codec, channels, sample rate, language, title, default/forced); subtitles; chapters. Picture: a frame from 10% in. |
| **Audio** | tags (artist, album, track, year, genre…), then the same stream details. Picture: the embedded cover. |
| **E-book** (EPUB, MOBI/AZW3) | title, authors, **series and number**, publisher, date, language, ISBN, subjects, DRM, description; **pages** (the print edition's page list when the book has one, otherwise an estimate from the word count), words and reading time. Picture: the cover. |
| **Comic** (CBZ/CBR/CB7) | page count and ComicInfo.xml (series, issue, writer, artist…). Picture: the first page. |
| **PDF** | title, author, dates, producer, PDF version, encryption, forms, page count and **paper size** (A4, Letter…). Picture: the first page. |
| **Image** | size in pixels and megapixels, format, frames of animations, colour mode, DPI, colour profile; with Pillow, the **camera, lens, exposure, aperture, ISO, focal length, date taken and GPS position**; text embedded in PNGs. Picture: the image (with Pillow also AVIF, JPEG 2000 and Photoshop files, which Qt can't read). |
| **Office** (Word, Excel, PowerPoint, OpenDocument) | title, author, last edited by, dates, revision, application, macros warning; pages / words / slides / **sheet names**. Picture: the thumbnail the office app saved. |
| **Archive** (ZIP, TAR, 7z, RAR, ISO…) | files and folders inside, unpacked size, how much it saves, method, solid, encryption, the top-level items. Wheels, JARs, `.deb` and `.rpm` packages also show their name, version and description. |
| **Font** | family, style, version, glyph count, weight, variable-font axes, colour glyphs, embedding rights, designer and licence, and a sample drawn in the font. |
| **Torrent** | name, size, files, pieces, trackers, private flag, info hash and a **magnet link**. |
| **Program** (ELF, .exe/.dll, Mach-O, AppImage, Java class) | CPU, 32/64-bit, program or library, console or windowed, .NET or native, how it is linked. |
| **Text and code** | language, encoding, line endings, lines, words, the first lines in a fixed-width font. CSV: columns, rows and header. JSON: valid or not (and where it breaks). Subtitles: number of cues and length. Files without an extension are checked to see if they are text. |
| **Folder** | what is directly inside (folders, files, hidden), and a *Calculate size* button for the whole tree. |
| **Several items** | how many files and folders, their size, the oldest and newest, a count per type and per extension. |

Every item also gets its full dates, permissions, owner and MIME type. *SHA-256* calculates
a checksum, the copy button puts all the details on the clipboard as text, and clicking a
section's title folds it (remembered, so you can hide e.g. *Chapters* for good).

**It is built to stay out of the way.** While the panel is closed it does nothing at all:
no file is read and none of its code is even loaded. While it is open, the name, size and
date appear at once; the details are read in the background after a short pause, so
holding an arrow key through a folder of videos starts no programs, and moving on cancels
the work for the previous file (external programs are stopped). Results are cached, so
going back to a file is instant. Files that are only in the cloud are not read, so nothing
is downloaded by accident, and network files show the details that can be read cheaply.

Options are in *Settings → Window → Info panel*: pictures and how high they may be, video frames, and how many lines
of text to preview. To add a new kind of file, see the recipe in [Extending it](development.md#extending-it-recipes).

## Programs it can use

All optional, free, and in every Linux distribution, Homebrew, winget and Chocolatey: **FFmpeg** (or MediaInfo) for
video and audio, **7-Zip** for 7z, RAR and ISO archives, **poppler-utils** for PDFs. The Python package `pillow` adds
camera details of photos.

---

← [Terminal](terminal.md) · [All pages](README.md) · [Search](search.md) →
