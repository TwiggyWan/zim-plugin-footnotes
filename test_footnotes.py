# Tests for the footnotes plugin, cf. README.md for how to run it.

import tests

from tests.pageview import setUpPageView

from zim.formats import get_format

from zim.plugins.footnotes import (
    FootnoteModel,
    Section,
    Toc,
    Header,
    HIDDEN_TAG,
    label_from_href,
)

# strings to generate the test cases
WIKI = "wiki"  # wiki name

ZWSP = "\u200b"  # zero width space: https://unicode-explorer.com/c/200B

PAGE = "First claim and second claim.\n"  # zim page text body

#
ONE_FOOTNOTE = """\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
"""

TWO_FOOTNOTES = """\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim{{id: fnref-2}}^{[[#fn-2|2]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
{{id: fn-2}}^{[[#fnref-2|2]]} Note two
"""

ONE_FOOTNOTE_SECOND = """\
First claim and second claim{{id: fnref-1}}^{[[#fn-1|1]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note two
"""

# Wikipedia style: a second citation of note 1, backlinks "a" and "b"
CITED_TWICE = """\
First claim{{id: fnref-1}}^{[[#fn-1|1]]} and second claim{{id: fnref-1-2}}^{[[#fn-1|1]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{1 [[#fnref-1|a]] [[#fnref-1-2|b]]} Note **one**
"""

# Citation 1 copy-pasted after "second claim", before any refresh
PASTED_TWICE = ONE_FOOTNOTE.replace(
    "second claim.", "second claim{{id: fnref-1}}^{[[#fn-1|1]]}."
)

# Section headers: bold title (default), or a heading listed in the ToC
# on a line of its own after the anchor
BOLD_HEADER = "{{id: footnotes}}**Footnotes**\n"
TOC_HEADER = "{{id: footnotes}}\n===== Footnotes =====\n"


def with_header(text, header):
    """C{text} with its section header replaced by C{header}"""
    return text.replace(BOLD_HEADER, header)


RULE_IN_NOTE = TWO_FOOTNOTES + "--------------------\n"  # rule line ends note 2


def dump(buffer):
    return "".join(get_format(WIKI).Dumper().dump(buffer.get_parsetree()))


def parse(text):
    return get_format(WIKI).Parser().parse(text)


