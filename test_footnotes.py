# Tests for the footnotes plugin, cf. README.md for how to run it.

import tests

from tests.pageview import setUpPageView

from zim.formats import get_format

from zim.plugins.footnotes import FootnoteModel, Section, Toc, HIDDEN_TAG, label_from_href


# strings to generate the test cases
WIKI = 'wiki' # wiki name

ZWSP = '\u200b' # zero width space: https://unicode-explorer.com/c/200B

PAGE = 'First claim and second claim.\n' # zim page text body

#
ONE_FOOTNOTE = '''\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
'''

TWO_FOOTNOTES = '''\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim{{id: fnref-2}}^{[[#fn-2|2]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
{{id: fn-2}}^{[[#fnref-2|2]]} Note two
'''

ONE_FOOTNOTE_SECOND = '''\
First claim and second claim{{id: fnref-1}}^{[[#fn-1|1]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note two
'''

# Wikipedia style: a second citation of note 1, backlinks "a" and "b"
CITED_TWICE = '''\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim{{id: fnref-1-2}}^{[[#fn-1|1]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{1 [[#fnref-1|a]] [[#fnref-1-2|b]]} Note **one**
'''

# Citation 1 copy-pasted after "second claim", before any refresh
PASTED_TWICE = ONE_FOOTNOTE.replace('second claim.', 'second claim{{id: fnref-1}}^{[[#fn-1|1]]}.')

# Section headers: bold title (default), or a heading listed in the ToC
# on a line of its own after the anchor
BOLD_HEADER = '{{id: footnotes}}**Footnotes**\n'
TOC_HEADER = '{{id: footnotes}}\n===== Footnotes =====\n'


def with_header(text, header):
	'''C{text} with its section header replaced by C{header}'''
	return text.replace(BOLD_HEADER, header)

RULE_IN_NOTE =TWO_FOOTNOTES + '--------------------\n' # rule line ends note 2


def dump(buffer):
	return ''.join(get_format(WIKI).Dumper().dump(buffer.get_parsetree()))


def parse(text):
	return get_format(WIKI).Parser().parse(text)


