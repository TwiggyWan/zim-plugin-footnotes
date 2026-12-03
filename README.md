# Footnotes plugin for Zim

Implements [zim issue #269](https://github.com/zim-desktop-wiki/zim-desktop-wiki/issues/269)
Supports Zim >= 0.76.3 .

<!-- markdown-toc start - Don't edit this section. Run M-x markdown-toc-refresh-toc -->
**Table of Contents**

- [Footnotes plugin for Zim](#footnotes-plugin-for-zim)
  - [Storage: plain markup, no lock-in](#storage-plain-markup-no-lock-in)
  - [UI](#ui)
  - [Install](#install)
  - [Limitations](#limitations)
  - [Tests](#tests)

<!-- markdown-toc end -->


# How to Install

Either clone this repo and link the plugin file:
```
git clone <this repo> zim-plugin-footnotes
ln -s "$PWD/zim-plugin-footnotes/footnotes.py" ~/.local/share/zim/plugins/
```

or copy `footnotes.py` into `~/.local/share/zim/plugins/`.

Then restart zim, and enable "Footnotes" in Edit > Preferences > Plugins.

# How to use

TODO: add screenshots

- **Insert > Footnote**: adds a reference at the cursor, renumbers all
  footnotes in order of appearance, opens the balloon. No default
  shortcut; set one in Edit > Preferences > Key bindings.
- **Click a reference**: balloon to edit the note in place (rich text,
  links). It stays open while you click the toolbar or the page; close
  it with its ✕ button or `Escape`. Its trash button removes the note
  and all its references.
- **Cite a note again**: copy its reference number and paste it
  elsewhere. Both show the same number and the note links back to each,
  Wikipedia style (`¹ ᵃ ᵇ`), as soon as you paste.
- **Delete a reference number** in the editor: when the page is saved
  (`Ctrl+S`, autosave, leaving the page) its note is deleted and the
  remaining footnotes are renumbered. Undo takes two `Ctrl+Z` (cleanup,
  then your deletion). A reference cut and pasted before the save keeps
  its note.
- **Footnotes pane** (bottom by default): all notes of the page, editable.
  Clicking a note's number, or one of its letters, scrolls the editor
  to that reference.
- **Edit > Renumber Footnotes**: renumbers after manual edits. Notes
  without reference are kept at the end; references without note get
  an empty one.
- Preference **Hide the footnotes section in the editor** (default on):
  the pane then is the only view on the notes.
- Preference **Title of the footnotes section** (default "Footnotes").
- Preference **List the footnotes section in the Table of Contents**
  (default off): the section starts with a level 2 heading instead of a
  bold title. Like Wikipedia's "Notes", that is one ToC entry, with no
  entry per note. A hidden section keeps its heading visible, so the
  ToC entry leads somewhere.
- Changing title or ToC listing rewrites the section of the open page
  at once; other pages follow on their next save after an edit.

Balloon and pane edits go straight to the page, so `Ctrl+Z` in the
editor undoes them too. Inside balloon and pane, zim's shortcuts for
undo/redo and inline formats (bold, italic, mark, strike, code, sub,
superscript) work, including custom key bindings. The toolbar format
buttons and the Format menu apply to the balloon or the page, whichever
you clicked into last, and the toolbar shows that one's text style.
Headings and lists are ignored in the balloon.


## Limitations

- Anchor icons (¶) stay visible next to references and notes. Hiding
  part of a line makes GTK3 abort ("Byte index N is off the end of the
  line"), so only whole lines (the section) are hidden.
- introt suggested the pane be a second view on the same text buffer,
  hiding the inverse part. GTK text tags apply to every view of a
  buffer, so per-view hiding is impossible; the pane is a synced copy.
- Typing right after a reference continues in superscript (zim keeps
  the format at the cursor), except right after inserting one.
- A reference cut, then pasted after a save, has lost its note: the
  save deleted it (`Ctrl+Z` restores it).
- Renumber on save hooks into zim's internal save handler (zim has no
  pre-save signal); format buttons into `PageView.toggle_format()`.
- jaap's export template options are not implemented; stock export
  already places the notes at the end with working links.

# Run Tests

```
ZIM_SRC=/path/to/zim-desktop-wiki ./run_tests.py
```

## Python environment for debugging

zim needs PyGObject. Building it with pip needs the GTK and cairo
development headers; a virtualenv on the system Python (3.10 or later)
reuses the distribution's `python3-gi` instead:

```
sudo apt install python3-gi gir1.2-gtk-3.0   # Debian/Ubuntu, if missing
pyenv virtualenv --system-site-packages system zim-footnotes
pyenv activate zim-footnotes
pip install ipython
```

In the virtualenv, start scripts with `python`: `./run_tests.py` runs
`/usr/bin/python3`, outside the virtualenv.

`PYTHONBREAKPOINT=IPython.core.debugger.set_trace` makes `breakpoint()`
open IPython's debugger (`ipdb>`, with completion and colors) instead of
plain pdb. `c` continues, `n` next line, `s` step in, `p expr` prints.

## Breakpoint in the plugin, zim in IPython

Run zim from source on a scratch config and notebook, so your installed
zim, its settings and your notebooks stay untouched. Once:

```
mkdir -p /tmp/zim-dev/data/zim/plugins /tmp/zim-dev/notebook
ln -sf "$PWD/footnotes.py" /tmp/zim-dev/data/zim/plugins/
```

Put `breakpoint()` where to stop, e.g. at the top of `insert_footnote()`,
then:

```
XDG_CONFIG_HOME=/tmp/zim-dev/config XDG_DATA_HOME=/tmp/zim-dev/data \
XDG_CACHE_HOME=/tmp/zim-dev/cache \
PYTHONBREAKPOINT=IPython.core.debugger.set_trace ipython

In [1]: %run /path/to/zim-desktop-wiki/zim.py --standalone /tmp/zim-dev/notebook
```

`--standalone` starts a new zim process instead of handing over to a
running zim. The first time, enable "Footnotes" in Edit > Preferences >
Plugins. Trigger the code (Insert > Footnote): zim freezes and the
`ipdb>` prompt shows in the terminal; `c` gives zim back. zim reads
`footnotes.py` once per process: after editing it, quit zim and IPython
and start again.

## Breakpoint in a test

Put `breakpoint()` in a test of `test_footnotes.py`, or in plugin code a
test calls, then:

```
ZIM_SRC=/path/to/zim-desktop-wiki \
PYTHONBREAKPOINT=IPython.core.debugger.set_trace python run_tests.py
```

The run stops at `ipdb>` in that test; `c` goes on with the other tests.
