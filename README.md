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


either clone this repo and link the plugin file:
```
git clone <this repo> zim-plugin-footnotes
ln -s "$PWD/zim-plugin-footnotes/footnotes.py" ~/.local/share/zim/plugins/
```

or copy `footnotes.py` into `~/.local/share/zim/plugins/`.
Then restart zim, and enable "Footnotes" in Edit > Preferences > Plugins.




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
