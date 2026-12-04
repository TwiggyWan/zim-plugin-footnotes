# Footnotes plugin for zim, see https://github.com/zim-desktop-wiki/zim-desktop-wiki/issues/269
#
# Storage (introt): notes live in a plain "Footnotes" section at the end
# of the page, linked with anchors, so pages stay valid zim markup and
# export without this plugin. See the Model region for the format.
#
# UI (jaap): references render as a small superscript number; clicking
# one opens a balloon to edit the note; a read-only side pane shows all
# notes, clicking one opens its balloon. The section itself can be
# hidden from the editor, the pane then is the view on it.
#
#   ┌──────────── PageView (editor) ────────────┐
#   │ claim¶¹ ...                               │◀── restyle(): optionally
#   │   └─ click ─▶ NotePopover (one note)      │    hide the section
#   ├──────────── FootnotesPane ────────────────┤
#   │ ¹ note text   ── click ─▶ NotePopover     │
#   └───────────────────────────────────────────┘
#              │ edits        ▲ reload on change
#              ▼              │
#        FootnoteModel ── page TextBuffer (single source of truth)
#
# Regions, each independent of the ones after it:
#
#   Model    ── FootnoteModel: footnote markup on the page TextBuffer
#   Notebook ── section header conversion over all pages
#   Widgets  ── MirrorView, NotePopover, ConvertDialog, FootnotesPane;
#               know no markup
#   Plugin   ── FootnotesPlugin, and the extension wiring model to widgets

import re
import string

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
from zim.gui.widgets import (
    BOTTOM_PANE,
    PANE_POSITIONS,
    WindowSidePaneWidget,
    ScrolledWindow,
    StatusPage,
    QuestionDialog,
)

# region Model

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
# Callers work with labels ("1", "2", ...), hrefs, parse trees and editor
# iters; offsets, anchor markup and link tags stay inside this region.

REF_PREFIX = "fnref-"
NOTE_PREFIX = "fn-"
SECTION_ANCHOR = "footnotes"
DEFAULT_TITLE = _("Footnotes")  # T: default title of the footnotes section
HEADING_MARKS = "====="  # zim level 2 heading
WIKI = "wiki"
HIDDEN_TAG = "zim-footnotes-hidden"
NEW_LABEL = "new"  # placeholder label until renumbering
SEPARATOR = "​"  # zero width space, see _separate_anchors()
SUP_TAG = "style-sup"  # zim's superscript text tag
ANCHOR_LINK = "#"  # zim link to an anchor on the same page
HEAD_GAP = " "  # between a note head and its body

# "fnref-3" or "fnref-3-2": label "3", optional citation index
_REF_NAME = REF_PREFIX + r"(\w+)(?:-\d+)?$"
_NOTE_NAME = NOTE_PREFIX + r"(\w+)$"
_REF_ANCHOR_RE = re.compile("^" + _REF_NAME)
_NOTE_ANCHOR_RE = re.compile("^" + _NOTE_NAME)
_REF_HREF_RE = re.compile("^" + ANCHOR_LINK + _NOTE_NAME)
_BACKLINK_HREF_RE = re.compile("^" + ANCHOR_LINK + _REF_NAME)


class Section(Enum):
    """Visibility of the footnotes section in the editor"""

    SHOWN = 1
    HIDDEN = 2


class Toc(Enum):
    """Whether the section header is a heading in the Table of Contents"""

    UNLISTED = 1
    LISTED = 2


Header = namedtuple("Header", "title toc")  # section header: title, L{Toc}
DEFAULT_HEADER = Header(DEFAULT_TITLE, Toc.UNLISTED)

# Offsets, not iters: iters die on every buffer change
_Ref = namedtuple("_Ref", "label start end anchor_offset anchor_name")
# start/end: superscript link; anchor_*: its "fnref" anchor, or None
_Note = namedtuple("_Note", "label start body end backlinks")
# start: line start; body: first body char; end: chunk end (excl. "\n");
# backlinks: hrefs in the head, e.g. ("#fnref-3", "#fnref-3-2")
_Anchor = namedtuple("_Anchor", "offset label name")


def label_from_href(href):
    """Label of a reference link like "#fn-3", else C{None}"""
    return _match_label(_REF_HREF_RE, href)


def label_from_backlink(href):
    """Label of a note backlink like "#fnref-3" or "#fnref-3-2", else C{None}"""
    return _match_label(_BACKLINK_HREF_RE, href)


def label_from_note_anchor(name):
    """Label of a note anchor like "fn-3", else C{None}"""
    return _match_label(_NOTE_ANCHOR_RE, name)


def note_anchor(label):
    return NOTE_PREFIX + label


def _match_label(regex, text):
    """Label captured by C{regex} in C{text}, else C{None}"""
    match = regex.match(text or "")
    return match.group(1) if match else None


def _ref_anchor(label, index=1):
    '''Anchor of the C{index}-th citation of C{label}: "fnref-3", "fnref-3-2"'''
    if index == 1:
        return REF_PREFIX + label
    return "%s%s-%d" % (REF_PREFIX, label, index)


def _href(name):
    return ANCHOR_LINK + name


def _anchor_markup(name):
    return "{{id: %s}}" % name


def _link_markup(href, text):
    return "[[%s|%s]]" % (href, text)


def _sup_markup(text):
    return "^{%s}" % text


def _ref_link_markup(label):
    return _sup_markup(_link_markup(_href(note_anchor(label)), label))


def _backlinks(label, cites):
    """Hrefs of the note head for C{cites} citations; one at least"""
    return tuple(_href(_ref_anchor(label, i)) for i in range(1, max(cites, 1) + 1))


def _header_markup(header):
    """Section header: bold title, or anchor line + heading for the ToC"""
    anchor = _anchor_markup(SECTION_ANCHOR)
    if header.toc == Toc.LISTED:
        return "%s\n%s %s %s\n" % (anchor, HEADING_MARKS, header.title, HEADING_MARKS)
    return "%s**%s**\n" % (anchor, header.title)


def _parse(text):
    """Parse tree of wiki C{text}; C{None} for C{None}"""
    return get_format(WIKI).Parser().parse(text) if text is not None else None


def _dump(tree):
    """Wiki text of C{tree}; "" for C{None}"""
    if tree is None:
        return ""
    return "".join(get_format(WIKI).Dumper().dump(tree))


