# Footnotes plugin for Zim

Implements [zim issue #269](https://github.com/zim-desktop-wiki/zim-desktop-wiki/issues/269)

## Storage: plain markup, no lock-in

Notes live in a "Footnotes" section at the end of the page:

```
Some claim{{id: fnref-1}}^{[[#fn-1|1]]} in the text.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} The note. May continue on
following lines until the next note.
```

Without the plugin the page still reads, edits and exports correctly:
HTML export gives `<sup><a href="#fn-1">1</a></sup>` and back-links.
The section starts at the line with the `footnotes` anchor. It is not a
heading, so the Table of Contents plugin does not list it.

Pages using introt's original layout (a horizontal line, then a heading
"Footnotes") are still read, and converted on the next save after an edit.

A reference right after a link gets an invisible zero width space in
front: zim would otherwise save its anchor inside the link
(`[[Page{{id: fnref-1}}]]`), breaking both.

## UI

- **Insert > Footnote** (`Ctrl+Alt+F`): adds a reference at the cursor,
  renumbers all footnotes in order of appearance, opens the balloon.
- **Click a reference**: balloon to edit the note in place (rich text,
  links). It stays open while you click the toolbar or the page; close
  it with its ✕ button or `Escape`. Its trash button removes reference
  and note.
- **Delete a reference number** in the editor: when the page is saved
  (`Ctrl+S`, autosave, leaving the page) its note is deleted and the
  remaining footnotes are renumbered. Undo takes two `Ctrl+Z` (cleanup,
  then your deletion). A reference cut and pasted before the save keeps
  its note.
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
superscript) work, including custom key bindings. The toolbar format
buttons and the Format menu apply to the balloon or the page, whichever
you clicked into last, and the toolbar shows that one's text style.
Headings and lists are ignored in the balloon.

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
- A reference cut, then pasted after a save, has lost its note: the
  save deleted it (`Ctrl+Z` restores it).
- Renumber on save hooks into zim's internal save handler (zim has no
  pre-save signal); format buttons into `PageView.toggle_format()`.
- jaap's export template options are not implemented; stock export
  already places the notes at the end with working links.

## Tests

```
ZIM_SRC=/path/to/zim-desktop-wiki ./run_tests.py
```
