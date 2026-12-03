# Footnotes plugin for Zim

Implements [zim issue #269](https://github.com/zim-desktop-wiki/zim-desktop-wiki/issues/269)

## Storage: plain markup, no lock-in

Notes live in a "Footnotes" section at the end of the page:

```
Some claim{{id: fnref-1}}^{[[#fn-1|1]]} in the text.

--------------------
==== Footnotes ====
{{id: fn-1}}^{[[#fnref-1|1]]} The note. May continue on
following lines until the next note.
```

Without the plugin the page still reads, edits and exports correctly:
HTML export gives `<sup><a href="#fn-1">1</a></sup>` and back-links.
The section is found by its heading anchor (`footnotes`), so a heading
named "Footnotes" at any level works.

## UI

- **Insert > Footnote** (`Ctrl+Alt+F`): adds a reference at the cursor,
  renumbers all footnotes in order of appearance, opens the balloon.
- **Click a reference**: balloon to edit the note in place (rich text,
  links). Its delete button removes reference and note.
- **Footnotes pane** (bottom by default): all notes of the page, editable.
  Clicking a note's number scrolls the editor to its reference.
- **Edit > Renumber Footnotes**: renumbers after manual edits. Notes
  without reference are kept at the end; references without note get
  an empty one.
- Preference **Hide the footnotes section in the editor** (default on):
  the pane then is the only view on the notes.

Balloon and pane edits go straight to the page, so `Ctrl+Z` in the
editor undoes them too. Inside balloon and pane, zim's shortcuts for
undo/redo and inline formats (bold, italic, mark, strike, code, sub,
superscript) work, including custom key bindings.

## Install

```
git clone <this repo> ~/.local/share/zim/plugins/footnotes
```

The folder must be named `footnotes`. Restart zim, enable "Footnotes"
in Edit > Preferences > Plugins.

Should work with zim >= 0.76.3

## Limitations

- Anchor icons (¶) stay visible next to references and notes. Hiding
  part of a line makes GTK3 abort ("Byte index N is off the end of the
  line"), so only whole lines (the section) are hidden.
- introt suggested the pane be a second view on the same text buffer,
  hiding the inverse part. GTK text tags apply to every view of a
  buffer, so per-view hiding is impossible; the pane is a synced copy.
- Typing right after a reference continues in superscript (zim keeps
  the format at the cursor), except right after inserting one.
- jaap's export template options are not implemented; stock export
  already places the notes at the end with working links.

## Tests

```
ZIM_SRC=/path/to/zim-desktop-wiki ./run_tests.py
```