class FootnoteModel(object):
    """Footnote operations on one zim C{TextBuffer}

    Every mutating method runs as a single user action, so one undo
    reverts it completely.
    """

    def __init__(self, buffer, header=DEFAULT_HEADER):
        self._buffer = buffer
        self._header = header

    def set_header(self, header):
        """L{Header} for headers written from now on, see L{update_header()}"""
        self._header = header

    @property
    def buffer(self):
        """The page buffer, for editor state (cursor, undo, styles) only"""
        return self._buffer

    # region Queries

    def labels(self):
        """Labels of references in order of appearance"""
        return [ref.label for ref in self._refs()]

    def note_labels(self):
        """Labels of notes in the section in order"""
        return [note.label for note in self._notes()]

    def in_hidden_section(self, iter):
        """Whether C{iter} is in the hidden section; cheap when the section
        is not hidden, meant for checks on every cursor move
        """
        tag = self._hidden_tag()
        if tag is None:
            return False

        # The end iter has no tags: test the last char
        probe = iter.copy()
        if probe.is_end():
            probe.backward_char()
        if not probe.has_tag(tag):
            return False

        return self._in_section(iter)

    def label_at(self, iter):
        """Label of the reference link at C{iter}, else C{None}"""
        data = self._buffer.get_link_data(iter)
        return label_from_href(data["href"]) if data else None

    def ref_bounds(self, label, near=None):
        """(start, end) iters of the reference link for C{label},
        closest to C{near}, else C{None}
        """
        refs = [r for r in self._refs() if r.label == label]
        if not refs:
            return None

        ref = refs[0]
        if near is not None:
            offset = near.get_offset()
            ref = min(refs, key=lambda r: abs(r.start - offset))
        return self._iters(ref.start, ref.end)

    def citation_bounds(self, backlink):
        """(start, end) iters of the citation a note backlink like
        "#fnref-3-2" points to, else C{None}. Falls back to the first
        citation of the label while anchors are not renumbered yet.
        """
        for ref in self._refs():
            if ref.anchor_name is not None and _href(ref.anchor_name) == backlink:
                return self._iters(ref.start, ref.end)

        label = label_from_backlink(backlink)
        return self.ref_bounds(label) if label is not None else None

    def has_refs(self, start, end):
        """Whether a reference link starts between iters C{start} and C{end}"""
        return any(label_from_href(href) for s, e, href in self._iter_links(start, end))

    def body_tree(self, label):
        """Parse tree of the note body for C{label}, else C{None}"""
        return _parse(self.body_text(label))

    def body_text(self, label):
        """Wiki text of the note body for C{label}, else C{None}"""
        note = self._note(label)
        return self._note_body(note) if note is not None else None

    def notes_tree(self):
        """Parse tree of everything below the section header"""
        return _parse(self.notes_text())

    def notes_text(self):
        """Wiki text of everything below the section header"""
        start = self._notes_region_start()
        if start is None:
            return None

        end = self._buffer.get_end_iter()
        return _dump(self._buffer.get_parsetree((start, end)))

    def visible_end(self):
        """Last iter before the hidden section, else C{None}"""
        start = self._section_start()
        if start is None or start.is_start():
            return None

        start.backward_char()
        return start

    # endregion

    # region Style

    def restyle(self, section):
        """Hide the footnotes section when C{section} is L{Section.HIDDEN}

        Uses a plain TextTag: zim neither saves nor undoes tags without
        a "zim_tag" attribute, so the page source is never affected.

        Whole lines only: GTK3 aborts ("Byte index N is off the end of the
        line") on partly invisible lines, so anchor icons next to
        references stay visible. Bold header: the section, when hidden.
        ToC heading: the anchor line always; the notes when hidden; never
        the heading, so the ToC entry leads somewhere.
        """
        buffer = self._buffer
        tag = self._hidden_tag()
        if tag is None:
            tag = buffer.create_tag(HIDDEN_TAG, invisible=True)

        buffer.remove_tag(tag, *buffer.get_bounds())

        # Offsets: applying a tag invalidates iters
        ranges = []
        line = self._section_line()
        if line is not None:
            start = buffer.get_iter_at_line(line).get_offset()
            end = buffer.get_end_iter().get_offset()
            if self._heading_line(line) is None:
                if section == Section.HIDDEN:
                    ranges.append((start, end))
            else:
                ranges.append((start, buffer.get_iter_at_line(line + 1).get_offset()))
                if section == Section.HIDDEN:
                    ranges.append((self._notes_region_start().get_offset(), end))

        for start, end in ranges:
            buffer.apply_tag(tag, *self._iters(start, end))

        self._sync_embedded(tag)

    def unstyle(self):
        """Undo L{restyle()}"""
        tag = self._hidden_tag()
        if tag is None:
            return

        self._buffer.remove_tag(tag, *self._buffer.get_bounds())
        self._sync_embedded(tag)

    def _sync_embedded(self, tag):
        """Embedded object widgets (e.g. the horizontal rule) ignore the
        invisible tag: hide those whose anchor is hidden, show the others.
        The one widget call in the Model: it must follow the tag.
        """
        for iter, anchor in self._buffer.list_objectanchors():
            visible = not iter.has_tag(tag)
            for widget in anchor.get_widgets():
                widget.set_visible(visible)

    def _hidden_tag(self):
        return self._buffer.get_tag_table().lookup(HIDDEN_TAG)

    # endregion

    # region Mutations

    def insert(self, iter):
        """Insert a new footnote at C{iter}

        Adds the reference, an empty note and renumbers all footnotes in
        order of appearance.
        @returns: the label of the new footnote, or C{None} when C{iter}
        lies inside the footnotes section
        """
        if self._in_section(iter):
            return None

        # The new ref has no note yet; renumber() creates an empty one
        with self._edit():
            markup = _anchor_markup(_ref_anchor(NEW_LABEL)) + _ref_link_markup(
                NEW_LABEL
            )
            self._insert_markup(iter.get_offset(), markup)
            mapping = self.renumber()
            self._separate_anchors()

        return mapping.get(NEW_LABEL)

    def delete(self, label):
        """Remove all references to C{label} and its note, then renumber"""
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
                if ref.anchor_offset is not None:
                    self._delete_anchor(ref.anchor_offset)

            self.renumber()
            self._drop_empty_section()

    def set_body(self, label, tree):
        """Replace the body of the note for C{label} with C{tree}"""
        note = self._note(label)
        text = _dump(tree).rstrip("\n")
        if note is None or self._note_body(note) == text:
            return

        # Keep one space between backlink and body
        if (
            text
            and self._buffer.get_iter_at_offset(note.body - 1).get_char() != HEAD_GAP
        ):
            text = HEAD_GAP + text

        with self._edit():
            self._delete(note.body, note.end)
            if text:
                self._insert_markup(note.body, text)

    def update_header(self):
        """Rewrite the section header to the L{Header} of L{set_header()};
        does nothing if it matches
        """
        if self._header_ok():
            return

        with self._edit():
            self._write_header()

    def repair(self):
        """Before saving: drop notes of references the user deleted and
        leftover anchors, renumber, keep anchors savable, update the header.

        Unlike L{renumber()} this deletes note text; call it only for
        user edits, never on undo/redo or when opening a page.
        """
        refs = self._refs()
        referenced = {ref.label for ref in refs}
        used = {ref.anchor_offset for ref in refs}
        strays = [a.offset for a in self._ref_anchors() if a.offset not in used]
        orphans = [note for note in self._notes() if note.label not in referenced]

        # Notes sit after the anchors: delete them first, both last to first
        with self._edit():
            for note in reversed(orphans):
                self._delete_lines(note.start, note.end)
            for offset in reversed(strays):
                self._delete_anchor(offset)

            self.renumber()
            self._separate_anchors()

            if orphans or strays:
                self._drop_empty_section()
            if not self._header_ok():
                self._write_header()

    def renumber(self):
        """Number footnotes 1..N in order of appearance and sort the notes

        Notes without reference are kept after the others so no text is
        lost; references without note get an empty note.
        @returns: dict mapping old labels to new labels
        """
        refs = self._refs()
        notes = self._notes()

        # Number notes by their first citation; a repeated label (e.g. a
        # copy-pasted reference) cites the same note again
        mapping = {}  # old → new label
        cites = {}  # citations per new label
        numbered = []  # (ref, new label, citation index)
        for ref in refs:
            label = mapping.setdefault(ref.label, str(len(mapping) + 1))
            cites[label] = cites.get(label, 0) + 1
            numbered.append((ref, label, cites[label]))

        refs_ok = all(
            ref.label == label and ref.anchor_name == _ref_anchor(label, index)
            for ref, label, index in numbered
        )

        # Fast path, runs on every save: numbers, anchors, backlinks in order
        expected = [
            (label, _backlinks(label, cites[label])) for label in mapping.values()
        ]
        if refs_ok and [(n.label, n.backlinks) for n in notes] == expected:
            return mapping

        # New notes in citation order; unreferenced ones last, no text lost
        old_notes = [(n.label, self._note_body(n), n.backlinks) for n in notes]
        bodies = {}
        for label, body, backlinks in old_notes:
            bodies.setdefault(label, body)

        new_notes = [
            (new, bodies.get(old, ""), _backlinks(new, cites[new]))
            for old, new in mapping.items()
        ]
        referenced = set(mapping)
        for old, body, backlinks in old_notes:
            if old in referenced:
                continue
            label = str(len(new_notes) + 1)
            mapping.setdefault(old, label)
            new_notes.append((label, body, _backlinks(label, 0)))

        if refs_ok and old_notes == new_notes:
            return mapping

        # Note lines; the head is "¹" for one citation, "¹ ᵃ ᵇ" with
        # Wikipedia style letters (a, b, ... z, aa) for more
        lines = []
        for label, body, backlinks in new_notes:
            links = []
            for index, href in enumerate(backlinks, 1):
                letters = ""
                while index > 0:
                    index, rest = divmod(index - 1, len(string.ascii_lowercase))
                    letters = string.ascii_lowercase[rest] + letters
                links.append(_link_markup(href, letters))

            if len(backlinks) == 1:
                head = _sup_markup(_link_markup(backlinks[0], label))
            else:
                head = _sup_markup(label + " " + " ".join(links))
            lines.append(
                _anchor_markup(note_anchor(label))
                + head
                + (HEAD_GAP + body if body else "")
                + "\n"
            )
        text = "".join(lines)

        # Notes first: they sit after the refs, ref offsets stay valid.
        # Refs last to first for the same reason.
        buffer = self._buffer
        with self._edit():
            # No section yet: append its header, a blank line after the body
            end = buffer.get_end_iter()
            if new_notes and self._section_line() is None:
                header = self._header_text()
                if not end.is_start():
                    header = "\n" + header  # blank line before the section
                if not end.starts_line():
                    header = "\n" + header  # end the last line
                self._insert_markup(end.get_offset(), header)

            # Replace all note chunks, keep the preamble
            if notes:
                start = buffer.get_iter_at_offset(notes[0].start)
            else:
                start = buffer.get_end_iter()
                if not start.starts_line():
                    text = "\n" + text

            offset = start.get_offset()
            buffer.delete(start, buffer.get_end_iter())
            if text:
                self._insert_markup(offset, text)

            # Rewrite link and anchor of each ref as the index-th citation
            for ref, label, index in reversed(numbered):
                name = _ref_anchor(label, index)
                if ref.label != label or ref.anchor_offset is None:
                    self._delete(ref.start, ref.end)
                    self._insert_markup(ref.start, _ref_link_markup(label))

                if ref.anchor_offset is None:
                    self._insert_markup(ref.start, _anchor_markup(name))
                elif ref.anchor_name != name:
                    self._delete_anchor(ref.anchor_offset)
                    self._insert_markup(ref.anchor_offset, _anchor_markup(name))

        return mapping

    # endregion

    # region Scanning

    def _in_section(self, iter):
        start = self._section_start()
        return start is not None and iter.compare(start) >= 0

    def _section_line(self):
        """Line of the section anchor, else C{None}"""
        buffer = self._buffer
        line = None
        for iter, name in buffer.iter_anchors_for_range(*buffer.get_bounds()):
            if name == SECTION_ANCHOR and iter.starts_line():
                line = iter.get_line()  # last one wins
        return line

    def _section_start(self):
        """Iter at the section anchor line"""
        line = self._section_line()
        if line is None:
            return None

        return self._buffer.get_iter_at_line(line)

    def _heading_line(self, line):
        """Line of the ToC heading under section anchor line C{line}, or
        C{None} for a bold header on C{line} itself
        """
        buffer = self._buffer
        iter = buffer.get_iter_at_line(line)
        iter.forward_char()  # anchor
        if not iter.ends_line() or line + 1 >= buffer.get_line_count():
            return None

        level = buffer.get_heading(line + 1)[0]
        return line + 1 if level is not None else None

    def _header_text(self):
        """Wiki text of the configured section header"""
        return _header_markup(self._header)

    def _header_bounds(self):
        """(start, end) iters of the section header lines, else C{None}"""
        start = self._section_start()
        if start is None:
            return None

        return start, self._notes_region_start()

    def _header_ok(self):
        """Whether the section header, if any, matches L{set_header()}"""
        bounds = self._header_bounds()
        if bounds is None:
            return True

        return _dump(self._buffer.get_parsetree(bounds)) == self._header_text()

    def _notes_region_start(self):
        """Iter at the first line below the section header"""
        line = self._section_line()
        if line is None:
            return None

        heading = self._heading_line(line)
        if heading is not None:
            line = heading

        iter = self._buffer.get_iter_at_line(line)
        iter.forward_line()  # buffer end when there is no next line
        return iter

    def _body_bounds(self):
        """(start, end) iters of the page body: up to the section, if any"""
        start = self._section_start()
        end = start if start is not None else self._buffer.get_end_iter()
        return self._buffer.get_start_iter(), end

    def _iter_links(self, start, end):
        """Yield (start, end, href) for each link starting in range"""
        buffer = self._buffer
        iter = start.copy()
        while iter.compare(end) < 0:
            tag = buffer.get_link_tag(iter)
            if tag is not None and iter.begins_tag(tag):
                lstart, lend = buffer.get_tag_bounds(iter, tag)
                yield lstart, lend, buffer.get_link_data(iter)["href"]

            if not iter.forward_to_tag_toggle(None):
                break

    def _ref_anchors(self):
        """L{_Anchor}s of "fnref" anchors in the page body"""
        anchors = []
        for iter, name in self._buffer.iter_anchors_for_range(*self._body_bounds()):
            label = _match_label(_REF_ANCHOR_RE, name)
            if label is not None:
                anchors.append(_Anchor(iter.get_offset(), label, name))
        return anchors

    def _refs(self):
        """References in the page body, in order"""
        anchors = self._ref_anchors()
        refs = []
        for lstart, lend, href in self._iter_links(*self._body_bounds()):
            label = label_from_href(href)
            if label is None:
                continue

            # Its "fnref" anchor: the last one for label before it on its line
            line_start = lstart.copy()
            line_start.set_line_offset(0)
            lo, hi = line_start.get_offset(), lstart.get_offset()
            candidates = [
                a for a in anchors if lo <= a.offset < hi and a.label == label
            ]
            offset, name = (
                (candidates[-1].offset, candidates[-1].name)
                if candidates
                else (None, None)
            )
            refs.append(_Ref(label, hi, lend.get_offset(), offset, name))

        return refs

    def _notes(self):
        """Notes in the section, in order. A note runs from its anchor
        line up to the next note line or the end of the buffer.
        """
        region = self._notes_region_start()
        if region is None:
            return []

        buffer = self._buffer
        starts = []  # (line, label)
        for line in range(region.get_line(), buffer.get_line_count()):
            data = buffer.get_anchor_data(buffer.get_iter_at_line(line))
            label = _match_label(_NOTE_ANCHOR_RE, data["name"]) if data else None
            if label is not None:
                starts.append((line, label))

        notes = []
        sup = buffer.get_tag_table().lookup(SUP_TAG)
        next_lines = [line for line, label in starts[1:]] + [None]
        for (line, label), next_line in zip(starts, next_lines):
            start = buffer.get_iter_at_line(line)

            # Head: the superscript right after the anchor, "¹" or "¹ ᵃ ᵇ";
            # without backlinks in it, it is body text
            body = start.copy()
            body.forward_char()  # anchor
            head_end = body.copy()
            if sup is not None and body.has_tag(sup):
                head_end.forward_to_tag_toggle(sup)

            links = self._iter_links(body, head_end)
            backlinks = tuple(
                href for s, e, href in links if label_from_backlink(href) is not None
            )
            if backlinks:
                body = head_end
            if body.get_char() == HEAD_GAP:
                body.forward_char()

            # End, its "\n" excluded: before the next note, or the buffer end
            if next_line is not None:
                end = buffer.get_iter_at_line(next_line)
                end.backward_char()
            else:
                end = buffer.get_end_iter()
                if end.compare(body) > 0 and end.starts_line():
                    end.backward_char()

            notes.append(
                _Note(
                    label,
                    start.get_offset(),
                    body.get_offset(),
                    end.get_offset(),
                    backlinks,
                )
            )

        return notes

    def _note(self, label):
        """First L{_Note} for C{label}, else C{None}"""
        for note in self._notes():
            if note.label == label:
                return note
        return None

    def _note_body(self, note):
        if note.body >= note.end:
            return ""
        return _dump(
            self._buffer.get_parsetree(self._iters(note.body, note.end))
        ).rstrip("\n")

    # endregion

    # region Writing

    @contextmanager
    def _edit(self):
        """One undo step that leaves the text style at the cursor alone
        (insert_parsetree() moves the cursor, which resets that style)
        """
        buffer = self._buffer
        editmode = buffer.get_editmode()
        with buffer.user_action:
            yield
        buffer.set_editmode(editmode)

    def _write_header(self):
        """Replace the section header lines by the configured header"""
        bounds = self._header_bounds()
        if bounds is None:
            return

        offset = bounds[0].get_offset()
        self._buffer.delete(*bounds)
        self._insert_markup(offset, self._header_text())

    def _separate_anchors(self):
        """Put a zero width space between a link and a reference anchor
        right behind it. zim saves such an anchor inside the link, e.g.
        "[[Page{{id: fnref-1}}]]", which breaks the link and the footnote
        on reload.
        """
        buffer = self._buffer
        offsets = []
        for anchor in self._ref_anchors():
            if anchor.offset == 0:
                continue
            if (
                buffer.get_link_tag(buffer.get_iter_at_offset(anchor.offset - 1))
                is not None
            ):
                offsets.append(anchor.offset)

        # Last to first: inserts shift later offsets
        for offset in reversed(offsets):
            self._insert_markup(offset, SEPARATOR)

    def _drop_empty_section(self):
        """Remove the section when no notes remain in it"""
        if self._refs() or (self.notes_text() or "").strip():
            return

        start = self._section_start()
        if start is None:
            return

        # Also take the blank line that renumber() added before it
        prev = start.copy()
        if prev.backward_char() and prev.starts_line() and not prev.is_start():
            start = prev

        self._buffer.delete(start, self._buffer.get_end_iter())

    def _insert_markup(self, offset, text):
        """Insert wiki C{text} at C{offset}, ignoring formatting at the
        cursor (a raw insert would inherit e.g. bold from the cursor)
        """
        buffer = self._buffer
        buffer.insert_parsetree(buffer.get_iter_at_offset(offset), _parse(text))

    def _delete(self, start, end):
        self._buffer.delete(*self._iters(start, end))

    def _delete_anchor(self, offset):
        """Delete the anchor at C{offset}: one pixbuf char"""
        self._delete(offset, offset + 1)

    def _delete_lines(self, start, end):
        """Delete from C{start} through the newline after C{end}"""
        buffer = self._buffer
        iter = buffer.get_iter_at_offset(end)
        if not iter.is_end():
            iter.forward_char()
        buffer.delete(buffer.get_iter_at_offset(start), iter)

    def _iters(self, start, end):
        """Iters at offsets C{start} and C{end}"""
        buffer = self._buffer
        return buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(end)

    # endregion


