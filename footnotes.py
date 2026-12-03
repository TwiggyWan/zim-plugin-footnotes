# Footnotes plugin for zim, see https://github.com/zim-desktop-wiki/zim-desktop-wiki/issues/269
#
# Storage (introt): notes live in a plain "Footnotes" section at the end
# of the page, linked with anchors, so pages stay valid zim markup and
# export without this plugin. See the Model region for the format.
#
# UI (jaap): references render as a small superscript number; clicking
# one opens a balloon to edit the note; a side pane shows all notes.
# The section itself can be hidden from the editor, the pane then acts
# as the view on it, and its backlinks scroll the editor to the text.
#
#   ┌──────────── PageView (editor) ────────────┐
#   │ claim¶¹ ...                               │◀── restyle(): optionally
#   │   └─ click ─▶ NotePopover (one note)      │    hide the section
#   ├──────────── FootnotesPane ────────────────┤
#   │ ¹ note text   ── click "¹" ─▶ scroll up   │
#   └───────────────────────────────────────────┘
#              │ edits        ▲ reload on change
#              ▼              │
#        FootnoteModel ── page TextBuffer (single source of truth)
#
# Regions, each independent of the ones after it:
#
#   Model    ── FootnoteModel: footnote markup on the page TextBuffer
#   Widgets  ── MirrorView, NotePopover, FootnotesPane; know no markup
#   Plugin   ── FootnotesPlugin, and the extension wiring model to widgets

import re

from collections import namedtuple
from contextlib import contextmanager
from enum import Enum

from gi.repository import GLib, GObject, Gtk, Gdk

from zim.actions import action
from zim.formats import get_format
from zim.plugins import PluginClass

from zim.gui.pageview import PageViewExtension
from zim.gui.pageview.textbuffer import TextBuffer
from zim.gui.pageview.textview import TextView
from zim.gui.widgets import BOTTOM_PANE, PANE_POSITIONS, WindowSidePaneWidget, ScrolledWindow, StatusPage


#region Model

# Footnote model: domain operations on a zim TextBuffer.
#
# Footnotes are stored as plain zim markup so a page stays readable,
# editable and exportable without this plugin (no data lock-in):
#
#   Some claim{{id: fnref-1}}^{[[#fn-1|1]]} in the text.
#
#   {{id: footnotes}}**Footnotes**
#   {{id: fn-1}}^{[[#fnref-1|1]]} The note body, may continue
#   on following lines until the next note.
#
#   page body  ── ref: anchor "fnref-N" + superscript link to "#fn-N"
#   section    ── line starting with anchor "footnotes"; not a heading,
#                 so the Table of Contents plugin ignores it
#   header     ── configurable title, bold as above, or listed in the
#                 Table of Contents: anchor alone on a line, then a level 2
#                 heading (zim drops headings holding an anchor on save):
#
#                   {{id: footnotes}}
#                   ===== Footnotes =====
#   note       ── anchor "fn-N" + superscript backlink to "#fnref-N" + body
#
# A note cited more than once, Wikipedia style: every citation shows the
# same number, the k-th has anchor "fnref-N-k", and the note head links
# back to each citation with a letter:
#
#   claim{{id: fnref-1}}^{[[#fn-1|1]]} ... again{{id: fnref-1-2}}^{[[#fn-1|1]]}
#   {{id: fn-1}}^{1 [[#fnref-1|a]] [[#fnref-1-2|b]]} The note body
#
# Callers work with labels ("1", "2", ...) and parse trees; iterators,
# anchors and link tags stay inside this region.

REF_PREFIX = 'fnref-'
NOTE_PREFIX = 'fn-'
SECTION_ANCHOR = 'footnotes'
DEFAULT_TITLE = _('Footnotes') # T: default title of the footnotes section
HEADING_MARKS = '=====' # zim level 2 heading
WIKI = 'wiki'
HIDDEN_TAG = 'zim-footnotes-hidden'
NEW_LABEL = 'new' # placeholder label until renumbering
SEPARATOR = '\u200b' # zero width space, see _separate_anchors()
SUP_TAG = 'style-sup' # zim's superscript text tag

# "fnref-3" or "fnref-3-2": label "3", optional citation index
_REF_ANCHOR_RE = re.compile('^' + REF_PREFIX + r'(\w+)(?:-\d+)?$')
_NOTE_ANCHOR_RE = re.compile('^' + NOTE_PREFIX + r'(\w+)$')
_REF_HREF_RE = re.compile('^#' + NOTE_PREFIX + r'(\w+)$')
_BACKLINK_HREF_RE = re.compile('^#' + REF_PREFIX + r'(\w+)(?:-\d+)?$')


class Section(Enum):
	'''Visibility of the footnotes section in the editor'''
	SHOWN = 1
	HIDDEN = 2


class Toc(Enum):
	'''Whether the section header is a heading in the Table of Contents'''
	UNLISTED = 1
	LISTED = 2


# Offsets, not iters: iters die on every buffer change
_Ref = namedtuple('_Ref', 'label start end anchor name')
	# start/end: superscript link; anchor: offset of "fnref" anchor or None;
	# name: that anchor's name, e.g. "fnref-3-2"
_Note = namedtuple('_Note', 'label start body end backlinks')
	# start: line start; body: first body char; end: chunk end (excl. "\n");
	# backlinks: hrefs in the head, e.g. ("#fnref-3", "#fnref-3-2")
_Anchor = namedtuple('_Anchor', 'offset label name')


def label_from_href(href):
	'''Return the label for a reference link like "#fn-3", else C{None}'''
	match = _REF_HREF_RE.match(href or '')
	return match.group(1) if match else None


def label_from_backlink(href):
	'''Return the label for a note backlink like "#fnref-3" or
	"#fnref-3-2", else C{None}
	'''
	match = _BACKLINK_HREF_RE.match(href or '')
	return match.group(1) if match else None


def ref_anchor(label, index=1):
	'''Anchor of the C{index}-th citation of C{label}: "fnref-3", "fnref-3-2"'''
	if index == 1:
		return REF_PREFIX + label
	return '%s%s-%d' % (REF_PREFIX, label, index)


def note_anchor(label):
	return NOTE_PREFIX + label


def _ref_markup(label):
	return '{{id: %s}}^{[[#%s|%s]]}' % (ref_anchor(label), note_anchor(label), label)


def _ref_link_markup(label):
	return '^{[[#%s|%s]]}' % (note_anchor(label), label)