class TestModel(tests.TestCase):

    def setUpModel(self, text):
        # cf zim-desktop-wiki/tests/pageview.py
        pageview = setUpPageView(self.setUpNotebook(), text)
        buffer = pageview.textview.get_buffer()
        return FootnoteModel(buffer), buffer

    def testInsertCreatesSection(self):
        for header, markup in (
            (Header("Footnotes", Toc.UNLISTED), BOLD_HEADER),
            (Header("Footnotes", Toc.LISTED), TOC_HEADER),
        ):
            model, buffer = self.setUpModel(PAGE)
            model.set_header(header)

            self.assertEqual(
                model.insert(buffer.get_iter_at_offset(len("First claim"))), "1"
            )
            self.assertEqual(
                dump(buffer),
                with_header(ONE_FOOTNOTE, markup).replace(" Note **one**", ""),
            )

    def testInsertBeforeRenumbers(self):
        # "Note one" must follow its ref when a new ref is put before it
        model, buffer = self.setUpModel(ONE_FOOTNOTE)
        iter = buffer.get_iter_at_offset(len("First"))

        label = model.insert(iter)

        self.assertEqual(label, "1")
        self.assertEqual(model.labels(), ["1", "2"])
        self.assertEqual(
            dump(buffer),
            """\
First{{id: fnref-1}}^{[[#fn-1|1]]} claim{{id: fnref-2}}^{[[#fn-2|2]]} and second claim.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]}
{{id: fn-2}}^{[[#fnref-2|2]]} Note **one**
""",
        )

    def testInsertInSectionRefused(self):
        model, buffer = self.setUpModel(ONE_FOOTNOTE)
        before = dump(buffer)

        self.assertIsNone(model.insert(buffer.get_end_iter()))
        self.assertEqual(dump(buffer), before)

    def testInsertIsOneUndoStep(self):
        model, buffer = self.setUpModel(ONE_FOOTNOTE)
        model.insert(buffer.get_iter_at_offset(len("First")))

        buffer.undostack.undo()

        self.assertEqual(dump(buffer), ONE_FOOTNOTE)

    def testBody(self):
        model, buffer = self.setUpModel(TWO_FOOTNOTES)

        self.assertEqual(
            model.body_tree("1").tostring(), parse("Note **one**").tostring()
        )

        model.set_body("2", parse("New //two// [[Page]]"))

        self.assertEqual(
            dump(buffer), TWO_FOOTNOTES.replace(" Note two", " New //two// [[Page]]")
        )
        self.assertIsNone(model.body_tree("9"))

    def testSetBodyOnEmptyNote(self):
        model, buffer = self.setUpModel(PAGE)
        label = model.insert(buffer.get_iter_at_offset(len("First claim")))

        model.set_body(label, parse("Note **one**\n"))

        self.assertEqual(dump(buffer), ONE_FOOTNOTE)

    def testDelete(self):
        model, buffer = self.setUpModel(TWO_FOOTNOTES)

        model.delete("1")

        self.assertEqual(
            dump(buffer),
            """\
First claim and second claim{{id: fnref-1}}^{[[#fn-1|1]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note two
""",
        )

    def testDeleteLastRemovesSection(self):
        for text in (ONE_FOOTNOTE, CITED_TWICE, with_header(ONE_FOOTNOTE, TOC_HEADER)):
            model, buffer = self.setUpModel(text)

            model.delete("1")

            self.assertEqual(dump(buffer), PAGE)

    def testRenumberKeepsOrphanNotes(self):
        # Ref 1 deleted by hand: its note stays, numbered after the others
        text = TWO_FOOTNOTES.replace("{{id: fnref-1}}^{[[#fn-1|1]]}", "")
        model, buffer = self.setUpModel(text)

        mapping = model.renumber()

        self.assertEqual(mapping, {"2": "1", "1": "2"})
        self.assertEqual(model.labels(), ["1"])
        self.assertEqual(model.note_labels(), ["1", "2"])
        self.assertEqual(model.body_tree("1").tostring(), parse("Note two").tostring())
        self.assertEqual(
            model.body_tree("2").tostring(), parse("Note **one**").tostring()
        )

        # Orphan already last: nothing to do
        buffer.set_modified(False)
        self.assertEqual(model.renumber(), {"1": "1", "2": "2"})
        self.assertFalse(buffer.get_modified())

    def testRenumberAddsMissingNote(self):
        text = TWO_FOOTNOTES.replace("{{id: fn-2}}^{[[#fnref-2|2]]} Note two\n", "")
        model, buffer = self.setUpModel(text)

        model.renumber()

        self.assertEqual(dump(buffer), TWO_FOOTNOTES.replace(" Note two", ""))

    def testRenumberRestoresMissingAnchor(self):
        text = ONE_FOOTNOTE.replace("{{id: fnref-1}}", "")
        model, buffer = self.setUpModel(text)

        model.renumber()

        self.assertEqual(dump(buffer), ONE_FOOTNOTE)

    def testMultiLineNote(self):
        text = TWO_FOOTNOTES.replace("Note **one**", "Note **one**\ncontinued")
        model, buffer = self.setUpModel(text)

        self.assertEqual(model.note_labels(), ["1", "2"])
        self.assertEqual(
            model.body_tree("1").tostring(), parse("Note **one**\ncontinued").tostring()
        )

    def testRestyleHidesSectionOnly(self):
        model, buffer = self.setUpModel(ONE_FOOTNOTE)
        buffer.set_modified(False)
        tag = lambda: buffer.get_tag_table().lookup(HIDDEN_TAG)

        model.restyle(Section.HIDDEN)

        body_end = buffer.get_iter_at_line(1)  # blank line before the marker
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
                self.assertEqual(
                    len(hidden), 1, "line %i partly hidden (%s)" % (line, section)
                )

    def setUpTocModel(self, text):
        model, buffer = self.setUpModel(with_header(text, TOC_HEADER))
        model.set_header(Header("Footnotes", Toc.LISTED))
        return model, buffer

    def testTocEntries(self):
        # Bold title: no Table of Contents entry. ToC heading: one,
        # Wikipedia style, none per note.
        from zim.plugins.tableofcontents import get_headings

        model, buffer = self.setUpModel(TWO_FOOTNOTES)
        self.assertEqual(get_headings(buffer, True), [])

        model, buffer = self.setUpTocModel(TWO_FOOTNOTES)
        headings = [
            (level, text) for level, text, line, children in get_headings(buffer, True)
        ]
        self.assertEqual(headings, [(2, "Footnotes")])

    def testTocRead(self):
        model, buffer = self.setUpTocModel(TWO_FOOTNOTES)

        self.assertEqual(model.labels(), ["1", "2"])
        self.assertEqual(model.note_labels(), ["1", "2"])
        self.assertEqual(model.notes_text(), TWO_FOOTNOTES.split(BOLD_HEADER)[1])

    def testTocHeadingStaysVisible(self):
        # The ToC entry must lead somewhere: only anchor line and notes hide
        model, buffer = self.setUpTocModel(ONE_FOOTNOTE)
        tag = buffer.get_tag_table().lookup
        hidden = lambda: [
            buffer.get_iter_at_line(line).has_tag(tag(HIDDEN_TAG)) for line in (2, 3, 4)
        ]
        # anchor, heading, note

        model.restyle(Section.HIDDEN)
        self.assertEqual(hidden(), [True, False, True])

        model.restyle(Section.SHOWN)
        self.assertEqual(hidden(), [True, False, False])

    def testPruneUpdatesHeader(self):
        model, buffer = self.setUpModel(TWO_FOOTNOTES)
        model.set_header(Header("Notes", Toc.UNLISTED))

        model.repair()

        self.assertEqual(
            dump(buffer), with_header(TWO_FOOTNOTES, "{{id: footnotes}}**Notes**\n")
        )

    def assertRoundTrip(self, buffer, labels):
        # What zim saves must load back with the same footnotes
        model, reloaded = self.setUpModel(dump(buffer))
        self.assertEqual(model.labels(), labels)
        self.assertEqual(model.note_labels(), labels)
        self.assertEqual(dump(reloaded), dump(buffer))

    def testInsertAfterLinkKeepsLink(self):
        # zim saves an anchor right after a link inside that link:
        # "[[Page{{id: fnref-1}}]]" would break the link target
        model, buffer = self.setUpModel("See [[Page]] here.\n")

        model.insert(buffer.get_iter_at_offset(len("See Page")))

        self.assertIn("[[Page]]" + ZWSP + "{{id: fnref-1}}", dump(buffer))
        self.assertRoundTrip(buffer, ["1"])

    def testAdjacentFootnotesRoundTrip(self):
        model, buffer = self.setUpModel(PAGE)
        model.insert(buffer.get_iter_at_offset(len("First claim")))
        start, end = model.ref_bounds("1")

        model.insert(end)  # right behind footnote 1

        self.assertRoundTrip(buffer, ["1", "2"])

    def testPruneSeparatesAnchorFromLink(self):
        # Manual edits can put a link right before a reference
        model, buffer = self.setUpModel(
            ONE_FOOTNOTE.replace("First claim", "First [[claim]]")
        )

        model.repair()

        self.assertIn("[[claim]]" + ZWSP + "{{id: fnref-1}}", dump(buffer))
        self.assertRoundTrip(buffer, ["1"])

    def testPruneDeletesNoteOfDeletedRef(self):
        text = TWO_FOOTNOTES.replace("{{id: fnref-1}}^{[[#fn-1|1]]}", "")
        model, buffer = self.setUpModel(text)

        model.repair()

        self.assertEqual(dump(buffer), ONE_FOOTNOTE_SECOND)

    def testPruneRemovesStrayAnchor(self):
        # User deleted the number "1" but left its anchor icon
        text = TWO_FOOTNOTES.replace("^{[[#fn-1|1]]}", "")
        model, buffer = self.setUpModel(text)

        model.repair()

        self.assertEqual(dump(buffer), ONE_FOOTNOTE_SECOND)

    def testRepairNoop(self):
        # Consistent pages are left alone: saving them changes nothing
        for text, header in (
            (TWO_FOOTNOTES, Header("Footnotes", Toc.UNLISTED)),
            (CITED_TWICE, Header("Footnotes", Toc.UNLISTED)),
            (with_header(TWO_FOOTNOTES, TOC_HEADER), Header("Footnotes", Toc.LISTED)),
        ):
            model, buffer = self.setUpModel(text)
            model.set_header(header)
            buffer.set_modified(False)

            model.repair()

            self.assertFalse(buffer.get_modified())

    def testRepeatCitationSharesNote(self):
        model, buffer = self.setUpModel(PASTED_TWICE)

        model.renumber()

        self.assertEqual(dump(buffer), CITED_TWICE)

    def testRepeatCitationRead(self):
        model, buffer = self.setUpModel(CITED_TWICE)

        self.assertEqual(model.labels(), ["1", "1"])
        self.assertEqual(model.note_labels(), ["1"])
        self.assertEqual(model.body_text("1"), "Note **one**")

    def testInsertBeforeRepeat(self):
        model, buffer = self.setUpModel(CITED_TWICE)

        model.insert(buffer.get_iter_at_offset(len("First")))

        self.assertEqual(
            dump(buffer),
            """\
First{{id: fnref-1}}^{[[#fn-1|1]]} claim{{id: fnref-2}}^{[[#fn-2|2]]} and second claim{{id: fnref-2-2}}^{[[#fn-2|2]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]}
{{id: fn-2}}^{2 [[#fnref-2|a]] [[#fnref-2-2|b]]} Note **one**
""",
        )

    def testPruneSecondCitation(self):
        model, buffer = self.setUpModel(
            CITED_TWICE.replace("{{id: fnref-1-2}}^{[[#fn-1|1]]}", "")
        )

        model.repair()

        self.assertEqual(dump(buffer), ONE_FOOTNOTE)

    def testPruneFirstCitation(self):
        model, buffer = self.setUpModel(
            CITED_TWICE.replace("{{id: fnref-1}}^{[[#fn-1|1]]}", "")
        )

        model.repair()

        self.assertEqual(
            dump(buffer), ONE_FOOTNOTE_SECOND.replace("Note two", "Note **one**")
        )