# endregion


# region Notebook

# Section header conversion over a whole notebook, after a title or ToC
# preference change or with Tools > Refresh Footnote Heading Name/Style:
#
#   page open in an editor ── left to its editor, which knows whether
#                             it is read-only
#   other page             ── text search first (cheap on every page),
#                             FootnoteModel on a private TextBuffer, stored

SECTION_LINE = "\n" + _anchor_markup(SECTION_ANCHOR)  # section anchor at a line start


def pages_to_convert(notebook, header):
    """Pages not open in an editor whose footnotes section header
    differs from C{header}
    """
    return [
        page
        for page in _writable_pages(notebook)
        if page.get_textbuffer() is None and _stored_needs_header(page, header)
    ]


def convert_pages(notebook, header):
    """Give the L{pages_to_convert()} the C{header}, and store them"""
    for page in pages_to_convert(notebook, header):
        buffer = TextBuffer(notebook, page, parsetree=page.get_parsetree())
        FootnoteModel(buffer, header).update_header()
        page.set_parsetree(buffer.get_parsetree())
        notebook.store_page(page)


def _writable_pages(notebook):
    for record in notebook.pages.walk():
        page = notebook.get_page(record)
        if not page.readonly:
            yield page


def _stored_needs_header(page, header):
    """Whether the stored page has a footnotes section with another
    header; a text search, no parsing
    """
    if not page.source_file.exists():
        return False

    # "\n" first: match at line starts, first line too
    text = "\n" + page.source_file.read()
    return SECTION_LINE in text and "\n" + _header_markup(header) not in text