def _backlink_text(index):
	'''Wikipedia style letter for the C{index}-th citation: a, b, ... z, aa'''
	text = ''
	while index > 0:
		index, rest = divmod(index - 1, 26)
		text = chr(ord('a') + rest) + text
	return text


def _backlinks(label, cites):
	'''Hrefs of the note head for C{cites} citations; one at least'''
	return tuple('#' + ref_anchor(label, i) for i in range(1, max(cites, 1) + 1))


def _note_markup(label, body, backlinks):
	'''Note line; the head is "¹" for one citation, "¹ ᵃ ᵇ" for more'''
	if len(backlinks) == 1:
		head = '^{[[%s|%s]]}' % (backlinks[0], label)
	else:
		links = ' '.join('[[%s|%s]]' % (href, _backlink_text(i)) for i, href in enumerate(backlinks, 1))
		head = '^{%s %s}' % (label, links)

	return '{{id: %s}}' % note_anchor(label) + head + (' ' + body if body else '') + '\n'


def _header_markup(title, toc):
	'''Section header: bold title, or anchor line + heading for the ToC'''
	if toc == Toc.LISTED:
		return '{{id: %s}}\n%s %s %s\n' % (SECTION_ANCHOR, HEADING_MARKS, title, HEADING_MARKS)
	return '{{id: %s}}**%s**\n' % (SECTION_ANCHOR, title)


def _parse(text):
	return get_format(WIKI).Parser().parse(text)


def _dump(tree):
	if tree is None:
		return ''
	return ''.join(get_format(WIKI).Dumper().dump(tree))