from gi.repository import Gdk, Gtk

from tests.mainwindow import setUpMainWindow

from zim.notebook import Path

from zim.plugins import PluginManager, find_extension

from zim.plugins.footnotes import (
    FootnotesPageViewExtension,
    HIGHLIGHT_TAG,
    HIDE_PREF,
    TITLE_PREF,
    TOC_PREF,
    pages_to_convert,
    convert_pages,
)


def press(view, keyval, state):
    """Send a key press to C{view}, returns whether it was handled"""
    from gi.repository import Gdk

    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    event.key.keyval = keyval
    event.key.state = state
    return view.emit("key-press-event", event)


def click(widget):
    """Send a left button release to C{widget}, the end of a click"""
    event = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
    event.button.button = 1
    return widget.emit("button-release-event", event)


def focus_in(widget):
    """Tell C{widget} it got the keyboard focus, like a click on it"""
    from gi.repository import Gdk

    event = Gdk.Event.new(Gdk.EventType.FOCUS_CHANGE)
    event.focus_change.in_ = True
    widget.emit("focus-in-event", event)


def user_type(buffer, text):
    """Insert C{text} at the cursor like a keystroke would"""
    with buffer.user_action:
        buffer.insert_at_cursor(text)


def source(notebook, name):
    """Wiki text of page C{name} as stored, headers included"""
    return notebook.get_page(Path(name)).source_file.read()