# endregion


# region Widgets

# Footnote widgets: a balloon to edit one note next to its reference and
# a side pane showing all notes of the page.
#
# Both embed a MirrorView: a zim TextView on a private TextBuffer that
# holds a copy of part of the page. The extension writes balloon edits
# back to the page and reloads the copies when the page changes:
#
#   page TextBuffer ──load()──▶ MirrorView ──"edited"──▶ extension ──▶ page
#
# Widgets know nothing about footnote markup; they get parse trees and
# anchor names from the extension.

POPOVER_WIDTH = 420
POPOVER_HEIGHT = 120
POPOVER_SPACING = 6
CLOSE_ICON = "window-close-symbolic"
DELETE_ICON = "user-trash-symbolic"  # not a cross: that reads as "close"
EMPTY_CHILD = "placeholder"  # FootnotesPane stack children
NOTES_CHILD = "notes"
HIGHLIGHT_TAG = "zim-footnotes-highlight"
SELECTED_BG = "theme_selected_bg_color"  # GTK theme colors, as in the ToC pane
SELECTED_FG = "theme_selected_fg_color"

# Signals of the widgets below
EDITED = "edited"
UNDO_SIGNAL = "undo"
REDO_SIGNAL = "redo"
TEXTSTYLE_CHANGED = "textstyle-changed"  # also the editor's
DELETE_NOTE = "delete-note"
CLOSE_NOTE = "close-note"
NOTE_CLICKED = "note-clicked"