class FootnoteModel(object):
	'''Footnote operations on one zim C{TextBuffer}

	Every mutating method runs as a single user action, so one undo
	reverts it completely.
	'''

	def __init__(self, buffer, title=DEFAULT_TITLE, toc=Toc.UNLISTED):
		self._buffer = buffer
		self._title = title
		self._toc = toc

	def set_header(self, title, toc):
		'''Title and L{Toc} listing for headers written from now on, see
		L{update_header()}
		'''
		self._title = title
		self._toc = toc

	@property
	def buffer(self):
		return self._buffer

	#region Queries

	def labels(self):
		'''Labels of references in order of appearance'''
		return [ref.label for ref in self._refs()]

	def note_labels(self):
		'''Labels of notes in the section in order'''
		return [note.label for note in self._notes()]

	def has_section(self):
		return self._section_line() is not None

	def in_section(self, iter):
		start = self._section_start()
		return start is not None and iter.compare(start) >= 0

	def in_hidden_section(self, iter):
		'''Like L{in_section()} but cheap when the section is not hidden;
		meant for checks on every cursor move
		'''
		tag = self._buffer.get_tag_table().lookup(HIDDEN_TAG)
		if tag is None:
			return False

		probe = iter.copy()
		if probe.is_end():
			probe.backward_char()
		if not probe.has_tag(tag):
			return False

		return self.in_section(iter)

	def label_at(self, iter):
		'''Label of the reference link at C{iter}, else C{None}'''
		data = self._buffer.get_link_data(iter)
		return label_from_href(data['href']) if data else None

	def ref_bounds(self, label, near=None):
		'''(start, end) iters of the reference link for C{label},
		closest to C{near}, else C{None}
		'''
		refs = [r for r in self._refs() if r.label == label]
		if not refs:
			return None

		if near is not None:
			offset = near.get_offset()
			refs.sort(key=lambda r: abs(r.start - offset))

		buffer = self._buffer
		return buffer.get_iter_at_offset(refs[0].start), buffer.get_iter_at_offset(refs[0].end)

	def citation_bounds(self, backlink):
		'''(start, end) iters of the citation a note backlink like
		"#fnref-3-2" points to, else C{None}. Falls back to the first
		citation of the label while anchors are not renumbered yet.
		'''
		buffer = self._buffer
		for ref in self._refs():
			if ref.name is not None and '#' + ref.name == backlink:
				return buffer.get_iter_at_offset(ref.start), buffer.get_iter_at_offset(ref.end)

		label = label_from_backlink(backlink)
		return self.ref_bounds(label) if label is not None else None

	def has_refs(self, start, end):
		'''Whether a reference link starts between iters C{start} and C{end}'''
		return any(label_from_href(href) for s, e, href in self._iter_links(start, end))

	def body_tree(self, label):
		'''Parse tree of the note body for C{label}, else C{None}'''
		text = self.body_text(label)
		return _parse(text) if text is not None else None

	def body_text(self, label):
		'''Wiki text of the note body for C{label}, else C{None}'''
		for note in self._notes():
			if note.label == label:
				return self._body_text(note)
		return None

	def notes_tree(self):
		'''Parse tree of everything below the section heading'''
		text = self.notes_text()
		return _parse(text) if text is not None else None

	def notes_text(self):
		'''Wiki text of everything below the section heading'''
		start = self._notes_region_start()
		if start is None:
			return None

		end = self._buffer.get_end_iter()
		return _dump(self._buffer.get_parsetree((start, end)))

	def restyle(self, section):
		'''Hide the footnotes section when C{section} is L{Section.HIDDEN}

		Uses a plain TextTag: zim neither saves nor undoes tags without
		a "zim_tag" attribute, so the page source is never affected.

		Only whole lines are hidden. GTK3 aborts ("Byte index N is off the
		end of the line") on lines that are partly invisible, so anchor
		icons next to references stay visible.
		'''
		buffer = self._buffer
		tag = buffer.get_tag_table().lookup(HIDDEN_TAG)
		if tag is None:
			tag = buffer.create_tag(HIDDEN_TAG, invisible=True)

		start, end = buffer.get_bounds()
		buffer.remove_tag(tag, start, end)

		# Offsets: applying a tag invalidates iters
		for start, end in self._hidden_ranges(section):
			buffer.apply_tag(tag, buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(end))

		self._sync_widgets(tag)

	def _hidden_ranges(self, section):
		'''(start, end) offsets to hide, from line starts to line starts or
		the buffer end: whole lines only.

		Bold header: the section, when hidden. ToC heading: the anchor
		line always; the notes when hidden; never the heading, so the
		ToC entry leads somewhere.
		'''
		line = self._section_line()
		if line is None:
			return []

		buffer = self._buffer
		start = buffer.get_iter_at_line(line).get_offset()
		end = buffer.get_end_iter().get_offset()
		if self._heading_line(line) is None:
			return [(start, end)] if section == Section.HIDDEN else []

		ranges = [(start, buffer.get_iter_at_line(line + 1).get_offset())]
		if section == Section.HIDDEN:
			ranges.append((self._notes_region_start().get_offset(), end))
		return ranges

	def unstyle(self):
		'''Undo L{restyle()}'''
		buffer = self._buffer
		tag = buffer.get_tag_table().lookup(HIDDEN_TAG)
		if tag is None:
			return

		start, end = buffer.get_bounds()
		buffer.remove_tag(tag, start, end)
		self._sync_widgets(tag)

	def _sync_widgets(self, tag):
		'''Embedded widgets (e.g. the horizontal rule) ignore the invisible
		tag: hide those whose anchor is hidden, show the others
		'''
		for iter, anchor in self._buffer.list_objectanchors():
			visible = not iter.has_tag(tag)
			for widget in anchor.get_widgets():
				widget.set_visible(visible)

	def visible_end(self):
		'''Last iter before the hidden section, else C{None}'''
		start = self._section_start()
		if start is None or start.is_start():
			return None

		start.backward_char()
		return start

	#endregion

	#region Mutations

	def insert(self, iter):
		'''Insert a new footnote at C{iter}

		Adds the reference, an empty note and renumbers all footnotes in
		order of appearance.
		@returns: the label of the new footnote, or C{None} when C{iter}
		lies inside the footnotes section
		'''
		if self.in_section(iter):
			return None

		# The new ref has no note yet; renumber() creates an empty one
		with self._edit():
			self._insert_markup(iter.get_offset(), _ref_markup(NEW_LABEL))
			mapping = self.renumber()
			self._separate_anchors()

		return mapping.get(NEW_LABEL)

	def delete(self, label):
		'''Remove all references to C{label} and its note, then renumber'''
		with self._edit():
			# Notes first: they sit after the refs, ref offsets stay valid
			for note in reversed(self._notes()):
				if note.label != label:
					continue
				self._delete_lines(note.start, note.end)

			for ref in reversed(self._refs()):
				if ref.label != label:
					continue
				self._delete(ref.start, ref.end)
				if ref.anchor is not None:
					self._delete(ref.anchor, ref.anchor + 1)

			self.renumber()
			self._drop_empty_section()

	def set_body(self, label, tree):
		'''Replace the body of the note for C{label} with C{tree}'''
		text = _dump(tree).rstrip('\n')
		for note in self._notes():
			if note.label != label:
				continue
			if self._body_text(note) == text:
				return

			# Keep one space between backlink and body
			buffer = self._buffer
			if text and buffer.get_iter_at_offset(note.body - 1).get_char() != ' ':
				text = ' ' + text

			with self._edit():
				self._delete(note.body, note.end)
				if text:
					self._insert_markup(note.body, text)
			return

	def set_notes_tree(self, tree):
		'''Replace everything below the section heading with C{tree}'''
		start = self._notes_region_start()
		if start is None:
			return

		text = _dump(tree)
		if text and not text.endswith('\n'):
			text += '\n'
		if text == self.notes_text():
			return

		buffer = self._buffer
		with self._edit():
			offset = start.get_offset()
			buffer.delete(start, buffer.get_end_iter())
			if text:
				self._insert_markup(offset, text)

	def update_header(self):
		'''Rewrite the section header to the title and ToC listing of
		L{set_header()}; does nothing if it matches
		'''
		if self._header_ok():
			return

		with self._edit():
			self._update_header()

	def prune(self):
		'''Repair before saving: drop notes of references the user
		deleted and leftover anchors, renumber, keep anchors savable.

		Unlike L{renumber()} this deletes note text; call it only for
		user edits, never on undo/redo or when opening a page.
		'''
		refs = self._refs()
		referenced = {ref.label for ref in refs}
		used = {ref.anchor for ref in refs}
		strays = [a.offset for a in self._ref_anchors() if a.offset not in used]
		orphans = [note for note in self._notes() if note.label not in referenced]

		# Notes sit after the anchors: delete them first, both last to first
		with self._edit():
			for note in reversed(orphans):
				self._delete_lines(note.start, note.end)
			for offset in reversed(strays):
				self._delete(offset, offset + 1)
			self.renumber()
			self._separate_anchors()
			if orphans or strays:
				self._drop_empty_section()
			if not self._header_ok():
				self._update_header()

	def renumber(self):
		'''Number footnotes 1..N in order of appearance and sort the notes

		Notes without reference are kept after the others so no text is
		lost; references without note get an empty note.
		@returns: dict mapping old labels to new labels
		'''
		refs = self._refs()
		notes = self._notes()

		# Number notes by their first citation; a repeated label (e.g. a
		# copy-pasted reference) cites the same note again
		mapping = {}
		cites = {}
		new_refs = [] # (ref, label, citation index)
		for ref in refs:
			label = mapping.setdefault(ref.label, str(len(mapping) + 1))
			cites[label] = cites.get(label, 0) + 1
			new_refs.append((ref, label, cites[label]))

		refs_ok = all(ref.label == label and ref.name == ref_anchor(label, index) for ref, label, index in new_refs)

		# Fast path, runs on every save: numbers, anchors, backlinks in order
		expected = [(label, _backlinks(label, cites[label])) for label in mapping.values()]
		if refs_ok and [(n.label, n.backlinks) for n in notes] == expected:
			return mapping

		current = [(note.label, self._body_text(note), note.backlinks) for note in notes]

		bodies = {}
		for label, body, backlinks in current:
			bodies.setdefault(label, body)

		new_notes = [(new, bodies.get(old, ''), _backlinks(new, cites[new])) for old, new in mapping.items()]

		# Unreferenced notes go last
		referenced = set(mapping)
		for old, body, backlinks in current:
			if old in referenced:
				continue
			label = str(len(new_notes) + 1)
			mapping.setdefault(old, label)
			new_notes.append((label, body, _backlinks(label, 0)))

		if refs_ok and current == new_notes:
			return mapping

		# Notes first: they sit after the refs, ref offsets stay valid.
		# Refs last to first for the same reason.
		with self._edit():
			if new_notes:
				self._ensure_section()
			self._write_notes(notes, new_notes)
			for ref, label, index in reversed(new_refs):
				self._write_ref(ref, label, index)

		return mapping

	#endregion

	#region Scanning

	def _section_line(self):
		'''Line of the section marker, else C{None}'''
		buffer = self._buffer
		line = None
		for iter, name in buffer.iter_anchors_for_range(*buffer.get_bounds()):
			if name == SECTION_ANCHOR and iter.starts_line():
				line = iter.get_line() # last one wins
		return line

	def _section_start(self):
		'''Iter at the marker line that opens the section'''
		line = self._section_line()
		if line is None:
			return None

		return self._buffer.get_iter_at_line(line)

	def _heading_line(self, line):
		'''Line of the ToC heading under section anchor line C{line}, or
		C{None} for a bold header on C{line} itself
		'''
		buffer = self._buffer
		iter = buffer.get_iter_at_line(line)
		iter.forward_char() # anchor
		if not iter.ends_line() or line + 1 >= buffer.get_line_count():
			return None

		level, text = buffer.get_heading(line + 1)
		return line + 1 if level is not None else None

	def _header_ok(self):
		'''Whether the section header, if any, matches L{set_header()}'''
		start = self._section_start()
		if start is None:
			return True

		tree = self._buffer.get_parsetree((start, self._notes_region_start()))
		return _dump(tree) == _header_markup(self._title, self._toc)

	def _notes_region_start(self):
		'''Iter at the first line below the section header'''
		line = self._section_line()
		if line is None:
			return None

		heading = self._heading_line(line)
		if heading is not None:
			line = heading

		iter = self._buffer.get_iter_at_line(line)
		if not iter.forward_line():
			return self._buffer.get_end_iter()
		return iter

	def _body_end(self):
		start = self._section_start()
		return start if start is not None else self._buffer.get_end_iter()

	def _iter_links(self, start, end):
		'''Yield (start, end, href) for each link starting in range'''
		buffer = self._buffer
		iter = start.copy()
		while iter.compare(end) < 0:
			tag = buffer.get_link_tag(iter)
			if tag is not None and iter.begins_tag(tag):
				lstart, lend = buffer.get_tag_bounds(iter, tag)
				yield lstart, lend, buffer.get_link_data(iter)['href']

			if not iter.forward_to_tag_toggle(None):
				break

	def _ref_anchors(self):
		'''L{_Anchor}s of "fnref" anchors in the page body'''
		buffer = self._buffer
		anchors = []
		for iter, name in buffer.iter_anchors_for_range(buffer.get_start_iter(), self._body_end()):
			match = _REF_ANCHOR_RE.match(name)
			if match:
				anchors.append(_Anchor(iter.get_offset(), match.group(1), name))
		return anchors

	def _refs(self):
		'''References in the page body, in order'''
		buffer = self._buffer
		start = buffer.get_start_iter()
		end = self._body_end()
		anchors = self._ref_anchors()

		refs = []
		for lstart, lend, href in self._iter_links(start, end):
			label = label_from_href(href)
			if label is None:
				continue
			anchor = self._anchor_before(anchors, lstart, label)
			offset, name = (anchor.offset, anchor.name) if anchor else (None, None)
			refs.append(_Ref(label, lstart.get_offset(), lend.get_offset(), offset, name))

		return refs

	def _anchor_before(self, anchors, link_start, label):
		'''The "fnref" L{_Anchor} for C{label} on the same line just
		before C{link_start}, else C{None}
		'''
		line_start = link_start.copy()
		line_start.set_line_offset(0)
		lo, hi = line_start.get_offset(), link_start.get_offset()

		candidates = [a for a in anchors if lo <= a.offset < hi and a.label == label]
		return candidates[-1] if candidates else None

	def _notes(self):
		'''Notes in the section, in order. A note runs from its anchor
		line up to the next note line or the end of the buffer.
		'''
		region = self._notes_region_start()
		if region is None:
			return []

		buffer = self._buffer
		starts = [] # (line, label)
		for line in range(region.get_line(), buffer.get_line_count()):
			iter = buffer.get_iter_at_line(line)
			data = buffer.get_anchor_data(iter)
			match = _NOTE_ANCHOR_RE.match(data['name']) if data else None
			if match:
				starts.append((line, match.group(1)))

		notes = []
		for i, (line, label) in enumerate(starts):
			start = buffer.get_iter_at_line(line)
			body, backlinks = self._skip_head(start)

			if i + 1 < len(starts):
				end = buffer.get_iter_at_line(starts[i + 1][0])
				end.backward_char() # exclude the "\n"
			else:
				end = buffer.get_end_iter()
				if end.get_offset() > body.get_offset() and end.starts_line():
					end.backward_char()

			notes.append(_Note(label, start.get_offset(), body.get_offset(), end.get_offset(), backlinks))

		return notes

	def _skip_head(self, line_start):
		'''(iter after anchor, head and one space of a note line, backlink
		hrefs of the head). The head is the superscript right after the
		anchor, "¹" or "¹ ᵃ ᵇ"; without backlinks in it, it is body text.
		'''
		buffer = self._buffer
		iter = line_start.copy()
		iter.forward_char() # anchor

		end = iter.copy()
		sup = buffer.get_tag_table().lookup(SUP_TAG)
		if sup is not None and iter.has_tag(sup):
			end.forward_to_tag_toggle(sup)

		links = self._iter_links(iter, end)
		backlinks = tuple(href for s, e, href in links if label_from_backlink(href) is not None)
		if backlinks:
			iter = end

		if iter.get_char() == ' ':
			iter.forward_char()

		return iter, backlinks

	def _body_text(self, note):
		buffer = self._buffer
		start = buffer.get_iter_at_offset(note.body)
		end = buffer.get_iter_at_offset(note.end)
		if start.compare(end) >= 0:
			return ''
		return _dump(buffer.get_parsetree((start, end))).rstrip('\n')

	#endregion

	#region Writing

	@contextmanager
	def _edit(self):
		'''One undo step that leaves the text style at the cursor alone
		(insert_parsetree() moves the cursor, which resets that style)
		'''
		buffer = self._buffer
		editmode = buffer.get_editmode()
		with buffer.user_action:
			yield
		buffer.set_editmode(editmode)

	def _ensure_section(self):
		if self.has_section():
			return

		buffer = self._buffer
		end = buffer.get_end_iter()
		text = ''
		if not end.is_start():
			if not end.starts_line():
				text += '\n'
			text += '\n'
		text += _header_markup(self._title, self._toc)
		buffer.insert_parsetree(end, _parse(text))

	def _update_header(self):
		'''Replace the section header lines by the configured header'''
		start = self._section_start()
		if start is None:
			return

		offset = start.get_offset()
		self._buffer.delete(start, self._notes_region_start())
		self._insert_markup(offset, _header_markup(self._title, self._toc))

	def _write_notes(self, notes, new_notes):
		'''Replace all note chunks with C{new_notes}, keep the preamble'''
		buffer = self._buffer
		text = ''.join(_note_markup(label, body, backlinks) for label, body, backlinks in new_notes)

		if notes:
			start = buffer.get_iter_at_offset(notes[0].start)
		else:
			start = buffer.get_end_iter()
			if not start.starts_line():
				text = '\n' + text

		offset = start.get_offset()
		buffer.delete(start, buffer.get_end_iter())
		if text:
			buffer.insert_parsetree(buffer.get_iter_at_offset(offset), _parse(text))

	def _separate_anchors(self):
		'''Put a zero width space between a link and a reference anchor
		right behind it. zim saves such an anchor inside the link, e.g.
		"[[Page{{id: fnref-1}}]]", which breaks the link and the footnote
		on reload.
		'''
		buffer = self._buffer
		offsets = []
		for offset, label, name in self._ref_anchors():
			if offset == 0:
				continue
			if buffer.get_link_tag(buffer.get_iter_at_offset(offset - 1)) is not None:
				offsets.append(offset)

		for offset in reversed(offsets):
			self._insert_markup(offset, SEPARATOR)

	def _drop_empty_section(self):
		'''Remove the marker line when no notes remain below it'''
		if self._refs() or (self.notes_text() or '').strip():
			return

		start = self._section_start()
		if start is None:
			return

		# Also take the blank line that _ensure_section() added
		prev = start.copy()
		if prev.backward_char() and prev.starts_line() and not prev.is_start():
			start = prev

		self._buffer.delete(start, self._buffer.get_end_iter())

	def _write_ref(self, ref, label, index):
		'''Rewrite link and anchor of C{ref} as the C{index}-th citation
		of C{label}
		'''
		name = ref_anchor(label, index)
		if ref.label != label or ref.anchor is None:
			self._delete(ref.start, ref.end)
			self._insert_markup(ref.start, _ref_link_markup(label))

		if ref.anchor is None:
			self._insert_markup(ref.start, '{{id: %s}}' % name)
			return

		if ref.name == name:
			return

		self._delete(ref.anchor, ref.anchor + 1)
		self._insert_markup(ref.anchor, '{{id: %s}}' % name)

	def _insert_markup(self, offset, text):
		'''Insert wiki C{text} at C{offset}, ignoring formatting at the
		cursor (a raw insert would inherit e.g. bold from the cursor)
		'''
		buffer = self._buffer
		buffer.insert_parsetree(buffer.get_iter_at_offset(offset), _parse(text))

	def _delete(self, start, end):
		buffer = self._buffer
		buffer.delete(buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(end))

	def _delete_lines(self, start, end):
		'''Delete from C{start} through the newline after C{end}'''
		buffer = self._buffer
		iter = buffer.get_iter_at_offset(end)
		if not iter.is_end():
			iter.forward_char()
		buffer.delete(buffer.get_iter_at_offset(start), iter)

	#endregion

