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

from gi.repository import GObject
from gi.repository import Gtk
from gi.repository import Gdk

from zim.gui.widgets import WindowSidePaneWidget, ScrolledWindow, StatusPage
from zim.gui.pageview.textbuffer import TextBuffer
from zim.gui.pageview.textview import TextView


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