# zim editor actions whose shortcuts the copies honor, see do_key_press_event()
ACCEL_PREFIX = "<Actions>/"
HISTORY_SIGNALS = {"undo": UNDO_SIGNAL, "redo": REDO_SIGNAL, "redo_alt1": REDO_SIGNAL}
# zim action → MirrorView signal
FORMAT_PREFIX = "apply_format_"
INLINE_FORMATS = ("strong", "emphasis", "mark", "strike", "code", "sub", "sup")
SHORTCUT_MODS = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK


class MirrorView(TextView):
    """Editable copy of part of a page

    @signal: C{edited ()}: emitted after each user action on the copy
    @signal: C{undo ()}, C{redo ()}: the user asked to undo / redo; the
    page holds the history, the copy has none of its own
    @signal: C{textstyle-changed (styles)}: text style at the cursor
    changed, list of style names like the editor's signal
    """

    __gsignals__ = {
        EDITED: (GObject.SignalFlags.RUN_LAST, None, ()),
        UNDO_SIGNAL: (GObject.SignalFlags.RUN_LAST, None, ()),
        REDO_SIGNAL: (GObject.SignalFlags.RUN_LAST, None, ()),
        TEXTSTYLE_CHANGED: (GObject.SignalFlags.RUN_LAST, None, (object,)),
    }

    def __init__(self, pageview):
        TextView.__init__(self, preferences=pageview.preferences)
        self._pageview = pageview
        self.set_editable(not pageview.readonly)

    def load(self, tree):
        """Replace the content with C{tree}, keeping the cursor offset"""
        offset = self.get_buffer().get_insert_iter().get_offset()

        pageview = self._pageview
        buffer = TextBuffer(pageview.notebook, pageview.page, parsetree=tree)
        buffer.connect("end-user-action", lambda b: self.emit(EDITED))
        buffer.connect(
            TEXTSTYLE_CHANGED, lambda b, styles: self.emit(TEXTSTYLE_CHANGED, styles)
        )
        self.set_buffer(buffer)

        offset = min(offset, buffer.get_char_count())
        buffer.place_cursor(buffer.get_iter_at_offset(offset))

    def get_tree(self):
        return self.get_buffer().get_parsetree()

    def do_key_press_event(self, event):
        # zim binds e.g. Ctrl+B and Ctrl+Z to the editor widget only, so they
        # do nothing here: find the editor action bound to this key in the
        # AccelMap, which keeps custom key bindings working
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        if not mods & SHORTCUT_MODS:
            return TextView.do_key_press_event(self, event)

        keyval = Gdk.keyval_to_lower(event.keyval)
        found = []

        def visit(data, path, key, key_mods, changed):
            if key == keyval and key_mods == mods and path.startswith(ACCEL_PREFIX):
                found.append(path.rsplit("/", 1)[-1])

        Gtk.AccelMap.foreach(None, visit)
        name = found[0] if found else ""

        signal = HISTORY_SIGNALS.get(name)
        if signal is not None:
            self.emit(signal)
            return True

        # Inline style of the action: "apply_format_strong" → "strong"
        style = name[len(FORMAT_PREFIX) :] if name.startswith(FORMAT_PREFIX) else None
        if style in INLINE_FORMATS:
            self.toggle_format(style)
            return True

        return TextView.do_key_press_event(self, event)

    def toggle_format(self, style):
        """Toggle inline C{style} like the editor does; headings and
        lists do not fit in a note and are ignored
        """
        if style not in INLINE_FORMATS or not self.get_editable():
            return

        autoselect = self.preferences["autoselect"]
        self.get_buffer().toggle_format_tag_by_name_interactive(
            style, autoselect=autoselect
        )

    def get_styles(self):
        """Style names at the cursor, as for C{textstyle-changed}"""
        return self.get_buffer().get_format_tags_by_name()


class NotePopover(Gtk.Popover):
    """Balloon to view and edit one note next to its reference

    Not modal: stays open while the toolbar or the page is clicked;
    closes with its close button or Escape only.

    @signal: C{delete-note ()}: the user asked to delete the footnote
    @signal: C{close-note ()}: the user asked to close the balloon
    """

    __gsignals__ = {
        DELETE_NOTE: (GObject.SignalFlags.RUN_LAST, None, ()),
        CLOSE_NOTE: (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(self, pageview, label):
        Gtk.Popover.__init__(self)
        self.label = label
        self.set_relative_to(pageview.textview)
        self.set_position(Gtk.PositionType.BOTTOM)
        self.set_modal(False)  # modal closes on any outside click, e.g. toolbar

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=POPOVER_SPACING)
        vbox.set_border_width(POPOVER_SPACING)
        self.add(vbox)

        # Header: "Footnote N" ... [trash] [x]
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        title = Gtk.Label(_("Footnote %s") % label)  # T: title of the note popover
        header.pack_start(title, False, False, 0)

        self._close_button = self._add_button(
            header, CLOSE_ICON, _("Close"), CLOSE_NOTE
        )  # T: tooltip
        self._delete_button = None
        if not pageview.readonly:
            self._delete_button = self._add_button(
                header, DELETE_ICON, _("Delete footnote"), DELETE_NOTE
            )
            # T: tooltip
        vbox.pack_start(header, False, False, 0)

        self.view = MirrorView(pageview)
        window = ScrolledWindow(self.view)
        window.set_size_request(POPOVER_WIDTH, POPOVER_HEIGHT)
        vbox.pack_start(window, True, True, 0)
        vbox.show_all()

        self.connect("key-press-event", self._on_key_press)

    def _add_button(self, box, icon, tooltip, signal):
        """Flat icon button at the end of C{box}, emits C{signal} on click"""
        button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda b: self.emit(signal))
        box.pack_end(button, False, False, 0)
        return button

    def _on_key_press(self, popover, event):
        if event.keyval != Gdk.KEY_Escape:
            return False

        self.emit(CLOSE_NOTE)
        return True

    def point_to(self, iter):
        """Point the balloon at C{iter} in the page view"""
        textview = self.get_relative_to()
        location = textview.get_iter_location(iter)
        x, y = textview.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, location.x, location.y
        )

        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.height = x, y, location.height
        rect.width = max(location.width, 1)  # never an empty rectangle
        self.set_pointing_to(rect)

    def focus_end(self):
        """Put the cursor at the end of the note, ready to type"""
        buffer = self.view.get_buffer()
        buffer.place_cursor(buffer.get_end_iter())
        self.view.grab_focus()


