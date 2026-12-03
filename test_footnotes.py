# Tests for the footnotes plugin, run with ./run_tests.py

import tests

from tests.pageview import setUpPageView

from zim.formats import get_format

from zim.plugins.footnotes.model import FootnoteModel, Section, HIDDEN_TAG, label_from_href


WIKI = 'wiki'

PAGE = 'First claim and second claim.\n'

ONE_NOTE = '''\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim.

--------------------
==== Footnotes ====
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
'''

TWO_NOTES = '''\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim{{id: fnref-2}}^{[[#fn-2|2]]}.

--------------------
==== Footnotes ====
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
{{id: fn-2}}^{[[#fnref-2|2]]} Note two
'''


def dump(buffer):
	return ''.join(get_format(WIKI).Dumper().dump(buffer.get_parsetree()))


def parse(text):
	return get_format(WIKI).Parser().parse(text)


class TestModel(tests.TestCase):

	def setUpModel(self, text):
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

--------------------
==== Footnotes ====
{{id: fn-1}}^{[[#fnref-1|1]]}
''')

	def testInsertBeforeRenumbers(self):
		# "Note one" must follow its ref when a new ref is put before it
		model, buffer = self.setUpModel(ONE_NOTE)
		iter = buffer.get_iter_at_offset(len('First'))

		label = model.insert(iter)

		self.assertEqual(label, '1')
		self.assertEqual(model.labels(), ['1', '2'])
		self.assertEqual(dump(buffer), '''\
First{{id: fnref-1}}^{[[#fn-1|1]]} claim{{id: fnref-2}}^{[[#fn-2|2]]} and second claim.

--------------------
==== Footnotes ====
{{id: fn-1}}^{[[#fnref-1|1]]}
{{id: fn-2}}^{[[#fnref-2|2]]} Note **one**
''')

	def testInsertInSectionRefused(self):
		model, buffer = self.setUpModel(ONE_NOTE)
		before = dump(buffer)

		self.assertIsNone(model.insert(buffer.get_end_iter()))
		self.assertEqual(dump(buffer), before)

	def testInsertIsOneUndoStep(self):
		model, buffer = self.setUpModel(ONE_NOTE)
		model.insert(buffer.get_iter_at_offset(len('First')))

		buffer.undostack.undo()

		self.assertEqual(dump(buffer), ONE_NOTE)

	def testBody(self):
		model, buffer = self.setUpModel(TWO_NOTES)

		self.assertEqual(model.body_tree('1').tostring(), parse('Note **one**').tostring())

		model.set_body('2', parse('New //two// [[Page]]'))

		self.assertEqual(dump(buffer), TWO_NOTES.replace(' Note two', ' New //two// [[Page]]'))
		self.assertIsNone(model.body_tree('9'))

	def testSetBodyOnEmptyNote(self):
		model, buffer = self.setUpModel(PAGE)
		label = model.insert(buffer.get_iter_at_offset(len('First claim')))

		model.set_body(label, parse('Note **one**\n'))

		self.assertEqual(dump(buffer), ONE_NOTE)

	def testDelete(self):
		model, buffer = self.setUpModel(TWO_NOTES)

		model.delete('1')

		self.assertEqual(dump(buffer), '''\
First claim and second claim{{id: fnref-1}}^{[[#fn-1|1]]}.

--------------------
==== Footnotes ====
{{id: fn-1}}^{[[#fnref-1|1]]} Note two
''')

	def testDeleteLastRemovesSection(self):
		model, buffer = self.setUpModel(ONE_NOTE)

		model.delete('1')

		self.assertEqual(dump(buffer), PAGE)

	def testRenumberKeepsOrphanNotes(self):
		# Ref 1 deleted by hand: its note stays, numbered after the others
		text = TWO_NOTES.replace('{{id: fnref-1}}^{[[#fn-1|1]]}', '')
		model, buffer = self.setUpModel(text)

		mapping = model.renumber()

		self.assertEqual(mapping, {'2': '1', '1': '2'})
		self.assertEqual(model.labels(), ['1'])
		self.assertEqual(model.note_labels(), ['1', '2'])
		self.assertEqual(model.body_tree('1').tostring(), parse('Note two').tostring())
		self.assertEqual(model.body_tree('2').tostring(), parse('Note **one**').tostring())

	def testRenumberAddsMissingNote(self):
		text = TWO_NOTES.replace('{{id: fn-2}}^{[[#fnref-2|2]]} Note two\n', '')
		model, buffer = self.setUpModel(text)

		model.renumber()

		self.assertEqual(dump(buffer), TWO_NOTES.replace(' Note two', ''))

	def testRenumberRestoresMissingAnchor(self):
		text = ONE_NOTE.replace('{{id: fnref-1}}', '')
		model, buffer = self.setUpModel(text)

		model.renumber()

		self.assertEqual(dump(buffer), ONE_NOTE)

	def testRenumberNoChangeIsNoop(self):
		model, buffer = self.setUpModel(TWO_NOTES)
		buffer.set_modified(False)

		model.renumber()

		self.assertFalse(buffer.get_modified())

	def testMultiLineNote(self):
		text = TWO_NOTES.replace('Note **one**', 'Note **one**\ncontinued')
		model, buffer = self.setUpModel(text)

		self.assertEqual(model.note_labels(), ['1', '2'])
		self.assertEqual(model.body_tree('1').tostring(), parse('Note **one**\ncontinued').tostring())

	def testNotesTree(self):
		model, buffer = self.setUpModel(TWO_NOTES)
		notes = TWO_NOTES.split('==== Footnotes ====\n')[1]

		self.assertEqual(model.notes_text(), notes)

		model.set_notes_tree(parse(notes.replace('Note two', 'Edited')))

		self.assertEqual(dump(buffer), TWO_NOTES.replace('Note two', 'Edited'))

	def testRestyleHidesSectionOnly(self):
		model, buffer = self.setUpModel(ONE_NOTE)
		buffer.set_modified(False)
		tag = lambda: buffer.get_tag_table().lookup(HIDDEN_TAG)

		model.restyle(Section.HIDDEN)

		body_end = buffer.get_iter_at_line(1) # blank line before the rule
		self.assertFalse(body_end.has_tag(tag()))
		self.assertTrue(buffer.get_iter_at_line(2).has_tag(tag()))
		self.assertEqual(model.visible_end().get_offset(), body_end.get_offset())

		model.restyle(Section.SHOWN)

		self.assertFalse(buffer.get_iter_at_line(2).has_tag(tag()))

		# Presentation only: no save, no undo
		self.assertFalse(buffer.get_modified())
		self.assertEqual(dump(buffer), ONE_NOTE)

		model.restyle(Section.HIDDEN)
		model.unstyle()
		self.assertFalse(buffer.get_iter_at_line(2).has_tag(tag()))

	def testRestyleHidesWholeLinesOnly(self):
		# GTK3 aborts with "Byte index N is off the end of the line" when
		# a line is partly invisible (e.g. a hidden anchor icon mid-line)
		model, buffer = self.setUpModel(ONE_NOTE)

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


from tests.mainwindow import setUpMainWindow

from zim.plugins import PluginManager, find_extension

from zim.plugins.footnotes import FootnotesPageViewExtension, HIDE_PREF


def press(view, keyval, state):
	'''Send a key press to C{view}, returns whether it was handled'''
	from gi.repository import Gdk
	event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
	event.key.keyval = keyval
	event.key.state = state
	return view.emit('key-press-event', event)


def user_type(buffer, text):
	'''Insert C{text} at the cursor like a keystroke would'''
	with buffer.user_action:
		buffer.insert_at_cursor(text)


@tests.slowTest
class TestExtension(tests.TestCase):

	def setUpWindow(self, text):
		self.plugin = PluginManager.load_plugin('footnotes')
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

	def testClickRefOpensBalloon(self):
		window, ext, buffer = self.setUpWindow(TWO_NOTES)

		window.pageview.activate_link('#fn-2')

		self.assertEqual(ext._popover.label, '2')
		self.assertEqual(dump(ext._popover.view.get_buffer()), 'Note two')

	def testOtherLinksUntouched(self):
		window, ext, buffer = self.setUpWindow(TWO_NOTES)

		self.assertIsNone(ext.on_activate_link(window.pageview, '#fnref-1', {}))
		self.assertIsNone(ext.on_activate_link(window.pageview, 'Page', {}))
		self.assertIsNone(ext._popover)

	def testDeleteFromBalloon(self):
		window, ext, buffer = self.setUpWindow(TWO_NOTES)
		window.pageview.activate_link('#fn-1')

		ext._popover.emit('delete-note')

		self.assertIsNone(ext._popover)
		self.assertEqual(ext._model.labels(), ['1'])
		self.assertEqual(ext._model.body_text('1'), 'Note two')

	def testPaneMirrorsNotes(self):
		window, ext, buffer = self.setUpWindow(TWO_NOTES)
		pane = ext.pane.view.get_buffer()
		notes = TWO_NOTES.split('==== Footnotes ====\n')[1]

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
		window, ext, buffer = self.setUpWindow(TWO_NOTES)
		buffer.place_cursor(buffer.get_start_iter())

		ext.on_note_link_clicked(ext.pane.view, {'href': '#fnref-2'})

		cursor = buffer.get_insert_iter()
		cursor.backward_char()
		self.assertEqual(ext._model.label_at(cursor), '2')

	def testHideSectionPreference(self):
		window, ext, buffer = self.setUpWindow(ONE_NOTE)
		section = buffer.get_iter_at_line(2)
		hidden = lambda: section.has_tag(buffer.get_tag_table().lookup('zim-footnotes-hidden'))

		self.assertTrue(hidden())

		self.plugin.preferences[HIDE_PREF] = False
		self.assertFalse(hidden())

		self.plugin.preferences[HIDE_PREF] = True
		self.assertTrue(hidden())

	def testCursorKeptOutOfHiddenSection(self):
		window, ext, buffer = self.setUpWindow(ONE_NOTE)

		buffer.place_cursor(buffer.get_end_iter())
		tests.gtk_process_events()

		self.assertEqual(buffer.get_insert_iter().get_offset(), buffer.get_iter_at_line(1).get_offset())

	def testRemovePluginUnstyles(self):
		window, ext, buffer = self.setUpWindow(ONE_NOTE)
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
		window, ext, buffer = self.setUpWindow(TWO_NOTES)
		view = ext.pane.view
		pane = view.get_buffer()
		start = pane.get_start_iter().forward_search('two', 0, None)
		pane.select_range(*start)

		self.assertTrue(press(view, Gdk.KEY_b, Gdk.ModifierType.CONTROL_MASK))
		self.assertEqual(ext._model.body_text('2'), 'Note **two**')

		self.assertTrue(press(view, Gdk.KEY_z, Gdk.ModifierType.CONTROL_MASK))
		tests.gtk_process_events()
		self.assertEqual(dump(buffer), TWO_NOTES)
		self.assertEqual(ext._model.body_text('2'), 'Note two')

		self.assertTrue(press(view, Gdk.KEY_Z, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK))
		self.assertEqual(ext._model.body_text('2'), 'Note **two**')

	def testHiddenSectionHidesRuleWidget(self):
		# The rule is a child widget; the invisible tag alone leaves it drawn
		window, ext, buffer = self.setUpWindow(ONE_NOTE)
		anchor = buffer.get_iter_at_line(2).get_child_anchor()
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