#endregion


#region Widgets

# Footnote widgets: a balloon to edit one note next to its reference and
# a side pane showing all notes of the page.
#
# Both embed a MirrorView: a zim TextView on a private TextBuffer that
# holds a copy of part of the page. The extension writes user edits back
# to the page and reloads the copy when the page changes elsewhere:
#
#   page TextBuffer ──load()──▶ MirrorView ──"edited"──▶ extension ──▶ page
#
# Widgets know nothing about footnote markup; they get parse trees and
# anchor names from the extension.

POPOVER_WIDTH = 420
POPOVER_HEIGHT = 120
PLACEHOLDER = 'placeholder'
CLOSE_ICON = 'window-close-symbolic'
DELETE_ICON = 'user-trash-symbolic' # not a cross: that reads as "close"
NOTES = 'notes'

# zim editor actions whose shortcuts the copies honor, see _editor_action()
ACCEL_PREFIX = '<Actions>/'
UNDO = 'undo'
REDO = ('redo', 'redo_alt1')
FORMAT_PREFIX = 'apply_format_'
INLINE_FORMATS = ('strong', 'emphasis', 'mark', 'strike', 'code', 'sub', 'sup')
SHORTCUT_MODS = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK


def _editor_action(event):
	'''Name of the zim editor action bound to key C{event}, else C{None}

	zim binds e.g. Ctrl+B and Ctrl+Z to the editor widget only, so they
	do nothing in other text views. Reading the AccelMap keeps custom
	key bindings working.
	'''
	mods = event.state & Gtk.accelerator_get_default_mod_mask()
	if not mods & SHORTCUT_MODS:
		return None

	keyval = Gdk.keyval_to_lower(event.keyval)
	found = []

	def visit(data, path, key, key_mods, changed):
		if key == keyval and key_mods == mods and path.startswith(ACCEL_PREFIX):
			found.append(path.rsplit('/', 1)[-1])

	Gtk.AccelMap.foreach(None, visit)
	return found[0] if found else None


