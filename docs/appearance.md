# Appearance: themes, fonts and the toolbar

<p align="center"><img src="images/themes.png" alt="Six of the 50 themes: Dracula, Nord, Catppuccin Mocha, GitHub Light, Solarized Light and Rosé Pine Dawn"></p>

## Themes

*Settings → Appearance → Themes* (or *View → Theme → Browse themes…*) shows every theme as a small picture of PyExplorer in it:

<p align="center"><img src="images/theme-gallery.png" alt="The Themes page of Settings: a small picture of PyExplorer in every theme"></p>

Click one to use it; a line is drawn around the one in use. Type a name in the box, or show only the dark or the light
ones. On the keyboard, the arrow keys go from one to the next and Enter uses it.

*View → Theme* and the drop-down above the pictures have them as a list. There is **System** (your desktop's own look)
plus 50 colour themes in *Dark* and *Light* groups. Most are modelled on popular VS Code
themes: Dark Modern, Dark+, One Dark Pro, Dracula, Monokai (+ Pro), GitHub (Dark, Dimmed,
Light), Tokyo Night (Night, Storm, Light), Catppuccin (Mocha, Macchiato, Frappé, Latte),
Night Owl (+ Light), Gruvbox, Ayu (Dark, Mirage, Light), Material (Ocean, Palenight),
Cobalt2, Shades of Purple, SynthWave '84, Rosé Pine (+ Moon, Dawn), Everforest, Kanagawa,
Horizon, Andromeda, Poimandres, Moonlight, Panda, Oceanic Next, Vitesse, Nord, Solarized,
Quiet Light, One Light, Light Modern…

**Light by day, dark by night:** *Settings → Appearance → Light and dark* has a theme for each, and changes over when your
system does. It is off until you switch it on, and picking a theme by hand switches it off again.

**Fonts:** *Settings → Appearance → Fonts* has an **Interface font** picker listing every font installed
on your computer, each shown in its own typeface. It changes the font of the whole
interface: menus, sidebar, tabs, file views, dialogs and status bar. The terminal has its
own font (*Settings → Window → Terminal*), which lists only monospace fonts, since a terminal needs
equal-width letters. *Font size* applies to both, unless the terminal has a size of its own. "System default" follows your desktop's
font settings.

Every theme is drawn the same way, VS Code style:
- the sidebar, toolbar and tab strip share one colour; the current tab, address bar and
  file list share another, so the open folder reads as one sheet;
- areas are separated by 1-pixel lines (splitters included), and the current tab of the
  active panel gets an accent line along its top;
- every text field, drop-down, number box and button in a row has the same height, worked
  out from the font, so rows line up at any font size; column titles line up with their
  column's text (sizes on the right);
- the title bar follows the theme's light or dark mode (Windows 11, macOS, GNOME/KDE);
- the terminal uses the theme's own 16 colours, background and text - each can be swapped for
  one of your own in *Settings → Window → Terminal → Colours* (click a swatch; right-click it, or *Use
  the theme's colours*, to go back), and the rest keep following the theme;
- scroll bars are a quiet grey, or, with *Settings → Appearance → Scroll bars → In the theme's colour* (which also sets
  their width), the soft accent of buttons that are on (like Show hidden files), made just as easy to spot.

Each theme is a dozen key colours in `ui/themes.py`. The rest (borders, hover, row striping,
inputs, scroll bars, terminal colours) is derived by the same rules for every theme. Those
rules also check WCAG contrast: text must be readable and lines and selections visible. A
colour that falls short is nudged just enough to pass, so every theme keeps its character.

**Icons:** toolbar, menu and button icons are PyExplorer's own **line icons**, drawn in the
theme's colours, so they look the same on Linux, Windows and macOS and stay readable even when
your desktop's icon set is meant for the opposite light/dark mode. They are drawn as vectors,
so they stay sharp at any size and screen scaling (125 %, 150 %, 200 %…). Checkable commands
show a check mark in menus, so you always see whether they are on. *Settings → Appearance →
Icons → Toolbar and menu icons* can switch to your desktop's icon theme instead.

Icons that come from your desktop (drives, the Computer view, file types, and the toolbar
with your desktop's icon theme) follow the desktop's light or dark mode, not PyExplorer's
theme. A one-colour ("symbolic") icon that would be hard to see, such as KDE's dark grey
icons or Windows 11's black glyphs on a dark theme, is drawn in the theme's text colour
instead. Colourful icons are left exactly as they are.

## The toolbar

*New ▾* (folder, empty file, tab) · cut, copy, paste, rename, move to trash · *Sort ▾* and the
five view modes as one switch · hidden files · sidebar, split view, terminal · Bulk rename,
History, Transfers, Activity · a search box (type a name, press Enter: a Search tab for this folder) ·
Connect to server · Settings. Every button's tooltip says its shortcut. Buttons that toggle
something are tinted while it is on.

**Make it yours:** right-click the toolbar for *Labels* (icons only, icons and labels, labels
under icons, or icons with labels on the menu buttons), *Icon size*, and *Customize toolbar…*,
which opens *Settings → Window → Toolbar*: add any command (there are about 70), remove, reorder (drag,
or *Move up/down*), add separators or a flexible space, or *Reset*. Changes show at once.

---

← [Cloud files](cloud-files.md) · [All pages](README.md) · [Settings, shortcuts and gestures](settings.md) →
