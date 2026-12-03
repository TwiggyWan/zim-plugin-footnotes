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
#   note       ── anchor "fn-N" + superscript backlink to "#fnref-N" + body
#
# Legacy layout, still read and upgraded on the next write: a horizontal
# line + a heading named "Footnotes" (introt's original proposal).
#
# Callers work with labels ("1", "2", ...) and parse trees; iterators,
# anchors and link tags stay inside this module.

import re

from collections import namedtuple
from contextlib import contextmanager
from enum import Enum

from gi.repository import Gtk

from zim.formats import get_format, heading_to_anchor

from zim.gui.pageview.objectanchors import LineSeparatorAnchor


REF_PREFIX = 'fnref-'
NOTE_PREFIX = 'fn-'
SECTION_ANCHOR = 'footnotes'
SECTION_MARKER = '{{id: footnotes}}**Footnotes**\n'
WIKI = 'wiki'
HIDDEN_TAG = 'zim-footnotes-hidden'
NEW_LABEL = 'new' # placeholder label until renumbering
SEPARATOR = '\u200b' # zero width space, see _separate_anchors()

_REF_ANCHOR_RE = re.compile('^' + REF_PREFIX + r'(\w+)$')
_NOTE_ANCHOR_RE = re.compile('^' + NOTE_PREFIX + r'(\w+)$')
_REF_HREF_RE = re.compile('^#' + NOTE_PREFIX + r'(\w+)$')
_BACKLINK_HREF_RE = re.compile('^#' + REF_PREFIX + r'(\w+)$')


class Section(Enum):
	'''Visibility of the footnotes section in the editor'''
	SHOWN = 1
	HIDDEN = 2


# Offsets, not iters: iters die on every buffer change
_Ref = namedtuple('_Ref', 'label start end anchor')
	# start/end: superscript link; anchor: offset of "fnref" anchor or None
_Note = namedtuple('_Note', 'label start body end')
	# start: line start; body: first body char; end: chunk end (excl. "\n")


def label_from_href(href):
	'''Return the label for a reference link like "#fn-3", else C{None}'''
	match = _REF_HREF_RE.match(href or '')
	return match.group(1) if match else None


def label_from_backlink(href):
	'''Return the label for a note backlink like "#fnref-3", else C{None}'''
	match = _BACKLINK_HREF_RE.match(href or '')
	return match.group(1) if match else None


def ref_anchor(label):
	return REF_PREFIX + label


def note_anchor(label):
	return NOTE_PREFIX + label


def _ref_markup(label):
	return '{{id: %s}}^{[[#%s|%s]]}' % (ref_anchor(label), note_anchor(label), label)


def _ref_link_markup(label):
	return '^{[[#%s|%s]]}' % (note_anchor(label), label)