class MirrorView(TextView):
	'''Editable copy of part of a page

	@signal: C{edited ()}: emitted after each user action on the copy
	@signal: C{undo ()}, C{redo ()}: the user asked to undo / redo; the
	page holds the history, the copy has none of its own
	@signal: C{textstyle-changed (styles)}: text style at the cursor
	changed, list of style names like the editor's signal
	'''

	__gsignals__ = {
		'edited': (GObject.SignalFlags.RUN_LAST, None, ()),
		'undo': (GObject.SignalFlags.RUN_LAST, None, ()),
		'redo': (GObject.SignalFlags.RUN_LAST, None, ()),
		'textstyle-changed': (GObject.SignalFlags.RUN_LAST, None, (object,)),
	}

	def __init__(self, pageview):
		TextView.__init__(self, preferences=pageview.preferences)
		self._pageview = pageview
		self.set_editable(not pageview.readonly)

	def load(self, tree):
		'''Replace the content with C{tree}, keeping the cursor offset'''
		offset = self.get_buffer().get_insert_iter().get_offset()

		pageview = self._pageview
		buffer = TextBuffer(pageview.notebook, pageview.page, parsetree=tree)
		buffer.connect('end-user-action', lambda b: self.emit('edited'))
		buffer.connect('textstyle-changed', lambda b, styles: self.emit('textstyle-changed', styles))
		self.set_buffer(buffer)

		offset = min(offset, buffer.get_char_count())
		buffer.place_cursor(buffer.get_iter_at_offset(offset))

	def get_tree(self):
		return self.get_buffer().get_parsetree()

	def do_key_press_event(self, event):
		action = _editor_action(event)
		if action == UNDO:
			self.emit('undo')
			return True

		if action in REDO:
			self.emit('redo')
			return True

		style = action[len(FORMAT_PREFIX):] if action and action.startswith(FORMAT_PREFIX) else None
		if style in INLINE_FORMATS:
			self.toggle_format(style)
			return True

		return TextView.do_key_press_event(self, event)

	def toggle_format(self, style):
		'''Toggle inline C{style} like the editor does; headings and
		lists do not fit in a note and are ignored
		'''
		if style not in INLINE_FORMATS or not self.get_editable():
			return

		autoselect = self._pageview.preferences['autoselect']
		self.get_buffer().toggle_format_tag_by_name_interactive(style, autoselect=autoselect)

	def get_styles(self):
		'''Style names at the cursor, as for C{textstyle-changed}'''
		return self.get_buffer().get_format_tags_by_name()

	def scroll_to_anchor(self, name):
		buffer = self.get_buffer()
		iter = buffer.find_anchor(name)
		if iter is None:
			return

		# A mark, not an iter: right after load() lines have no height yet
		buffer.place_cursor(iter)
		self.scroll_to_mark(buffer.get_insert(), 0.0, True, 0.0, 0.0)