class TestModel(tests.TestCase):

	def setUpModel(self, text):
                # cf zim-desktop-wiki/tests/pageview.py
		pageview = setUpPageView(self.setUpNotebook(), text)
		buffer = pageview.textview.get_buffer()
		return FootnoteModel(buffer), buffer

	def testLabelFromHref(self):
		self.assertEqual(label_from_href('#fn-3'), '3')
		self.assertIsNone(label_from_href('#fnref-3'))
		self.assertIsNone(label_from_href('Page#fn-3'))
		self.assertIsNone(label_from_href(None))

	def testInsertCreatesSection(self):
		model, buffer = self.setUpModel(PAGE)
		iter = buffer.get_iter_at_offset(len('First claim'))

		label = model.insert(iter)

		self.assertEqual(label, '1')
		self.assertEqual(dump(buffer), '''\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]}
''')

	def testInsertBeforeRenumbers(self):
		# "Note one" must follow its ref when a new ref is put before it
		model, buffer = self.setUpModel(ONE_FOOTNOTE)
		iter = buffer.get_iter_at_offset(len('First'))

		label = model.insert(iter)

		self.assertEqual(label, '1')
		self.assertEqual(model.labels(), ['1', '2'])
		self.assertEqual(dump(buffer), '''\
First{{id: fnref-1}}^{[[#fn-1|1]]} claim{{id: fnref-2}}^{[[#fn-2|2]]} and second claim.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]}
{{id: fn-2}}^{[[#fnref-2|2]]} Note **one**
''')

	def testInsertInSectionRefused(self):
		model, buffer = self.setUpModel(ONE_FOOTNOTE)
		before = dump(buffer)

		self.assertIsNone(model.insert(buffer.get_end_iter()))
		self.assertEqual(dump(buffer), before)

	def testInsertIsOneUndoStep(self):
		model, buffer = self.setUpModel(ONE_FOOTNOTE)
		model.insert(buffer.get_iter_at_offset(len('First')))

		buffer.undostack.undo()

		self.assertEqual(dump(buffer), ONE_FOOTNOTE)

	def testBody(self):
		model, buffer = self.setUpModel(TWO_FOOTNOTES)

		self.assertEqual(model.body_tree('1').tostring(), parse('Note **one**').tostring())

		model.set_body('2', parse('New //two// [[Page]]'))

		self.assertEqual(dump(buffer), TWO_FOOTNOTES.replace(' Note two', ' New //two// [[Page]]'))
		self.assertIsNone(model.body_tree('9'))

	def testSetBodyOnEmptyNote(self):
		model, buffer = self.setUpModel(PAGE)
		label = model.insert(buffer.get_iter_at_offset(len('First claim')))

		model.set_body(label, parse('Note **one**\n'))

		self.assertEqual(dump(buffer), ONE_FOOTNOTE)

	def testDelete(self):
		model, buffer = self.setUpModel(TWO_FOOTNOTES)

		model.delete('1')

		self.assertEqual(dump(buffer), '''\
First claim and second claim{{id: fnref-1}}^{[[#fn-1|1]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note two
''')

	def testDeleteLastRemovesSection(self):
		model, buffer = self.setUpModel(ONE_FOOTNOTE)

		model.delete('1')

		self.assertEqual(dump(buffer), PAGE)

	def testRenumberKeepsOrphanNotes(self):
		# Ref 1 deleted by hand: its note stays, numbered after the others
		text = TWO_FOOTNOTES.replace('{{id: fnref-1}}^{[[#fn-1|1]]}', '')
		model, buffer = self.setUpModel(text)

		mapping = model.renumber()

		self.assertEqual(mapping, {'2': '1', '1': '2'})
		self.assertEqual(model.labels(), ['1'])
		self.assertEqual(model.note_labels(), ['1', '2'])
		self.assertEqual(model.body_tree('1').tostring(), parse('Note two').tostring())
		self.assertEqual(model.body_tree('2').tostring(), parse('Note **one**').tostring())

	def testRenumberAddsMissingNote(self):
		text = TWO_FOOTNOTES.replace('{{id: fn-2}}^{[[#fnref-2|2]]} Note two\n', '')
		model, buffer = self.setUpModel(text)

		model.renumber()

		self.assertEqual(dump(buffer), TWO_FOOTNOTES.replace(' Note two', ''))

	def testRenumberRestoresMissingAnchor(self):
		text = ONE_FOOTNOTE.replace('{{id: fnref-1}}', '')
		model, buffer = self.setUpModel(text)

		model.renumber()

		self.assertEqual(dump(buffer), ONE_FOOTNOTE)

	def testRenumberNoChangeIsNoop(self):
		model, buffer = self.setUpModel(TWO_FOOTNOTES)
		buffer.set_modified(False)

		model.renumber()

		self.assertFalse(buffer.get_modified())

	def testMultiLineNote(self):
		text = TWO_FOOTNOTES.replace('Note **one**', 'Note **one**\ncontinued')
		model, buffer = self.setUpModel(text)

		self.assertEqual(model.note_labels(), ['1', '2'])
		self.assertEqual(model.body_tree('1').tostring(), parse('Note **one**\ncontinued').tostring())

	def testNotesTree(self):
		model, buffer = self.setUpModel(TWO_FOOTNOTES)
		notes = TWO_FOOTNOTES.split('**Footnotes**\n')[1]

		self.assertEqual(model.notes_text(), notes)

		model.set_notes_tree(parse(notes.replace('Note two', 'Edited')))

		self.assertEqual(dump(buffer), TWO_FOOTNOTES.replace('Note two', 'Edited'))

	def testRestyleHidesSectionOnly(self):
		model, buffer = self.setUpModel(ONE_FOOTNOTE)
		buffer.set_modified(False)
		tag = lambda: buffer.get_tag_table().lookup(HIDDEN_TAG)

		model.restyle(Section.HIDDEN)

		body_end = buffer.get_iter_at_line(1) # blank line before the marker
		self.assertFalse(body_end.has_tag(tag()))
		self.assertTrue(buffer.get_iter_at_line(2).has_tag(tag()))
		self.assertEqual(model.visible_end().get_offset(), body_end.get_offset())

		model.restyle(Section.SHOWN)

		self.assertFalse(buffer.get_iter_at_line(2).has_tag(tag()))

		# Presentation only: no save, no undo
		self.assertFalse(buffer.get_modified())
		self.assertEqual(dump(buffer), ONE_FOOTNOTE)

		model.restyle(Section.HIDDEN)
		model.unstyle()
		self.assertFalse(buffer.get_iter_at_line(2).has_tag(tag()))

	def testRestyleHidesWholeLinesOnly(self):
		# GTK3 aborts with "Byte index N is off the end of the line" when
		# a line is partly invisible (e.g. a hidden anchor icon mid-line)
		model, buffer = self.setUpModel(ONE_FOOTNOTE)

		for section in (Section.HIDDEN, Section.SHOWN):
			model.restyle(section)
			tag = buffer.get_tag_table().lookup(HIDDEN_TAG)
			for line in range(buffer.get_line_count()):
				iter = buffer.get_iter_at_line(line)
				hidden = set()
				while True:
					hidden.add(iter.has_tag(tag))
					if iter.ends_line() or not iter.forward_char():
						break
				self.assertEqual(len(hidden), 1, 'line %i partly hidden (%s)' % (line, section))

	def testSectionNotInToC(self):
		# A heading or rule would show up in the Table of Contents plugin
		from zim.plugins.tableofcontents import get_headings
		model, buffer = self.setUpModel(PAGE)
		model.insert(buffer.get_iter_at_offset(len('First claim')))

		self.assertEqual(get_headings(buffer, True), [])

	def setUpTocModel(self, text):
		model, buffer = self.setUpModel(with_header(text, TOC_HEADER))
		model.set_header('Footnotes', Toc.LISTED)
		return model, buffer

	def testTocInsertCreatesHeading(self):
		model, buffer = self.setUpModel(PAGE)
		model.set_header('Footnotes', Toc.LISTED)

		model.insert(buffer.get_iter_at_offset(len('First claim')))

		self.assertEqual(dump(buffer), with_header(ONE_FOOTNOTE, TOC_HEADER).replace(' Note **one**', ''))

	def testTocOneHeading(self):
		# Wikipedia style: one entry for the section, none per note
		from zim.plugins.tableofcontents import get_headings
		model, buffer = self.setUpTocModel(TWO_FOOTNOTES)

		headings = [(level, text) for level, text, line, children in get_headings(buffer, True)]
		self.assertEqual(headings, [(2, 'Footnotes')])

	def testTocRead(self):
		model, buffer = self.setUpTocModel(TWO_FOOTNOTES)

		self.assertEqual(model.labels(), ['1', '2'])
		self.assertEqual(model.note_labels(), ['1', '2'])
		self.assertEqual(model.notes_text(), TWO_FOOTNOTES.split(BOLD_HEADER)[1])

	def testTocNoop(self):
		model, buffer = self.setUpTocModel(TWO_FOOTNOTES)
		buffer.set_modified(False)

		model.prune()

		self.assertFalse(buffer.get_modified())

	def testTocDeleteLast(self):
		model, buffer = self.setUpTocModel(ONE_FOOTNOTE)

		model.delete('1')

		self.assertEqual(dump(buffer), PAGE)

	def testTocHeadingStaysVisible(self):
		# The ToC entry must lead somewhere: only anchor line and notes hide
		model, buffer = self.setUpTocModel(ONE_FOOTNOTE)
		tag = buffer.get_tag_table().lookup
		hidden = lambda: [buffer.get_iter_at_line(line).has_tag(tag(HIDDEN_TAG)) for line in (2, 3, 4)]
			# anchor, heading, note

		model.restyle(Section.HIDDEN)
		self.assertEqual(hidden(), [True, False, True])

		model.restyle(Section.SHOWN)
		self.assertEqual(hidden(), [True, False, False])

	def testUpdateHeader(self):
		model, buffer = self.setUpModel(TWO_FOOTNOTES)

		model.set_header('Notes', Toc.LISTED)
		model.update_header()
		self.assertEqual(dump(buffer), with_header(TWO_FOOTNOTES, '{{id: footnotes}}\n===== Notes =====\n'))

		model.set_header('Notes', Toc.UNLISTED)
		model.update_header()
		self.assertEqual(dump(buffer), with_header(TWO_FOOTNOTES, '{{id: footnotes}}**Notes**\n'))

	def testPruneUpdatesHeader(self):
		model, buffer = self.setUpModel(TWO_FOOTNOTES)
		model.set_header('Notes', Toc.UNLISTED)

		model.prune()

		self.assertEqual(dump(buffer), with_header(TWO_FOOTNOTES, '{{id: footnotes}}**Notes**\n'))

	def assertRoundTrip(self, buffer, labels):
		# What zim saves must load back with the same footnotes
		model, reloaded = self.setUpModel(dump(buffer))
		self.assertEqual(model.labels(), labels)
		self.assertEqual(model.note_labels(), labels)
		self.assertEqual(dump(reloaded), dump(buffer))

	def testInsertAfterLinkKeepsLink(self):
		# zim saves an anchor right after a link inside that link:
		# "[[Page{{id: fnref-1}}]]" would break the link target
		model, buffer = self.setUpModel('See [[Page]] here.\n')

		model.insert(buffer.get_iter_at_offset(len('See Page')))

		self.assertIn('[[Page]]' + ZWSP + '{{id: fnref-1}}', dump(buffer))
		self.assertRoundTrip(buffer, ['1'])

	def testAdjacentFootnotesRoundTrip(self):
		model, buffer = self.setUpModel(PAGE)
		model.insert(buffer.get_iter_at_offset(len('First claim')))
		start, end = model.ref_bounds('1')

		model.insert(end) # right behind footnote 1

		self.assertRoundTrip(buffer, ['1', '2'])

	def testPruneSeparatesAnchorFromLink(self):
		# Manual edits can put a link right before a reference
		model, buffer = self.setUpModel(ONE_FOOTNOTE.replace('First claim', 'First [[claim]]'))

		model.prune()

		self.assertIn('[[claim]]' + ZWSP + '{{id: fnref-1}}', dump(buffer))
		self.assertRoundTrip(buffer, ['1'])

	def testPruneDeletesNoteOfDeletedRef(self):
		text = TWO_FOOTNOTES.replace('{{id: fnref-1}}^{[[#fn-1|1]]}', '')
		model, buffer = self.setUpModel(text)

		model.prune()

		self.assertEqual(dump(buffer), ONE_FOOTNOTE_SECOND)

	def testPruneRemovesStrayAnchor(self):
		# User deleted the number "1" but left its anchor icon
		text = TWO_FOOTNOTES.replace('^{[[#fn-1|1]]}', '')
		model, buffer = self.setUpModel(text)

		model.prune()

		self.assertEqual(dump(buffer), ONE_FOOTNOTE_SECOND)

	def testPruneNoopWhenConsistent(self):
		model, buffer = self.setUpModel(TWO_FOOTNOTES)
		buffer.set_modified(False)

		model.prune()

		self.assertFalse(buffer.get_modified())

	def testRepeatCitationSharesNote(self):
		model, buffer = self.setUpModel(PASTED_TWICE)

		model.renumber()

		self.assertEqual(dump(buffer), CITED_TWICE)

	def testRepeatCitationRead(self):
		model, buffer = self.setUpModel(CITED_TWICE)

		self.assertEqual(model.labels(), ['1', '1'])
		self.assertEqual(model.note_labels(), ['1'])
		self.assertEqual(model.body_text('1'), 'Note **one**')

	def testRepeatCitationNoop(self):
		model, buffer = self.setUpModel(CITED_TWICE)
		buffer.set_modified(False)

		model.prune()

		self.assertFalse(buffer.get_modified())

	def testInsertBeforeRepeat(self):
		model, buffer = self.setUpModel(CITED_TWICE)

		model.insert(buffer.get_iter_at_offset(len('First')))

		self.assertEqual(dump(buffer), '''\
First{{id: fnref-1}}^{[[#fn-1|1]]} claim{{id: fnref-2}}^{[[#fn-2|2]]} and second claim{{id: fnref-2-2}}^{[[#fn-2|2]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]}
{{id: fn-2}}^{2 [[#fnref-2|a]] [[#fnref-2-2|b]]} Note **one**
''')

	def testPruneSecondCitation(self):
		model, buffer = self.setUpModel(CITED_TWICE.replace('{{id: fnref-1-2}}^{[[#fn-1|1]]}', ''))

		model.prune()

		self.assertEqual(dump(buffer), ONE_FOOTNOTE)

	def testPruneFirstCitation(self):
		model, buffer = self.setUpModel(CITED_TWICE.replace('{{id: fnref-1}}^{[[#fn-1|1]]}', ''))

		model.prune()

		self.assertEqual(dump(buffer), ONE_FOOTNOTE_SECOND.replace('Note two', 'Note **one**'))

	def testDeleteAllCitations(self):
		model, buffer = self.setUpModel(CITED_TWICE)

		model.delete('1')

		self.assertEqual(dump(buffer), PAGE)