class ConvertDialog(QuestionDialog):
    """After a section header preference change: convert the C{count}
    other pages using footnotes now? Yes / No read Convert / Later.
    """

    def __init__(self, parent, count):
        QuestionDialog.__init__(
            self,
            parent,
            (
                _(
                    "Changing the footnote heading name or style does not automatically "
                    "alter all the pages using footnotes. Do you want to convert those pages now?"
                ),
                # T: question after changing the footnotes section preferences
                _(
                    "Pages to convert: %i. You can also convert them later with "
                    "Tools > Refresh Footnote Heading Name/Style."
                )
                % count,
                # T: details for that question
            ),
        )
        self.get_widget_for_response(Gtk.ResponseType.YES).set_label(
            _("Convert")
        )  # T: button
        self.get_widget_for_response(Gtk.ResponseType.NO).set_label(
            _("Later")
        )  # T: button


class FootnotesPane(Gtk.Stack, WindowSidePaneWidget):
    """Side pane widget showing all notes of the page, read-only

    @signal: C{note-clicked (anchor)}: a click in a note, not on a link;
    C{anchor} names the anchor that starts the note's line
    """

    __gsignals__ = {
        NOTE_CLICKED: (GObject.SignalFlags.RUN_LAST, None, (str,)),
    }

    title = _("Footnotes")  # T: side pane title

    def __init__(self, pageview):
        GObject.GObject.__init__(self)
        self.view = MirrorView(pageview)
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.connect("button-release-event", self._on_click)
        self._highlighted = None  # anchor of the highlighted note

        placeholder = StatusPage(None, _("No footnotes"))  # T: placeholder in side pane
        placeholder.show_all()
        self.add_named(placeholder, EMPTY_CHILD)

        window = ScrolledWindow(self.view)
        window.show_all()
        self.add_named(window, NOTES_CHILD)

        self.set_visible_child_name(EMPTY_CHILD)

    def load(self, tree):
        """Show C{tree}, or the placeholder when C{None}"""
        if tree is None:
            self.set_visible_child_name(EMPTY_CHILD)
            return

        self.view.load(tree)
        self._apply_highlight()
        self.set_visible_child_name(NOTES_CHILD)

    def highlight(self, anchor):
        """Highlight the note starting at C{anchor}, like the ToC pane its
        heading, and scroll to it; C{None} clears
        """
        self._highlighted = anchor
        self._apply_highlight()

        buffer = self.view.get_buffer()
        iter = buffer.find_anchor(anchor) if anchor is not None else None
        if iter is None:
            return

        # A mark, not an iter: right after load() lines have no height yet
        buffer.place_cursor(iter)
        self.view.scroll_to_mark(
            buffer.get_insert(), 0.0, True, 0.0, 0.0
        )  # align top-left

    def _apply_highlight(self):
        """Tag the highlighted note: its anchor line up to the next line
        starting with an anchor
        """
        buffer = self.view.get_buffer()
        tag = buffer.get_tag_table().lookup(HIGHLIGHT_TAG)
        if tag is None:
            style = self.view.get_style_context()
            background = style.lookup_color(SELECTED_BG)[1]
            foreground = style.lookup_color(SELECTED_FG)[1]
            tag = buffer.create_tag(
                HIGHLIGHT_TAG,
                paragraph_background_rgba=background,
                foreground_rgba=foreground,
            )
        buffer.remove_tag(tag, *buffer.get_bounds())

        start = buffer.find_anchor(self._highlighted) if self._highlighted else None
        if start is None:
            return

        end = start.copy()
        while end.forward_line() and buffer.get_anchor_data(end) is None:
            pass
        buffer.apply_tag(tag, start, end)

    def _on_click(self, view, event):
        # Links handle their own clicks; a drag selects text
        buffer = view.get_buffer()
        iter = buffer.get_insert_iter()
        if (
            event.button != 1
            or buffer.get_has_selection()
            or buffer.get_link_tag(iter) is not None
        ):
            return False

        # The note: the closest line at or above starting with an anchor
        for line in range(iter.get_line(), -1, -1):
            data = buffer.get_anchor_data(buffer.get_iter_at_line(line))
            if data is not None:
                self.emit(NOTE_CLICKED, data["name"])
                break
        return False


# endregion


# region Plugin

# Hooks into zim internals, which have no public API for them, set in
# FootnotesPageViewExtension.__init__():
#
#   save:   Ctrl+S / autosave / focus out / page change
#             └─▶ SavePageHandler.get_page_cb ─▶ model.repair() ─▶ original
#   format: toolbar / Format menu ─▶ pageview.toggle_format = _toggle_format
#             ─┬─▶ balloon (_Focus.BALLOON)
#              └─▶ editor  (otherwise)

PANE_PREF = "pane"
HIDE_PREF = "hide_section"
TITLE_PREF = "title"
TOC_PREF = "toc"
_UNSYNCED = object()  # copy never loaded, differs from any text or None


class _Focus(Enum):
    """Where toolbar and Format menu act while a balloon is open"""

    EDITOR = 1
    BALLOON = 2


class _IdleCall(object):
    """Run C{callback} once on idle, however often scheduled before:
    coalesces bursts (preferences dialog, paste, undo) into one call
    """

    def __init__(self, callback):
        self._callback = callback
        self._id = None

    def schedule(self):
        if self._id is None:
            self._id = GLib.idle_add(self._run)

    def cancel(self):
        if self._id is None:
            return

        GLib.source_remove(self._id)
        self._id = None

    def _run(self):
        self._id = None
        self._callback()
        return False  # one shot


def _header_from(preferences):
    """L{Header} from the plugin preferences; blank title: the default"""
    title = (preferences[TITLE_PREF] or "").strip() or DEFAULT_TITLE
    toc = Toc.LISTED if preferences[TOC_PREF] else Toc.UNLISTED
    return Header(title, toc)


