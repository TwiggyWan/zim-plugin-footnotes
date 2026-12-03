# Footnotes plugin for zim, see zim issue #269.
#
# Storage (introt): notes live in a plain "Footnotes" section at the end
# of the page, linked with anchors, so pages stay valid zim markup and
# export without this plugin. See model.py for the format.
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

from gi.repository import GLib

from zim.actions import action
from zim.plugins import PluginClass

from zim.gui.pageview import PageViewExtension
from zim.gui.widgets import BOTTOM_PANE, PANE_POSITIONS

from .model import FootnoteModel, Section, label_from_href, label_from_backlink, note_anchor
from .widgets import FootnotesPane, NotePopover


INSERT_ACCEL = '<Primary><Alt>F'
PANE_PREF = 'pane'
HIDE_PREF = 'hide_section'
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

	@action(_('_Footnote'), accelerator=INSERT_ACCEL, menuhints='insert') # T: menu item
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
		self._model = FootnoteModel(buffer)
		self._buffer_handlers = (
			buffer.connect('changed', lambda b: self._schedule_refresh()),
			buffer.connect_after('mark-set', self.on_mark_set),
		)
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

	def on_preferences_changed(self, preferences):
		self._refresh()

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
		'''Backlinks jump to the reference, other links open as usual'''
		href = link['href'] if isinstance(link, dict) else link
		label = label_from_backlink(href)
		if label is None:
			self.pageview.activate_link(link)
			return

		self.goto_ref(label)

	def goto_ref(self, label):
		'''Scroll the editor to the reference for C{label}'''
		bounds = self._model.ref_bounds(label) if self._model else None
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