from gi.repository import Gdk, Gtk

from tests.mainwindow import setUpMainWindow

from zim.plugins import PluginManager, find_extension

from zim.plugins.footnotes import FootnotesPageViewExtension, HIDE_PREF, TITLE_PREF, TOC_PREF


def press(view, keyval, state):
	'''Send a key press to C{view}, returns whether it was handled'''
	from gi.repository import Gdk
	event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
	event.key.keyval = keyval
	event.key.state = state
	return view.emit('key-press-event', event)


def focus_in(widget):
	'''Tell C{widget} it got the keyboard focus, like a click on it'''
	from gi.repository import Gdk
	event = Gdk.Event.new(Gdk.EventType.FOCUS_CHANGE)
	event.focus_change.in_ = True
	widget.emit('focus-in-event', event)


def user_type(buffer, text):
	'''Insert C{text} at the cursor like a keystroke would'''
	with buffer.user_action:
		buffer.insert_at_cursor(text)


@tests.slowTest
class TestExtension(tests.TestCase):

	def setUpWindow(self, text):
		self.plugin = PluginManager.load_plugin('footnotes')
		self.plugin.preferences[TITLE_PREF] = 'Footnotes'
		self.plugin.preferences[TOC_PREF] = False
		notebook = self.setUpNotebook(content={'Test': text})
		window = setUpMainWindow(notebook)
		ext = find_extension(window.pageview, FootnotesPageViewExtension)
		buffer = window.pageview.textview.get_buffer()
		return window, ext, buffer

	def testInsertOpensBalloon(self):
		window, ext, buffer = self.setUpWindow(PAGE)
		buffer.place_cursor(buffer.get_iter_at_offset(len('First claim')))

		ext.insert_footnote()

		popover = ext._popover
		self.assertIsNotNone(popover)
		self.assertEqual(popover.label, '1')

		# Cursor continues after the reference
		self.assertEqual(ext._model.label_at(buffer.get_insert_iter()), None)
		cursor = buffer.get_insert_iter()
		cursor.backward_char()
		self.assertEqual(ext._model.label_at(cursor), '1')

		# Text typed after the reference is plain, not superscript
		self.assertEqual(buffer.get_editmode(), [])

		# Typing in the balloon writes the note
		user_type(popover.view.get_buffer(), 'Note **one**')
		self.assertEqual(ext._model.body_text('1'), 'Note **one**')
		self.assertEqual(buffer.get_editmode(), []) # write-back keeps it

	def testInsertShortcutUnset(self):
		# Listed in Preferences > Key bindings, but without a default key
		self.setUpWindow(PAGE)
		entries = []

		def visit(data, path, key, mods, changed):
			if path.endswith('/insert_footnote'):
				entries.append((key, mods))

		Gtk.AccelMap.foreach(None, visit)
		self.assertEqual(entries, [(0, 0)])

	def testClickRefOpensBalloon(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)

		window.pageview.activate_link('#fn-2')

		self.assertEqual(ext._popover.label, '2')
		self.assertEqual(dump(ext._popover.view.get_buffer()), 'Note two')

	def testOtherLinksUntouched(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)

		self.assertIsNone(ext.on_activate_link(window.pageview, '#fnref-1', {}))
		self.assertIsNone(ext.on_activate_link(window.pageview, 'Page', {}))
		self.assertIsNone(ext._popover)

	def testDeleteFromBalloon(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		window.pageview.activate_link('#fn-1')

		ext._popover.emit('delete-note')

		self.assertIsNone(ext._popover)
		self.assertEqual(ext._model.labels(), ['1'])
		self.assertEqual(ext._model.body_text('1'), 'Note two')

	def testPaneMirrorsNotes(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		pane = ext.pane.view.get_buffer()
		notes = TWO_FOOTNOTES.split('**Footnotes**\n')[1]

		self.assertEqual(dump(pane), notes)

		# Pane edit goes to the page
		pane.place_cursor(pane.get_end_iter())
		user_type(pane, 'tail')
		self.assertEqual(ext._model.note_labels(), ['1', '2'])
		self.assertEqual(ext._model.body_text('2'), 'Note two\ntail')

		# Undo in the editor comes back to the pane
		buffer.undostack.undo()
		tests.gtk_process_events()
		self.assertEqual(dump(ext.pane.view.get_buffer()), notes)

	def testPaneBacklinkScrollsToRef(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		buffer.place_cursor(buffer.get_start_iter())

		ext.on_note_link_clicked(ext.pane.view, {'href': '#fnref-2'})

		cursor = buffer.get_insert_iter()
		cursor.backward_char()
		self.assertEqual(ext._model.label_at(cursor), '2')

	def testBacklinkPerCitation(self):
		window, ext, buffer = self.setUpWindow(CITED_TWICE)
		first_end = len('First claim') + 2 # anchor + "1"
		second_end = first_end + len(' and second claim') + 2

		ext.on_note_link_clicked(ext.pane.view, {'href': '#fnref-1-2'})
		self.assertEqual(buffer.get_insert_iter().get_offset(), second_end)

		ext.on_note_link_clicked(ext.pane.view, {'href': '#fnref-1'})
		self.assertEqual(buffer.get_insert_iter().get_offset(), first_end)

	def testPasteCitesNoteAgain(self):
		# Copy-paste of a reference cites the same note again; the notes
		# update at once, in the same undo step as the paste
		window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)
		textview = window.pageview.textview
		start = len('First claim')
		buffer.select_range(buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(start + 2))
		textview.emit('copy-clipboard')

		buffer.place_cursor(buffer.get_iter_at_offset(start + 2 + len(' and second claim')))
		textview.emit('paste-clipboard')

		self.assertEqual(dump(buffer), CITED_TWICE)

		buffer.undostack.undo()
		self.assertEqual(dump(buffer), ONE_FOOTNOTE)

		buffer.undostack.redo()
		self.assertEqual(dump(buffer), CITED_TWICE)

	def testHeaderPreferences(self):
		# Title and ToC listing apply to the open page at once
		window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)

		self.plugin.preferences[TITLE_PREF] = 'Notes'
		self.assertEqual(dump(buffer), with_header(ONE_FOOTNOTE, '{{id: footnotes}}**Notes**\n'))

		self.plugin.preferences[TOC_PREF] = True
		self.assertEqual(dump(buffer), with_header(ONE_FOOTNOTE, '{{id: footnotes}}\n===== Notes =====\n'))

		self.plugin.preferences[TITLE_PREF] = '  ' # blank: default title
		self.assertEqual(dump(buffer), with_header(ONE_FOOTNOTE, TOC_HEADER))

		self.plugin.preferences[TOC_PREF] = False

	def testTitleAfterBalloonEdit(self):
		# Regression: reloading the pane synchronously here hung in GTK
		window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)
		ext.show_note('1')
		user_type(ext._popover.view.get_buffer(), 'x')

		self.plugin.preferences[TITLE_PREF] = 'Notes'

		self.assertIn('{{id: footnotes}}**Notes**', dump(buffer))

	def testHideSectionPreference(self):
		window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)
		section = buffer.get_iter_at_line(2)
		hidden = lambda: section.has_tag(buffer.get_tag_table().lookup('zim-footnotes-hidden'))

		self.assertTrue(hidden())

		self.plugin.preferences[HIDE_PREF] = False
		self.assertFalse(hidden())

		self.plugin.preferences[HIDE_PREF] = True
		self.assertTrue(hidden())

	def testCursorKeptOutOfHiddenSection(self):
		window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)

		buffer.place_cursor(buffer.get_end_iter())
		tests.gtk_process_events()

		self.assertEqual(buffer.get_insert_iter().get_offset(), buffer.get_iter_at_line(1).get_offset())

	def testRemovePluginUnstyles(self):
		window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)
		tag = buffer.get_tag_table().lookup('zim-footnotes-hidden')
		section = buffer.get_iter_at_line(2)
		self.assertTrue(section.has_tag(tag))

		PluginManager.remove_plugin('footnotes')

		self.assertFalse(section.has_tag(tag))
		with self.assertRaises(ValueError):
			find_extension(window.pageview, FootnotesPageViewExtension)

	def testPaneShortcuts(self):
		# zim binds these to the editor only; the pane must handle them
		from gi.repository import Gdk
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		view = ext.pane.view
		pane = view.get_buffer()
		start = pane.get_start_iter().forward_search('two', 0, None)
		pane.select_range(*start)

		self.assertTrue(press(view, Gdk.KEY_b, Gdk.ModifierType.CONTROL_MASK))
		self.assertEqual(ext._model.body_text('2'), 'Note **two**')

		self.assertTrue(press(view, Gdk.KEY_z, Gdk.ModifierType.CONTROL_MASK))
		tests.gtk_process_events()
		self.assertEqual(dump(buffer), TWO_FOOTNOTES)
		self.assertEqual(ext._model.body_text('2'), 'Note two')

		self.assertTrue(press(view, Gdk.KEY_Z, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK))
		self.assertEqual(ext._model.body_text('2'), 'Note **two**')

	def testHiddenSectionHidesRuleWidget(self):
		# The rule is a child widget; the invisible tag alone leaves it drawn
		window, ext, buffer = self.setUpWindow(RULE_IN_NOTE)
		anchor = buffer.get_iter_at_line(5).get_child_anchor()
		widgets = anchor.get_widgets()
		self.assertEqual(len(widgets), 1)

		window.show_all() # zim does this after loading the page
		self.assertFalse(widgets[0].get_visible())

		self.plugin.preferences[HIDE_PREF] = False
		self.assertTrue(widgets[0].get_visible())

		self.plugin.preferences[HIDE_PREF] = True
		window.show_all()
		self.assertFalse(widgets[0].get_visible())

		PluginManager.remove_plugin('footnotes')
		window.show_all()
		self.assertTrue(widgets[0].get_visible())

	def deleteFirstRef(self, buffer):
		start = buffer.get_iter_at_offset(len('First claim'))
		end = buffer.get_iter_at_offset(len('First claim') + 2) # anchor + "1"
		with buffer.user_action:
			buffer.delete(start, end)
		tests.gtk_process_events()

	def testSaveRenumbersAfterDelete(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		deleted = TWO_FOOTNOTES.replace('{{id: fnref-1}}^{[[#fn-1|1]]}', '')

		self.deleteFirstRef(buffer)
		self.assertEqual(dump(buffer), deleted) # untouched until saved

		window.pageview.save_changes()

		self.assertEqual(dump(buffer), ONE_FOOTNOTE_SECOND)
		self.assertIn(ONE_FOOTNOTE_SECOND, window.pageview.page.source_file.read())
		tests.gtk_process_events()
		self.assertEqual(dump(ext.pane.view.get_buffer()), '{{id: fn-1}}^{[[#fnref-1|1]]} Note two\n')

		# Undo is not redone by the next save
		buffer.undostack.undo()
		window.pageview.save_changes()
		self.assertEqual(dump(buffer), deleted)
		buffer.undostack.undo()
		self.assertEqual(dump(buffer), TWO_FOOTNOTES)

	def testCutPasteBeforeSaveKeepsNote(self):
		# Moving a reference: its note must survive until it is pasted
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		ref = '{{id: fnref-1}}^{[[#fn-1|1]]}'

		self.deleteFirstRef(buffer)
		end = buffer.get_iter_at_offset(len('First claim and second claim'))
		buffer.insert_parsetree(end, parse(ref))
		window.pageview.save_changes()

		self.assertEqual(dump(buffer), '''\
First claim and second claim{{id: fnref-1}}^{[[#fn-1|1]]}\u200b{{id: fnref-2}}^{[[#fn-2|2]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
{{id: fn-2}}^{[[#fnref-2|2]]} Note two
''')

	def testOpeningPageDoesNotRepair(self):
		# Cleanup follows user edits only; opening must not modify a page
		text = TWO_FOOTNOTES.replace('{{id: fnref-1}}^{[[#fn-1|1]]}', '')
		window, ext, buffer = self.setUpWindow(text)
		tests.gtk_process_events()

		self.assertEqual(dump(buffer), text)

	def openBalloonWithSelection(self, window, ext, label, word):
		window.pageview.activate_link('#fn-' + label)
		balloon = ext._popover.view.get_buffer()
		balloon.select_range(*balloon.get_start_iter().forward_search(word, 0, None))
		return balloon

	def testToolbarFormatsBalloon(self):
		# Toolbar toggles and Format menu items call the editor's actions
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		self.openBalloonWithSelection(window, ext, '2', 'two')

		window.pageview.toggle_format_strike(True) # toolbar toggle button
		self.assertEqual(ext._model.body_text('2'), 'Note ~~two~~')

		window.pageview.apply_format_emphasis() # Format menu item
		self.assertEqual(ext._model.body_text('2'), 'Note //~~two~~//')
		self.assertEqual(dump(buffer).split('\n')[0], TWO_FOOTNOTES.split('\n')[0]) # editor text untouched

	def testFormatsEditorWithoutBalloon(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		buffer.select_range(*buffer.get_start_iter().forward_search('First', 0, None))

		window.pageview.apply_format_strong()

		self.assertTrue(dump(buffer).startswith('**First**'))

	def testToolbarShowsBalloonStyle(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		balloon = self.openBalloonWithSelection(window, ext, '1', 'one')

		balloon.place_cursor(balloon.get_start_iter().forward_search('on', 0, None)[1])
		self.assertTrue(window.pageview.toggle_format_strong.get_active())

		ext.close_note() # back to the editor's style at its cursor
		self.assertFalse(window.pageview.toggle_format_strong.get_active())

	def testBalloonStaysOpenOutside(self):
		# Not modal: clicks on the toolbar or into the page keep it open
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		window.pageview.activate_link('#fn-1')

		self.assertFalse(ext._popover.get_modal())

		focus_in(window.pageview.textview)
		self.assertIsNotNone(ext._popover)

	def testBalloonCloseButton(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		window.pageview.activate_link('#fn-1')

		ext._popover._close_button.clicked()

		self.assertIsNone(ext._popover)
		self.assertEqual(dump(buffer), TWO_FOOTNOTES) # closing deletes nothing

	def testBalloonEscape(self):
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		window.pageview.activate_link('#fn-1')

		self.assertTrue(press(ext._popover, Gdk.KEY_Escape, 0))

		self.assertIsNone(ext._popover)

	def testBalloonDeleteButtonIsNotTheCross(self):
		# The top right cross closes; delete is a separate trash button
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		window.pageview.activate_link('#fn-1')
		popover = ext._popover

		self.assertEqual(popover._close_button.get_image().get_icon_name()[0], 'window-close-symbolic')
		self.assertEqual(popover._delete_button.get_image().get_icon_name()[0], 'user-trash-symbolic')

	def testFormatsFollowFocus(self):
		# Balloon open but the user typed in the page: format the page
		window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
		self.openBalloonWithSelection(window, ext, '2', 'two')
		buffer.select_range(*buffer.get_start_iter().forward_search('First', 0, None))

		focus_in(window.pageview.textview)
		window.pageview.apply_format_strong()
		self.assertTrue(dump(buffer).startswith('**First**'))
		self.assertEqual(ext._model.body_text('2'), 'Note two')

		focus_in(ext._popover.view)
		window.pageview.apply_format_strong()
		self.assertEqual(ext._model.body_text('2'), 'Note **two**')