class FootnotesPlugin(PluginClass):

    plugin_info = {
        "name": _("Footnotes"),  # T: plugin name
        "description": _("""\
Insert footnotes in a page. Notes are kept as plain text in a
"Footnotes" section at the end of the page, so pages remain readable
and exportable without this plugin. Click a footnote number to edit
the note; a side pane lists all notes of the page.
"""),  # T: plugin description
        "author": "",
    }

    plugin_preferences = (
        # key, type, label, default
        (PANE_PREF, "choice", _("Position in the window"), BOTTOM_PANE, PANE_POSITIONS),
        # T: option for plugin preferences
        (HIDE_PREF, "bool", _("Hide the footnotes section in the editor"), True),
        # T: option for plugin preferences
        (TITLE_PREF, "string", _("Title of the footnotes section"), DEFAULT_TITLE),
        # T: option for plugin preferences
        (
            TOC_PREF,
            "bool",
            _("List the footnotes section in the Table of Contents"),
            False,
        ),
        # T: option for plugin preferences
    )

    def __init__(self):
        PluginClass.__init__(self)
        self._last_header = _header_from(self.preferences)
        self._idle_ask = _IdleCall(self._ask_conversion)
        self.connectto(self.preferences, "changed", self._on_preferences_changed)

    def teardown(self):
        self._idle_ask.cancel()

    def _on_preferences_changed(self, preferences):
        # The preferences dialog sets values one by one: ask once, on idle,
        # after it closed
        if _header_from(preferences) != self._last_header:
            self._idle_ask.schedule()

    def _ask_conversion(self):
        """Title or ToC listing changed: open pages follow by themselves,
        offer to convert the others, once per notebook
        """
        header = _header_from(self.preferences)
        if header == self._last_header:
            return  # changed back
        self._last_header = header

        asked = []
        for extension in list(self.extensions):
            if not isinstance(extension, FootnotesPageViewExtension):
                continue
            notebook = extension.pageview.notebook
            if notebook is None or notebook in asked:
                continue
            asked.append(notebook)

            count = len(pages_to_convert(notebook, header))
            if count and ConvertDialog(extension.pageview, count).run():
                convert_pages(notebook, header)