def _icon_button(icon, tooltip):
	button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
	button.set_relief(Gtk.ReliefStyle.NONE)
	button.set_tooltip_text(tooltip)
	return button


class NotePopover(Gtk.Popover):
	'''Balloon to view and edit one note next to its reference

	Not modal: stays open while the toolbar or the page is clicked;
	closes with its close button or Escape only.

	@signal: C{delete-note ()}: the user asked to delete the footnote
	@signal: C{close-note ()}: the user asked to close the balloon
	'''

	__gsignals__ = {
		'delete-note': (GObject.SignalFlags.RUN_LAST, None, ()),
		'close-note': (GObject.SignalFlags.RUN_LAST, None, ()),
	}

	def __init__(self, pageview, label):
		Gtk.Popover.__init__(self)
		self.label = label
		self.set_relative_to(pageview.textview)
		self.set_position(Gtk.PositionType.BOTTOM)
		self.set_modal(False) # modal closes on any outside click, e.g. toolbar

		vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
		vbox.set_border_width(6)
		self.add(vbox)

		# Header: "Footnote N" ... [trash] [x]
		header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
		title = Gtk.Label(_('Footnote %s') % label) # T: title of the note popover
		header.pack_start(title, False, False, 0)

		self._close_button = _icon_button(CLOSE_ICON, _('Close')) # T: tooltip
		self._close_button.connect('clicked', lambda b: self.emit('close-note'))
		header.pack_end(self._close_button, False, False, 0)

		self._delete_button = None
		if not pageview.readonly:
			self._delete_button = _icon_button(DELETE_ICON, _('Delete footnote')) # T: tooltip
			self._delete_button.connect('clicked', lambda b: self.emit('delete-note'))
			header.pack_end(self._delete_button, False, False, 0)

		vbox.pack_start(header, False, False, 0)
		self.connect('key-press-event', self._on_key_press)

		self.view = MirrorView(pageview)
		window = ScrolledWindow(self.view)
		window.set_size_request(POPOVER_WIDTH, POPOVER_HEIGHT)
		vbox.pack_start(window, True, True, 0)
		vbox.show_all()

	def _on_key_press(self, popover, event):
		if event.keyval != Gdk.KEY_Escape:
			return False

		self.emit('close-note')
		return True

	def point_to(self, iter):
		'''Point the balloon at C{iter} in the page view'''
		textview = self.get_relative_to()
		location = textview.get_iter_location(iter)
		x, y = textview.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, location.x, location.y)

		rect = Gdk.Rectangle()
		rect.x, rect.y, rect.width, rect.height = x, y, max(location.width, 1), location.height
		self.set_pointing_to(rect)

	def focus_end(self):
		'''Put the cursor at the end of the note, ready to type'''
		buffer = self.view.get_buffer()
		buffer.place_cursor(buffer.get_end_iter())
		self.view.grab_focus()


class FootnotesPane(Gtk.Stack, WindowSidePaneWidget):
	'''Side pane widget showing all notes of the page'''

	title = _('Footnotes') # T: side pane title

	def __init__(self, pageview):
		GObject.GObject.__init__(self)
		self.view = MirrorView(pageview)

		placeholder = StatusPage(None, _('No footnotes')) # T: placeholder in side pane
		placeholder.show_all()
		self.add_named(placeholder, PLACEHOLDER)

		window = ScrolledWindow(self.view)
		window.show_all()
		self.add_named(window, NOTES)

		self.set_visible_child_name(PLACEHOLDER)

	def load(self, tree):
		'''Show C{tree}, or the placeholder when C{None}'''
		if tree is None:
			self.set_visible_child_name(PLACEHOLDER)
			return

		self.view.load(tree)
		self.set_visible_child_name(NOTES)

#endregion


#region Plugin

PANE_PREF = 'pane'
HIDE_PREF = 'hide_section'
TITLE_PREF = 'title'
TOC_PREF = 'toc'
_UNSYNCED = object() # copy never loaded, differs from any text or None


class FootnotesPlugin(PluginClass):

	plugin_info = {
		'name': _('Footnotes'), # T: plugin name
		'description': _('''\
Insert footnotes in a page. Notes are kept as plain text in a
"Footnotes" section at the end of the page, so pages remain readable
and exportable without this plugin. Click a footnote number to edit
the note; a side pane lists all notes of the page.
'''), # T: plugin description
		'author': '',
	}

	plugin_preferences = (
		# key, type, label, default
		(PANE_PREF, 'choice', _('Position in the window'), BOTTOM_PANE, PANE_POSITIONS),
			# T: option for plugin preferences
		(HIDE_PREF, 'bool', _('Hide the footnotes section in the editor'), True),
			# T: option for plugin preferences
		(TITLE_PREF, 'string', _('Title of the footnotes section'), DEFAULT_TITLE),
			# T: option for plugin preferences
		(TOC_PREF, 'bool', _('List the footnotes section in the Table of Contents'), False),
			# T: option for plugin preferences
	)