def _note_markup(label, body):
	head = '{{id: %s}}^{[[#%s|%s]]}' % (note_anchor(label), ref_anchor(label), label)
	return head + (' ' + body if body else '') + '\n'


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

	def __init__(self, buffer):
		self._buffer = buffer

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

		# From a line start to the buffer end: whole lines only
		section_start = self._section_start()
		if section == Section.HIDDEN and section_start is not None:
			buffer.apply_tag(tag, section_start, buffer.get_end_iter())

		self._sync_widgets(tag)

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

	def prune(self):
		'''Repair before saving: drop notes of references the user
		deleted and leftover anchors, renumber, keep anchors savable.

		Unlike L{renumber()} this deletes note text; call it only for
		user edits, never on undo/redo or when opening a page.
		'''
		refs = self._refs()
		referenced = {ref.label for ref in refs}
		used = {ref.anchor for ref in refs}
		strays = [offset for offset, label in self._ref_anchors() if offset not in used]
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

	def renumber(self):
		'''Number footnotes 1..N in order of appearance and sort the notes

		Notes without reference are kept after the others so no text is
		lost; references without note get an empty note.
		@returns: dict mapping old labels to new labels
		'''
		refs = self._refs()
		notes = self._notes()

		# Fast path, runs on every save: already numbered 1..N
		legacy = self._is_legacy()
		expected = [str(i) for i in range(1, len(refs) + 1)]
		if [r.label for r in refs] == expected \
		and [n.label for n in notes] == expected \
		and all(r.anchor is not None for r in refs) \
		and not legacy:
			return {label: label for label in expected}

		current = [(note.label, self._body_text(note)) for note in notes]

		bodies = {}
		for label, body in current:
			bodies.setdefault(label, body)

		# Number refs in order; a duplicated label gets a copy of the body
		mapping = {}
		new_refs = []
		new_notes = []
		for ref in refs:
			label = str(len(new_refs) + 1)
			mapping.setdefault(ref.label, label)
			new_refs.append((ref, label))
			new_notes.append((label, bodies.get(ref.label, '')))

		# Unreferenced notes go last
		referenced = {ref.label for ref in refs}
		for old, body in current:
			if old in referenced:
				continue
			label = str(len(new_notes) + 1)
			mapping.setdefault(old, label)
			new_notes.append((label, body))

		unchanged = all(ref.label == label and ref.anchor is not None for ref, label in new_refs) \
			and current == new_notes \
			and not legacy
		if unchanged:
			return mapping

		# Notes first: they sit after the refs, ref offsets stay valid.
		# Refs last to first for the same reason.
		with self._edit():
			if new_notes:
				self._ensure_section()
			self._write_notes(self._notes(), new_notes) # ensure may shift notes
			for ref, label in reversed(new_refs):
				self._write_ref(ref, label)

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

		if line is not None:
			return line

		return self._legacy_section_line()

	def _legacy_section_line(self):
		'''Line of the last heading with anchor "footnotes", else C{None}'''
		# Text search first: runs on every edit, a per-line scan is slow
		buffer = self._buffer
		iter = buffer.get_end_iter()
		while True:
			match = iter.backward_search(SECTION_ANCHOR, Gtk.TextSearchFlags.CASE_INSENSITIVE, None)
			if match is None:
				return None

			iter = match[0]
			line = iter.get_line()
			level, text = buffer.get_heading(line)
			if text and heading_to_anchor(text) == SECTION_ANCHOR:
				return line

	def _is_legacy(self):
		line = self._section_line()
		return line is not None and self._buffer.get_heading(line)[0] is not None

	def _section_start(self):
		'''Iter at the rule (legacy layout) or marker that opens the section'''
		line = self._section_line()
		if line is None:
			return None

		buffer = self._buffer
		if line > 0:
			prev = buffer.get_iter_at_line(line - 1)
			if isinstance(prev.get_child_anchor(), LineSeparatorAnchor):
				return prev

		return buffer.get_iter_at_line(line)

	def _notes_region_start(self):
		'''Iter at the first line below the section heading'''
		line = self._section_line()
		if line is None:
			return None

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
		'''(offset, label) of "fnref" anchors in the page body'''
		buffer = self._buffer
		anchors = []
		for iter, name in buffer.iter_anchors_for_range(buffer.get_start_iter(), self._body_end()):
			match = _REF_ANCHOR_RE.match(name)
			if match:
				anchors.append((iter.get_offset(), match.group(1)))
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
			refs.append(_Ref(label, lstart.get_offset(), lend.get_offset(), anchor))

		return refs

	def _anchor_before(self, anchors, link_start, label):
		'''Offset of the "fnref" anchor for C{label} on the same line
		just before C{link_start}, else C{None}
		'''
		line_start = link_start.copy()
		line_start.set_line_offset(0)
		lo, hi = line_start.get_offset(), link_start.get_offset()

		candidates = [o for o, name in anchors if lo <= o < hi and name == label]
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
			body = self._skip_backlink(start)

			if i + 1 < len(starts):
				end = buffer.get_iter_at_line(starts[i + 1][0])
				end.backward_char() # exclude the "\n"
			else:
				end = buffer.get_end_iter()
				if end.get_offset() > body.get_offset() and end.starts_line():
					end.backward_char()

			notes.append(_Note(label, start.get_offset(), body.get_offset(), end.get_offset()))

		return notes

	def _skip_backlink(self, line_start):
		'''Iter after anchor, backlink and one space of a note line'''
		buffer = self._buffer
		iter = line_start.copy()
		iter.forward_char() # anchor

		# Only a link back to "#fnref-N"; the body may start with a link
		data = buffer.get_link_data(iter)
		if data and data['href'].startswith('#' + REF_PREFIX):
			tag = buffer.get_link_tag(iter)
			iter = buffer.get_tag_bounds(iter, tag)[1]

		if iter.get_char() == ' ':
			iter.forward_char()

		return iter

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
		if self._is_legacy():
			self._upgrade_section()
			return

		if self.has_section():
			return

		buffer = self._buffer
		end = buffer.get_end_iter()
		text = ''
		if not end.is_start():
			if not end.starts_line():
				text += '\n'
			text += '\n'
		text += SECTION_MARKER
		buffer.insert_parsetree(end, _parse(text))

	def _upgrade_section(self):
		'''Replace legacy rule + heading by the marker line'''
		buffer = self._buffer
		start = self._section_start()
		end = buffer.get_iter_at_line(self._section_line())
		end.forward_line()

		offset = start.get_offset()
		buffer.delete(start, end)
		self._insert_markup(offset, SECTION_MARKER)

	def _write_notes(self, notes, new_notes):
		'''Replace all note chunks with C{new_notes}, keep the preamble'''
		buffer = self._buffer
		text = ''.join(_note_markup(label, body) for label, body in new_notes)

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
		for offset, label in self._ref_anchors():
			if offset == 0:
				continue
			if buffer.get_link_tag(buffer.get_iter_at_offset(offset - 1)) is not None:
				offsets.append(offset)

		for offset in reversed(offsets):
			self._insert_markup(offset, SEPARATOR)

	def _drop_empty_section(self):
		'''Remove rule and heading when no notes remain below them'''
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

	def _write_ref(self, ref, label):
		'''Rewrite link and anchor of C{ref} as C{label}'''
		if ref.label != label or ref.anchor is None:
			self._delete(ref.start, ref.end)
			self._insert_markup(ref.start, _ref_link_markup(label))

		if ref.anchor is None:
			self._insert_markup(ref.start, '{{id: %s}}' % ref_anchor(label))
			return

		if ref.label == label:
			return

		self._delete(ref.anchor, ref.anchor + 1)
		self._insert_markup(ref.anchor, '{{id: %s}}' % ref_anchor(label))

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