class FootnotesPageViewExtension(PageViewExtension):

    def __init__(self, plugin, pageview):
        PageViewExtension.__init__(self, plugin, pageview)
        self._model = None
        self._buffer_handlers = ()
        self._idle_refresh = _IdleCall(self._refresh)
        self._idle_guard = _IdleCall(self._guard_cursor)
        self._pane_text = _UNSYNCED
        self._popover = None
        self._popover_text = None
        self._focus = _Focus.EDITOR
        self._save_hook = None
        self._inserts = []  # (interactive, start offset) of running tree inserts

        self.pane = FootnotesPane(pageview)
        self.connectto(self.pane.view, "link-clicked", self.on_note_link_clicked)
        self.connectto(self.pane, NOTE_CLICKED, self._on_pane_note)
        self.add_sidepane_widget(self.pane, PANE_PREF)

        self.connectto(pageview, "textbuffer-changed", self._on_textbuffer_changed)
        self.connectto(pageview, "activate-link", self.on_activate_link)
        self.connectto(pageview.textview, "focus-in-event", self._on_editor_focus)
        self.connectto(plugin.preferences, "changed", self._on_preferences_changed)

        if pageview.page is not None:
            self._attach(pageview.textview.get_buffer())

        # Toolbar and Format menu call pageview.toggle_format(), which only
        # knows the editor: route it to the balloon while that is open
        self._editor_toggle_format = pageview.toggle_format
        pageview.toggle_format = self._toggle_format

        # Repair footnotes right before zim saves the page. zim has no
        # pre-save signal, and its background autosave reads the page
        # before emitting "store-page". All save paths (Ctrl+S, autosave,
        # focus out, page change) first ask the SavePageHandler for the
        # page: wrap that callback.
        handler = getattr(pageview, "_save_page_handler", None)
        if handler is None:
            return  # unknown zim version: no repair on save

        original = handler.get_page_cb

        def get_page():
            # Not while editing, so a cut and pasted reference keeps its
            # note. Not in an undone state (zim has no "replaying" flag):
            # repairing would redo what the user just undid, a Ctrl+Z loop.
            model = self._model
            page = self.pageview.page
            if (
                model is not None
                and page is not None
                and page.modified
                and not self.pageview.readonly
                and model.buffer.undostack.undo_count == 0
            ):
                model.repair()
            return original()

        handler.get_page_cb = get_page
        self._save_hook = (handler, original)

    def teardown(self):
        if vars(self.pageview).get("toggle_format") == self._toggle_format:
            del self.pageview.toggle_format  # back to the class method

        if self._save_hook is not None:
            handler, original = self._save_hook
            handler.get_page_cb = original
            self._save_hook = None

        model = self._model
        self._detach()
        if model is not None:
            model.unstyle()

    # region Actions

    # No default key: users bind one in Preferences > Key bindings
    @action(_("_Footnote"), menuhints="insert")  # T: menu item
    def insert_footnote(self):
        model = self._model
        if model is None:
            return

        buffer = model.buffer
        label = model.insert(buffer.get_insert_iter())
        if label is None:
            return  # cursor inside the footnotes section

        # Continue typing after the reference, in plain text (not in
        # superscript), and write the note in the balloon
        start, end = model.ref_bounds(label, near=buffer.get_insert_iter())
        buffer.place_cursor(end)
        buffer.set_editmode([])
        self._refresh()  # pane now: show_note() scrolls it to the new note
        self.show_note(label)

    @action(_("Renumber Footnotes"), menuhints="edit")  # T: menu item
    def renumber_footnotes(self):
        if self._model is None:
            return

        self._model.renumber()

    @action(_("Refresh Footnote Heading Name/Style"), menuhints="tools")  # T: menu item
    def refresh_footnote_heading(self):
        """Give all footnotes sections of the notebook the header set in
        the preferences; the open page only when editable
        """
        if self._model is not None and not self.pageview.readonly:
            self._model.update_header()  # one undo step here
        convert_pages(self.pageview.notebook, self._prefs_header())

    def _on_undo(self, view):
        self._replay(lambda stack: stack.undo())

    def _on_redo(self, view):
        self._replay(lambda stack: stack.redo())

    def _replay(self, step):
        """Undo or redo from the balloon: it has no history, its edits
        went to the page. Keeps the editor cursor where it was.
        """
        if self._model is None:
            return

        buffer = self._model.buffer
        with buffer.tmp_cursor():
            step(buffer.undostack)
        self._refresh()

    # endregion

    # region Buffer tracking

    def _attach(self, buffer):
        self._detach()
        self._model = FootnoteModel(buffer, self._prefs_header())
        self._buffer_handlers = (
            buffer.connect("changed", lambda b: self._idle_refresh.schedule()),
            buffer.connect_after("mark-set", self._on_mark_set),
            buffer.connect("begin-insert-tree", self._on_begin_insert_tree),
            buffer.connect_after("end-insert-tree", self._on_end_insert_tree),
        )
        self._inserts = []
        self._pane_text = _UNSYNCED
        self._refresh()

    def _detach(self):
        self.close_note()
        self._idle_refresh.cancel()
        self._idle_guard.cancel()

        if self._model is not None:
            for handler in self._buffer_handlers:
                self._model.buffer.disconnect(handler)
        self._buffer_handlers = ()
        self._model = None

    def _on_begin_insert_tree(self, buffer, interactive):
        self._inserts.append((interactive, buffer.get_insert_iter().get_offset()))

    def _on_end_insert_tree(self, buffer):
        """A pasted reference cites its note again: renumber right away,
        inside the paste's undo step, so the note gets its new backlink.

        Runs after the undo stack recorded the paste (both connect after,
        the undo stack first). Skips nested inserts, e.g. renumber's own,
        and undo/redo replays.
        """
        if not self._inserts:
            return

        interactive, start = self._inserts.pop()
        if not interactive or self._inserts or buffer.undostack.block_count > 0:
            return

        model = self._model
        pasted = buffer.get_iter_at_offset(start), buffer.get_insert_iter()
        if model is None or not model.has_refs(*pasted):
            return

        model.renumber()

    def _refresh(self):
        """Restyle the page; reload pane and balloon when the notes changed
        elsewhere, e.g. undo
        """
        model = self._model
        if model is None:
            return

        model.restyle(self._section_mode())

        text = model.notes_text()
        if text != self._pane_text:
            self._pane_text = text
            self.pane.load(model.notes_tree())

        popover = self._popover
        if popover is None:
            return

        text = model.body_text(popover.label)
        if text is None:
            self.close_note()  # note was deleted
        elif text != self._popover_text:
            self._popover_text = text
            popover.view.load(model.body_tree(popover.label))

    def _section_mode(self):
        return Section.HIDDEN if self.plugin.preferences[HIDE_PREF] else Section.SHOWN

    def _prefs_header(self):
        return _header_from(self.plugin.preferences)

    def _on_textbuffer_changed(self, pageview, old, new):
        self._attach(new)

    def _on_preferences_changed(self, preferences):
        # Header title and ToC listing: the open page follows at once, others
        # on their next save or via the plugin's question
        model = self._model
        if model is None:
            return

        model.set_header(self._prefs_header())
        if not self.pageview.readonly:
            model.update_header()
        model.restyle(self._section_mode())

        # Pane and balloon on idle, like after edits: reloading the pane
        # before GTK handled a balloon edit hangs in GTK
        self._idle_refresh.schedule()

    def _on_mark_set(self, buffer, iter, mark):
        # Idle: our own edits move the cursor temporarily, check after
        if mark != buffer.get_insert():
            return

        self._idle_guard.schedule()

    def _guard_cursor(self):
        """Keep the cursor out of the hidden section (e.g. after Ctrl+End)
        so typed text does not vanish into it
        """
        model = self._model
        if model is None or self._section_mode() != Section.HIDDEN:
            return

        buffer = model.buffer
        if buffer.get_has_selection():
            return  # e.g. select all

        if not model.in_hidden_section(buffer.get_insert_iter()):
            return

        end = model.visible_end()
        if end is not None:
            buffer.place_cursor(end)

    # endregion

    # region Pane

    def on_note_link_clicked(self, view, link):
        """Backlinks open the balloon at their citation, other links open
        as usual
        """
        href = link["href"]
        label = label_from_backlink(href)
        if label is None:
            self.pageview.activate_link(link)
            return

        if self._model is not None:
            self._show_at(label, self._model.citation_bounds(href))

    def _on_pane_note(self, pane, anchor):
        """A note clicked in the pane: its balloon, at its first reference"""
        label = label_from_note_anchor(anchor)
        if label is not None and self._model is not None:
            self._show_at(label, self._model.ref_bounds(label))

    def _show_at(self, label, bounds):
        """Scroll the editor to reference C{bounds}, open the balloon of
        C{label} there
        """
        if bounds is None:
            return

        self._model.buffer.place_cursor(bounds[1])
        self.pageview.scroll_cursor_on_screen()
        self.show_note(label)

    # endregion

    # region Balloon

    def on_activate_link(self, pageview, link, hints):
        """Clicking a reference opens its note instead of jumping"""
        label = label_from_href(link)
        if label is None or self._model is None:
            return None  # not ours, let zim handle it

        self.show_note(label)
        return True

    def show_note(self, label):
        """Open the balloon for C{label} at the reference nearest the cursor"""
        model = self._model
        bounds = model.ref_bounds(label, near=model.buffer.get_insert_iter())
        if bounds is None:
            return

        self.close_note()
        popover = NotePopover(self.pageview, label)
        popover.view.connect(EDITED, self._on_popover_edited)
        popover.view.connect("link-clicked", self.on_note_link_clicked)
        popover.view.connect(UNDO_SIGNAL, self._on_undo)
        popover.view.connect(REDO_SIGNAL, self._on_redo)
        popover.view.connect(TEXTSTYLE_CHANGED, self._on_balloon_style)
        popover.view.connect("focus-in-event", self._on_balloon_focus)
        popover.connect(DELETE_NOTE, self._on_delete_note)
        popover.connect(CLOSE_NOTE, self._on_close_note)
        popover.connect("closed", self._on_popover_closed)

        self._popover = popover
        self._popover_text = model.body_text(label)
        popover.view.load(model.body_tree(label))
        self._focus_balloon(popover.view)

        if self.pageview.textview.get_realized():  # not in headless tests
            popover.point_to(bounds[0])
            popover.popup()
        popover.focus_end()
        self.pane.highlight(note_anchor(label))

    def close_note(self):
        popover = self._popover
        if popover is None:
            return

        # Forget it now: "closed" only fires for a popover that was mapped
        self._popover = None
        self._popover_text = None
        self._focus = _Focus.EDITOR
        popover.popdown()
        GLib.idle_add(popover.destroy)
        self.pane.highlight(None)

        if self._model is not None:
            self._show_editor_style()

    def _close_to_editor(self):
        """Close the balloon, give the keyboard back to the editor"""
        self.close_note()
        self.pageview.textview.grab_focus()

    def _toggle_format(self, name):
        """Replaces pageview.toggle_format() while the extension lives:
        formats go to the balloon or the page, whichever had focus last
        """
        popover = self._popover
        if popover is None or self._focus != _Focus.BALLOON:
            self._editor_toggle_format(name)
            return

        popover.view.toggle_format(name)
        popover.view.grab_focus()  # a toolbar click may have taken it

    def _show_style(self, styles):
        """Toolbar toggles show C{styles}"""
        self.pageview.emit(TEXTSTYLE_CHANGED, styles)

    def _show_editor_style(self):
        """Toolbar back to the editor's style at its cursor"""
        self._show_style(self._model.buffer.get_format_tags_by_name())

    def _focus_balloon(self, view):
        """Toolbar now shows and formats the balloon"""
        self._focus = _Focus.BALLOON
        self._show_style(view.get_styles())

    def _on_editor_focus(self, textview, event):
        # Balloon stays open; toolbar now shows and formats the page
        if self._popover is None or self._model is None:
            return False

        self._focus = _Focus.EDITOR
        self._show_editor_style()
        return False

    def _on_balloon_focus(self, view, event):
        self._focus_balloon(view)
        return False

    def _on_balloon_style(self, view, styles):
        if self._focus == _Focus.BALLOON:
            self._show_style(styles)

    def _on_close_note(self, popover):
        self._close_to_editor()

    def _on_popover_edited(self, view):
        popover = self._popover
        if popover is None or self._model is None:
            return

        self._model.set_body(popover.label, view.get_tree())
        self._popover_text = self._model.body_text(popover.label)

    def _on_delete_note(self, popover):
        self.close_note()
        if self._model is None:
            return

        self._model.delete(popover.label)

    def _on_popover_closed(self, popover):
        # Hidden by GTK, not by close_note()
        if popover is not self._popover:
            return

        self._close_to_editor()

    # endregion


# endregion