class FootnotesPageViewExtension(PageViewExtension):

	def __init__(self, plugin, pageview):
		PageViewExtension.__init__(self, plugin, pageview)
		self._model = None
		self._buffer_handlers = ()
		self._refresh_id = None
		self._guard_id = None
		self._pane_text = _UNSYNCED
		self._popover = None
		self._popover_text = None
		self._balloon_active = False # last focus: balloon (True) or page
		self._save_hook = None
		self._inserts = [] # (interactive, start offset) of running tree inserts

		self.pane = FootnotesPane(pageview)
		self.connectto(self.pane.view, 'edited', self.on_pane_edited)
		self.connectto(self.pane.view, 'link-clicked', self.on_note_link_clicked)
		self.connectto(self.pane.view, 'undo', lambda v: self.undo())
		self.connectto(self.pane.view, 'redo', lambda v: self.redo())
		self.add_sidepane_widget(self.pane, PANE_PREF)

		self.connectto(pageview, 'textbuffer-changed', self.on_textbuffer_changed)
		self.connectto(pageview, 'activate-link', self.on_activate_link)
		self.connectto(pageview, 'readonly-changed', self.on_readonly_changed)
		self.connectto(pageview.textview, 'focus-in-event', self.on_editor_focus)
		self.connectto(plugin.preferences, 'changed', self.on_preferences_changed)

		if pageview.page is not None:
			self._attach(pageview.textview.get_buffer())

		self._hook_save()

		# Toolbar and Format menu call pageview.toggle_format(), which only
		# knows the editor: route it to the balloon while that is open
		self._editor_toggle_format = pageview.toggle_format
		pageview.toggle_format = self._toggle_format

	def teardown(self):
		if self.pageview.__dict__.get('toggle_format') == self._toggle_format:
			del self.pageview.toggle_format # back to the class method
		self._unhook_save()
		model = self._model
		self._detach()
		if model is not None:
			model.unstyle()

	#region Actions

	# No default key: users bind one in Preferences > Key bindings
	@action(_('_Footnote'), menuhints='insert') # T: menu item
	def insert_footnote(self):
		model = self._model
		if model is None:
			return

		buffer = model.buffer
		label = model.insert(buffer.get_insert_iter())
		if label is None:
			return # cursor inside the footnotes section

		# Continue typing after the reference, in plain text (not in
		# superscript), and write the note in the balloon
		start, end = model.ref_bounds(label, near=buffer.get_insert_iter())
		buffer.place_cursor(end)
		buffer.set_editmode([])
		self._refresh()
		self.show_note(label)

	@action(_('Renumber Footnotes'), menuhints='edit') # T: menu item
	def renumber_footnotes(self):
		if self._model is not None:
			self._model.renumber()

	def undo(self):
		'''Undo from the balloon or pane: copies have no history, their
		edits went to the page. Keeps the editor cursor where it was.
		'''
		if self._model is None:
			return

		buffer = self._model.buffer
		with buffer.tmp_cursor():
			buffer.undostack.undo()
		self._refresh()

	def redo(self):
		if self._model is None:
			return

		buffer = self._model.buffer
		with buffer.tmp_cursor():
			buffer.undostack.redo()
		self._refresh()

	#endregion

	#region Buffer tracking

	def _attach(self, buffer):
		self._detach()
		title, toc = self._header()
		self._model = FootnoteModel(buffer, title, toc)
		self._buffer_handlers = (
			buffer.connect('changed', lambda b: self._schedule_refresh()),
			buffer.connect_after('mark-set', self.on_mark_set),
			buffer.connect('begin-insert-tree', self.on_begin_insert_tree),
			buffer.connect_after('end-insert-tree', self.on_end_insert_tree),
		)
		self._inserts = []
		self._pane_text = _UNSYNCED
		self._refresh()

	def _detach(self):
		self.close_note()

		for source in (self._refresh_id, self._guard_id):
			if source is not None:
				GLib.source_remove(source)
		self._refresh_id = None
		self._guard_id = None

		if self._model is not None:
			for handler in self._buffer_handlers:
				self._model.buffer.disconnect(handler)
		self._buffer_handlers = ()
		self._model = None

	def on_begin_insert_tree(self, buffer, interactive):
		self._inserts.append((interactive, buffer.get_insert_iter().get_offset()))

	def on_end_insert_tree(self, buffer):
		'''A pasted reference cites its note again: renumber right away,
		inside the paste's undo step, so the note gets its new backlink.

		Runs after the undo stack recorded the paste (both connect after,
		the undo stack first). Skips nested inserts, e.g. renumber's own,
		and undo/redo replays.
		'''
		if not self._inserts:
			return

		interactive, start = self._inserts.pop()
		if not interactive or self._inserts or buffer.undostack.block_count > 0:
			return

		model = self._model
		if model is None or not model.has_refs(buffer.get_iter_at_offset(start), buffer.get_insert_iter()):
			return

		model.renumber()

	def _schedule_refresh(self):
		# Coalesce bursts of changes (e.g. paste, undo) into one refresh
		if self._refresh_id is None:
			self._refresh_id = GLib.idle_add(self._on_idle_refresh)

	def _on_idle_refresh(self):
		self._refresh_id = None
		self._refresh()
		return False

	def _hook_save(self):
		'''Repair footnotes right before zim saves the page

		zim has no pre-save signal, and its background autosave reads the
		page before emitting "store-page". All save paths (Ctrl+S,
		autosave, focus out, page change) first ask the SavePageHandler
		for the page: wrap that callback.
		'''
		handler = getattr(self.pageview, '_save_page_handler', None)
		if handler is None:
			return # unknown zim version: no repair on save

		original = handler.get_page_cb

		def get_page():
			self._repair()
			return original()

		handler.get_page_cb = get_page
		self._save_hook = (handler, original)

	def _unhook_save(self):
		if self._save_hook is None:
			return

		handler, original = self._save_hook
		handler.get_page_cb = original
		self._save_hook = None

	def _repair(self):
		'''On save: drop notes of deleted references, renumber. Not while
		editing, so a reference that is cut and pasted keeps its note.
		'''
		model = self._model
		page = self.pageview.page
		if model is None or page is None or not page.modified or self.pageview.readonly:
			return

		# Undone state (zim has no "replaying" flag): repairing would redo
		# what the user just undid and trap Ctrl+Z in a loop
		if model.buffer.undostack.undo_count > 0:
			return

		model.prune()

	def _refresh(self):
		'''Restyle the page and reload pane and balloon if needed'''
		if self._model is None:
			return

		self._model.restyle(self._section_mode())
		self._sync_pane()
		self._sync_popover()

	def _section_mode(self):
		return Section.HIDDEN if self.plugin.preferences[HIDE_PREF] else Section.SHOWN

	def on_textbuffer_changed(self, pageview, old, new):
		self._attach(new)

	def _header(self):
		'''(title, L{Toc}) from the preferences; blank title: the default'''
		preferences = self.plugin.preferences
		title = (preferences[TITLE_PREF] or '').strip() or DEFAULT_TITLE
		toc = Toc.LISTED if preferences[TOC_PREF] else Toc.UNLISTED
		return title, toc

	def on_preferences_changed(self, preferences):
		# Header title and ToC listing: the open page follows at once, other
		# pages on their next save
		model = self._model
		if model is None:
			return

		model.set_header(*self._header())
		if not self.pageview.readonly:
			model.update_header()
		model.restyle(self._section_mode())

		# Pane and balloon on idle, like after edits: reloading the pane
		# before GTK handled a balloon edit hangs in GTK
		self._schedule_refresh()

	def on_readonly_changed(self, pageview, readonly):
		self.pane.view.set_editable(not readonly)

	def on_mark_set(self, buffer, iter, mark):
		# Idle: our own edits move the cursor temporarily, check after
		if mark != buffer.get_insert() or self._guard_id is not None:
			return
		self._guard_id = GLib.idle_add(self._on_idle_guard)

	def _on_idle_guard(self):
		'''Keep the cursor out of the hidden section (e.g. after Ctrl+End)
		so typed text does not vanish into it
		'''
		self._guard_id = None
		model = self._model
		if model is None or self._section_mode() != Section.HIDDEN:
			return False

		buffer = model.buffer
		if buffer.get_has_selection():
			return False # e.g. select all

		if not model.in_hidden_section(buffer.get_insert_iter()):
			return False

		end = model.visible_end()
		if end is not None:
			buffer.place_cursor(end)
		return False

	#endregion

	#region Pane

	def _sync_pane(self):
		text = self._model.notes_text()
		if text == self._pane_text:
			return

		self._pane_text = text
		self.pane.load(self._model.notes_tree())

	def on_pane_edited(self, view):
		if self._model is None:
			return

		self._model.set_notes_tree(view.get_tree())
		self._pane_text = self._model.notes_text() # no reload of own edit

	def on_note_link_clicked(self, view, link):
		'''Backlinks jump to their citation, other links open as usual'''
		href = link['href'] if isinstance(link, dict) else link
		if label_from_backlink(href) is None:
			self.pageview.activate_link(link)
			return

		self.goto_ref(href)

	def goto_ref(self, backlink):
		'''Scroll the editor to the citation C{backlink} points to'''
		bounds = self._model.citation_bounds(backlink) if self._model else None
		if bounds is None:
			return

		self.close_note()
		self._model.buffer.place_cursor(bounds[1])
		self.pageview.scroll_cursor_on_screen()
		self.pageview.textview.grab_focus()

	#endregion

	#region Balloon

	def on_activate_link(self, pageview, link, hints):
		'''Clicking a reference opens its note instead of jumping'''
		label = label_from_href(link)
		if label is None or self._model is None:
			return None # not ours, let zim handle it

		self.show_note(label)
		return True

	def show_note(self, label):
		'''Open the balloon for C{label} at the reference nearest the cursor'''
		model = self._model
		bounds = model.ref_bounds(label, near=model.buffer.get_insert_iter())
		if bounds is None:
			return

		self.close_note()
		popover = NotePopover(self.pageview, label)
		popover.view.connect('edited', self.on_popover_edited)
		popover.view.connect('link-clicked', self.on_note_link_clicked)
		popover.view.connect('undo', lambda v: self.undo())
		popover.view.connect('redo', lambda v: self.redo())
		popover.view.connect('textstyle-changed', self.on_balloon_style)
		popover.view.connect('focus-in-event', self.on_balloon_focus)
		popover.connect('delete-note', self.on_delete_note)
		popover.connect('close-note', self.on_close_note)
		popover.connect('closed', self.on_popover_closed)

		self._popover = popover
		self._popover_text = model.body_text(label)
		popover.view.load(model.body_tree(label))
		self._balloon_active = True
		self.pageview.emit('textstyle-changed', popover.view.get_styles()) # toolbar state

		if self.pageview.textview.get_realized(): # not in headless tests
			popover.point_to(bounds[0])
			popover.popup()
		popover.focus_end()
		self.pane.view.scroll_to_anchor(note_anchor(label))

	def close_note(self):
		popover = self._popover
		if popover is None:
			return

		# Forget it now: "closed" only fires for a popover that was mapped
		self._popover = None
		self._popover_text = None
		self._balloon_active = False
		popover.popdown()
		GLib.idle_add(popover.destroy)

		# Toolbar state back to the editor's style at its cursor
		if self._model is not None:
			self.pageview.emit('textstyle-changed', self._model.buffer.get_format_tags_by_name())

	def _toggle_format(self, name):
		'''Replaces pageview.toggle_format() while the extension lives:
		formats go to the balloon or the page, whichever had focus last
		'''
		popover = self._popover
		if popover is None or not self._balloon_active:
			self._editor_toggle_format(name)
			return

		popover.view.toggle_format(name)
		popover.view.grab_focus() # a toolbar click may have taken it

	def on_editor_focus(self, textview, event):
		# Balloon stays open; toolbar now shows and formats the page
		if self._popover is not None and self._model is not None:
			self._balloon_active = False
			self.pageview.emit('textstyle-changed', self._model.buffer.get_format_tags_by_name())
		return False

	def on_balloon_focus(self, view, event):
		self._balloon_active = True
		self.pageview.emit('textstyle-changed', view.get_styles())
		return False

	def on_balloon_style(self, view, styles):
		if self._balloon_active:
			self.pageview.emit('textstyle-changed', styles)

	def on_close_note(self, popover):
		self.close_note()
		self.pageview.textview.grab_focus()

	def _sync_popover(self):
		popover = self._popover
		if popover is None:
			return

		text = self._model.body_text(popover.label)
		if text is None:
			self.close_note() # note was deleted
			return

		if text == self._popover_text:
			return

		self._popover_text = text
		popover.view.load(self._model.body_tree(popover.label))

	def on_popover_edited(self, view):
		popover = self._popover
		if popover is None or self._model is None:
			return

		self._model.set_body(popover.label, view.get_tree())
		self._popover_text = self._model.body_text(popover.label)

	def on_delete_note(self, popover):
		label = popover.label
		self.close_note()
		if self._model is not None:
			self._model.delete(label)

	def on_popover_closed(self, popover):
		# Dismissed by the user (click outside, Escape)
		if popover is not self._popover:
			return

		self.close_note()
		self.pageview.textview.grab_focus()

	#endregion

#endregion