class TestConvert(tests.TestCase):

    def setUpPages(self):
        return self.setUpNotebook(
            content={
                "Bold": ONE_FOOTNOTE,
                "Listed": with_header(ONE_FOOTNOTE, TOC_HEADER),
                "Plain": PAGE,
            }
        )

    def testPagesToConvert(self):
        notebook = self.setUpPages()
        names = lambda toc: [
            page.name for page in pages_to_convert(notebook, Header("Footnotes", toc))
        ]

        self.assertEqual(names(Toc.LISTED), ["Bold"])
        self.assertEqual(names(Toc.UNLISTED), ["Listed"])
        self.assertEqual(
            [p.name for p in pages_to_convert(notebook, Header("Notes", Toc.UNLISTED))],
            ["Bold", "Listed"],
        )


@tests.slowTest
class TestExtension(tests.TestCase):

    def setUpWindow(self, text, others=None):
        self.plugin = PluginManager.load_plugin("footnotes")
        self.plugin.preferences[TITLE_PREF] = "Footnotes"
        self.plugin.preferences[TOC_PREF] = False
        content = {"Test": text}
        content.update(others or {})
        self.others = list(others or {})
        notebook = self.setUpNotebook(content=content)
        window = setUpMainWindow(notebook)
        self.window = window
        ext = find_extension(window.pageview, FootnotesPageViewExtension)
        buffer = window.pageview.textview.get_buffer()
        return window, ext, buffer

    def tearDown(self):
        # Windows outlive their test and the plugin extends them again on
        # reload: drop the footnotes of their other pages, so later
        # preference changes find nothing to convert there. Then
        # defaults, and unload.
        window = self.__dict__.pop("window", None)
        if window is not None:
            notebook = window.pageview.notebook
            for name in self.__dict__.pop("others", ()):
                page = notebook.get_page(Path(name))
                page.get_parsetree()  # reads the file version, needed to store
                page.set_parsetree(parse(PAGE))
                notebook.store_page(page)

        plugin = PluginManager.load_plugin("footnotes")
        plugin.preferences[TITLE_PREF] = "Footnotes"
        plugin.preferences[TOC_PREF] = False
        PluginManager.remove_plugin("footnotes")

    def testAskToConvertOtherPages(self):
        window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE, {"Other": ONE_FOOTNOTE})
        notebook = window.pageview.notebook

        def convert(dialog):
            self.assertIn("heading name or style", dialog.get_property("text"))
            self.assertIn("Pages to convert: 1", dialog.get_property("secondary-text"))
            dialog.answer_yes()

        with tests.DialogContext(convert):
            self.plugin.preferences[TOC_PREF] = True
            tests.gtk_process_events()

        self.assertEqual(
            dump(buffer), with_header(ONE_FOOTNOTE, TOC_HEADER)
        )  # open page: at once
        self.assertIn(with_header(ONE_FOOTNOTE, TOC_HEADER), source(notebook, "Other"))

        # Switched back before zim is idle: no change, no question
        self.plugin.preferences[TOC_PREF] = False
        self.plugin.preferences[TOC_PREF] = True
        tests.gtk_process_events()

        # Off again: asks again
        with tests.DialogContext(convert):
            self.plugin.preferences[TOC_PREF] = False
            tests.gtk_process_events()
        self.assertIn(ONE_FOOTNOTE, source(notebook, "Other"))

    def testAskOnTitleChange(self):
        # Through the plugin's Configure dialog, like a user
        from zim.gui.preferencesdialog import PluginConfigureDialog

        window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE, {"Other": ONE_FOOTNOTE})
        notebook = window.pageview.notebook

        def configure(dialog):
            dialog.form[TITLE_PREF] = "Notes"
            dialog.assert_response_ok()

        with tests.DialogContext(configure, lambda dialog: dialog.answer_yes()):
            PluginConfigureDialog(window, self.plugin).run()
            tests.gtk_process_events()

        self.assertIn(
            with_header(ONE_FOOTNOTE, "{{id: footnotes}}**Notes**\n"),
            source(notebook, "Other"),
        )

    def testRefreshSkipsReadOnlyPage(self):
        # Later keeps the other pages. Tools > Refresh Footnote Heading
        # Name/Style converts them later; with Edit > Editable off, not
        # the open page.
        window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE, {"Other": ONE_FOOTNOTE})
        notebook = window.pageview.notebook
        window.pageview.set_readonly(True)

        with tests.DialogContext(lambda dialog: dialog.answer_no()):
            self.plugin.preferences[TOC_PREF] = True
            tests.gtk_process_events()
        self.assertIn(ONE_FOOTNOTE, source(notebook, "Other"))

        ext.refresh_footnote_heading()

        self.assertEqual(dump(buffer), ONE_FOOTNOTE)
        self.assertIn(with_header(ONE_FOOTNOTE, TOC_HEADER), source(notebook, "Other"))

    def testNoAskWithoutOtherPages(self):
        # Only the open page uses footnotes: nothing to ask (an unexpected
        # dialog fails the test)
        window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE, {"Other": PAGE})

        self.plugin.preferences[TOC_PREF] = True
        tests.gtk_process_events()

        self.assertEqual(dump(buffer), with_header(ONE_FOOTNOTE, TOC_HEADER))

    def testInsertOpensBalloon(self):
        window, ext, buffer = self.setUpWindow(PAGE)
        buffer.place_cursor(buffer.get_iter_at_offset(len("First claim")))

        ext.insert_footnote()

        popover = ext._popover
        self.assertIsNotNone(popover)
        self.assertEqual(popover.label, "1")

        # Cursor continues after the reference
        self.assertEqual(ext._model.label_at(buffer.get_insert_iter()), None)
        cursor = buffer.get_insert_iter()
        cursor.backward_char()
        self.assertEqual(ext._model.label_at(cursor), "1")

        # Text typed after the reference is plain, not superscript
        self.assertEqual(buffer.get_editmode(), [])

        # Typing in the balloon writes the note
        user_type(popover.view.get_buffer(), "Note **one**")
        self.assertEqual(ext._model.body_text("1"), "Note **one**")
        self.assertEqual(buffer.get_editmode(), [])  # write-back keeps it

    def testInsertShortcutUnset(self):
        # Listed in Preferences > Key bindings, but without a default key
        self.setUpWindow(PAGE)
        entries = []

        def visit(data, path, key, mods, changed):
            if path.endswith("/insert_footnote"):
                entries.append((key, mods))

        Gtk.AccelMap.foreach(None, visit)
        self.assertEqual(entries, [(0, 0)])

    def testClickRefOpensBalloon(self):
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)

        window.pageview.activate_link("#fn-2")

        self.assertEqual(ext._popover.label, "2")
        self.assertEqual(dump(ext._popover.view.get_buffer()), "Note two")

    def testOtherLinksUntouched(self):
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)

        self.assertIsNone(ext.on_activate_link(window.pageview, "#fnref-1", {}))
        self.assertIsNone(ext.on_activate_link(window.pageview, "Page", {}))
        self.assertIsNone(
            ext.on_activate_link(window.pageview, "Page#fn-3", {})
        )  # another page
        self.assertIsNone(ext._popover)

    def testDeleteFromBalloon(self):
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        window.pageview.activate_link("#fn-1")

        ext._popover.emit("delete-note")

        self.assertIsNone(ext._popover)
        self.assertEqual(ext._model.labels(), ["1"])
        self.assertEqual(ext._model.body_text("1"), "Note two")

        # Its note deleted elsewhere (editor, undo): the balloon closes
        window.pageview.activate_link("#fn-1")
        ext._model.delete("1")
        tests.gtk_process_events()
        self.assertIsNone(ext._popover)

    def testPaneMirrorsNotes(self):
        # A read-only copy of the notes, reloaded when they change
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        view = ext.pane.view
        notes = TWO_FOOTNOTES.split("**Footnotes**\n")[1]

        self.assertFalse(view.get_editable())
        self.assertEqual(dump(view.get_buffer()), notes)

        ext.show_note("2")
        user_type(ext._popover.view.get_buffer(), " tail")
        tests.gtk_process_events()
        self.assertEqual(
            dump(view.get_buffer()), notes.replace("Note two", "Note two tail")
        )

    def testPaneClickOpensBalloon(self):
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        pane = ext.pane.view.get_buffer()
        pane.place_cursor(pane.get_start_iter().forward_search("two", 0, None)[0])

        click(ext.pane.view)

        self.assertEqual(ext._popover.label, "2")

    def testPaneHighlightsOpenNote(self):
        # Like the ToC pane its heading: the pane highlights the note open
        # in the balloon, also after a reload, until the balloon closes
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)

        def highlighted():
            pane = ext.pane.view.get_buffer()
            tag = pane.get_tag_table().lookup(HIGHLIGHT_TAG)
            lines = range(pane.get_line_count())
            return [n for n in lines if tag and pane.get_iter_at_line(n).has_tag(tag)]

        self.assertEqual(highlighted(), [])

        window.pageview.activate_link("#fn-2")
        self.assertEqual(highlighted(), [1])

        user_type(ext._popover.view.get_buffer(), " tail")  # pane reloads
        tests.gtk_process_events()
        self.assertEqual(highlighted(), [1])

        ext.close_note()
        self.assertEqual(highlighted(), [])

    def testBacklinkPerCitation(self):
        # A note's number or letter in the pane opens the balloon at its
        # own citation
        window, ext, buffer = self.setUpWindow(CITED_TWICE)
        first_end = len("First claim") + 2  # anchor + "1"
        second_end = first_end + len(" and second claim") + 2
        click_link = lambda href: ext.on_note_link_clicked(
            ext.pane.view, {"href": href}
        )

        click_link("#fnref-1-2")
        self.assertEqual(buffer.get_insert_iter().get_offset(), second_end)
        self.assertEqual(ext._popover.label, "1")

        click_link("#fnref-1")
        self.assertEqual(buffer.get_insert_iter().get_offset(), first_end)

        click_link("#fnref-1-2")
        click_link("#fnref-1-9")  # no such anchor yet: the first citation
        self.assertEqual(buffer.get_insert_iter().get_offset(), first_end)

        ext.close_note()
        click_link("#fn-1")  # not a backlink: zim's, here a reference
        self.assertEqual(ext._popover.label, "1")

    def testPasteCitesNoteAgain(self):
        # Copy-paste of a reference cites the same note again; the notes
        # update at once, in the same undo step as the paste
        window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)
        textview = window.pageview.textview
        start = len("First claim")
        buffer.select_range(
            buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(start + 2)
        )
        textview.emit("copy-clipboard")

        buffer.place_cursor(
            buffer.get_iter_at_offset(start + 2 + len(" and second claim"))
        )
        textview.emit("paste-clipboard")

        self.assertEqual(dump(buffer), CITED_TWICE)

        buffer.undostack.undo()
        self.assertEqual(dump(buffer), ONE_FOOTNOTE)

        buffer.undostack.redo()
        self.assertEqual(dump(buffer), CITED_TWICE)

    def testHeaderPreferences(self):
        # Title and ToC listing apply to the open page at once, also right
        # after a balloon edit (regression: a synchronous pane reload
        # there hung in GTK)
        window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)
        ext.show_note("1")
        user_type(ext._popover.view.get_buffer(), "x")
        text = dump(buffer)

        self.plugin.preferences[TITLE_PREF] = "Notes"
        self.assertEqual(
            dump(buffer), with_header(text, "{{id: footnotes}}**Notes**\n")
        )

        self.plugin.preferences[TOC_PREF] = True
        self.assertEqual(
            dump(buffer), with_header(text, "{{id: footnotes}}\n===== Notes =====\n")
        )

        self.plugin.preferences[TITLE_PREF] = "  "  # blank: default title
        self.assertEqual(dump(buffer), with_header(text, TOC_HEADER))

    def testHideSectionPreference(self):
        # Hides the section text and its embedded widgets (a rule ignores
        # the invisible tag); unset or plugin removed: both show again
        window, ext, buffer = self.setUpWindow(RULE_IN_NOTE)
        tag = buffer.get_tag_table().lookup(HIDDEN_TAG)
        text_hidden = lambda: buffer.get_iter_at_line(2).has_tag(tag)
        widgets = buffer.get_iter_at_line(5).get_child_anchor().get_widgets()
        self.assertEqual(len(widgets), 1)
        rule = widgets[0]

        window.show_all()  # zim does this after loading the page
        self.assertTrue(text_hidden())
        self.assertFalse(rule.get_visible())

        self.plugin.preferences[HIDE_PREF] = False
        self.assertFalse(text_hidden())
        self.assertTrue(rule.get_visible())

        self.plugin.preferences[HIDE_PREF] = True
        window.show_all()
        self.assertTrue(text_hidden())
        self.assertFalse(rule.get_visible())

        PluginManager.remove_plugin("footnotes")
        window.show_all()
        self.assertFalse(text_hidden())
        self.assertTrue(rule.get_visible())
        with self.assertRaises(ValueError):
            find_extension(window.pageview, FootnotesPageViewExtension)

    def testCursorKeptOutOfHiddenSection(self):
        window, ext, buffer = self.setUpWindow(ONE_FOOTNOTE)

        buffer.place_cursor(buffer.get_end_iter())
        ext.insert_footnote()  # refused in the section
        self.assertEqual(dump(buffer), ONE_FOOTNOTE)
        tests.gtk_process_events()

        self.assertEqual(
            buffer.get_insert_iter().get_offset(),
            buffer.get_iter_at_line(1).get_offset(),
        )

        # Select all keeps its selection
        buffer.select_range(*buffer.get_bounds())
        tests.gtk_process_events()
        self.assertTrue(buffer.get_has_selection())

    def testBalloonShortcuts(self):
        # zim binds these to the editor only; the balloon must handle them
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        ext.show_note("2")
        view = ext._popover.view
        note = view.get_buffer()
        note.select_range(*note.get_start_iter().forward_search("two", 0, None))

        self.assertTrue(press(view, Gdk.KEY_b, Gdk.ModifierType.CONTROL_MASK))
        self.assertEqual(ext._model.body_text("2"), "Note **two**")

        self.assertTrue(press(view, Gdk.KEY_z, Gdk.ModifierType.CONTROL_MASK))
        tests.gtk_process_events()
        self.assertEqual(dump(buffer), TWO_FOOTNOTES)
        self.assertEqual(ext._model.body_text("2"), "Note two")

        self.assertTrue(
            press(
                view,
                Gdk.KEY_Z,
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK,
            )
        )
        self.assertEqual(ext._model.body_text("2"), "Note **two**")

        # Keys without a zim editor action are GTK's, e.g. typing
        press(view, Gdk.KEY_F12, Gdk.ModifierType.CONTROL_MASK)
        press(view, Gdk.KEY_x, 0)

    def deleteFirstRef(self, buffer):
        start = buffer.get_iter_at_offset(len("First claim"))
        end = buffer.get_iter_at_offset(len("First claim") + 2)  # anchor + "1"
        with buffer.user_action:
            buffer.delete(start, end)
        tests.gtk_process_events()

    def testSaveRenumbersAfterDelete(self):
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        deleted = TWO_FOOTNOTES.replace("{{id: fnref-1}}^{[[#fn-1|1]]}", "")

        self.deleteFirstRef(buffer)
        self.assertEqual(dump(buffer), deleted)  # untouched until saved

        window.pageview.save_changes()

        self.assertEqual(dump(buffer), ONE_FOOTNOTE_SECOND)
        self.assertIn(ONE_FOOTNOTE_SECOND, window.pageview.page.source_file.read())
        tests.gtk_process_events()
        self.assertEqual(
            dump(ext.pane.view.get_buffer()), "{{id: fn-1}}^{[[#fnref-1|1]]} Note two\n"
        )

        # Undo is not redone by the next save
        buffer.undostack.undo()
        window.pageview.save_changes()
        self.assertEqual(dump(buffer), deleted)
        buffer.undostack.undo()
        self.assertEqual(dump(buffer), TWO_FOOTNOTES)

    def testCutPasteBeforeSaveKeepsNote(self):
        # Moving a reference: its note must survive until it is pasted
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        ref = "{{id: fnref-1}}^{[[#fn-1|1]]}"

        self.deleteFirstRef(buffer)
        end = buffer.get_iter_at_offset(len("First claim and second claim"))
        buffer.insert_parsetree(end, parse(ref))
        window.pageview.save_changes()

        self.assertEqual(
            dump(buffer),
            """\
First claim and second claim{{id: fnref-1}}^{[[#fn-1|1]]}\u200b{{id: fnref-2}}^{[[#fn-2|2]]}.

{{id: footnotes}}**Footnotes**
{{id: fn-1}}^{[[#fnref-1|1]]} Note **one**
{{id: fn-2}}^{[[#fnref-2|2]]} Note two
""",
        )

    def testOpeningPageDoesNotRepair(self):
        # Cleanup follows user edits only; opening must not modify a page
        text = TWO_FOOTNOTES.replace("{{id: fnref-1}}^{[[#fn-1|1]]}", "")
        window, ext, buffer = self.setUpWindow(text)
        tests.gtk_process_events()

        self.assertEqual(dump(buffer), text)

        ext.renumber_footnotes()  # Edit > Renumber Footnotes: keeps the orphan note
        self.assertEqual(ext._model.labels(), ["1"])
        self.assertEqual(ext._model.note_labels(), ["1", "2"])

    def openBalloonWithSelection(self, window, ext, label, word):
        window.pageview.activate_link("#fn-" + label)
        balloon = ext._popover.view.get_buffer()
        balloon.select_range(*balloon.get_start_iter().forward_search(word, 0, None))
        return balloon

    def testToolbarFormatsBalloon(self):
        # Toolbar toggles and Format menu items call the editor's actions
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        self.openBalloonWithSelection(window, ext, "2", "two")

        window.pageview.toggle_format_strike(True)  # toolbar toggle button
        self.assertEqual(ext._model.body_text("2"), "Note ~~two~~")

        window.pageview.apply_format_emphasis()  # Format menu item
        self.assertEqual(ext._model.body_text("2"), "Note //~~two~~//")
        self.assertEqual(
            dump(buffer).split("\n")[0], TWO_FOOTNOTES.split("\n")[0]
        )  # editor text untouched

    def testToolbarShowsBalloonStyle(self):
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        balloon = self.openBalloonWithSelection(window, ext, "1", "one")

        balloon.place_cursor(balloon.get_start_iter().forward_search("on", 0, None)[1])
        self.assertTrue(window.pageview.toggle_format_strong.get_active())

        ext.close_note()  # back to the editor's style at its cursor
        self.assertFalse(window.pageview.toggle_format_strong.get_active())

    def testBalloonClosing(self):
        # Not modal: clicks on the toolbar or into the page keep it open.
        # Escape or the top right cross close it; the trash icon deletes.
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        window.pageview.activate_link("#fn-1")
        popover = ext._popover

        self.assertFalse(popover.get_modal())
        self.assertEqual(
            popover._close_button.get_image().get_icon_name()[0],
            "window-close-symbolic",
        )
        self.assertEqual(
            popover._delete_button.get_image().get_icon_name()[0], "user-trash-symbolic"
        )

        focus_in(window.pageview.textview)
        press(popover, Gdk.KEY_a, 0)  # other keys go to the note
        self.assertIsNotNone(ext._popover)

        self.assertTrue(press(popover, Gdk.KEY_Escape, 0))
        self.assertIsNone(ext._popover)

        window.pageview.activate_link("#fn-1")
        ext._popover._close_button.clicked()
        self.assertIsNone(ext._popover)
        self.assertEqual(dump(buffer), TWO_FOOTNOTES)  # closing deletes nothing

    def testFormatsFollowFocus(self):
        # Formats go to the page, or to the balloon when it had focus last
        window, ext, buffer = self.setUpWindow(TWO_FOOTNOTES)
        buffer.select_range(*buffer.get_start_iter().forward_search("second", 0, None))
        window.pageview.apply_format_strong()  # no balloon
        self.assertIn("**second**", dump(buffer))

        self.openBalloonWithSelection(window, ext, "2", "two")
        buffer.select_range(*buffer.get_start_iter().forward_search("First", 0, None))

        focus_in(window.pageview.textview)
        window.pageview.apply_format_strong()
        self.assertTrue(dump(buffer).startswith("**First**"))
        self.assertEqual(ext._model.body_text("2"), "Note two")

        focus_in(ext._popover.view)
        window.pageview.apply_format_strong()
        self.assertEqual(ext._model.body_text("2"), "Note **two**")
