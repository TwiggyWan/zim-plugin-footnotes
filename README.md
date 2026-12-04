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
- **Footnotes pane** (bottom by default): all notes of the page,
  read-only. Clicking a note opens its balloon at its first reference;
  clicking its number, or one of its letters, at that reference. Like
  the ToC pane, the pane highlights the note open in the balloon.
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
  at once, then asks whether to convert the other pages using
  footnotes (Convert / Later).
- **Tools > Refresh Footnote Heading Name/Style**: gives every footnotes
  section of the notebook the title and ToC listing set in the
  preferences. Pages not converted also follow on their next save
  after an edit.

Balloon edits go straight to the page, so `Ctrl+Z` in the editor
undoes them too. Inside the balloon, zim's shortcuts for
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

# Contributing

Tests, coverage, formatting and debugging: see
[CONTRIBUTING.md](CONTRIBUTING.md).
