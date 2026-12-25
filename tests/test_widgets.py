"""The own controls and the look of the window: keyboard, lists, dialogs, scaling, small screens."""

import tempfile
import tkinter as tk
import unittest
from time import monotonic, sleep
from pathlib import Path

from rekordjog500 import fenster, widgets
from rekordjog500 import settings as settings_file
from rekordjog500.pad_groups import FLX4_SLOTS
from rekordjog500.einrichtung import Check
from rekordjog500.texte import set_language
from rekordjog500.widgets import Button, Dialog, Label, ListPopup, ScrollArea, Select, Slider, Switch, WrapLabel


class FakeAlive:
    alive = True


class Shown(unittest.TestCase):
    """A shown window with the real App (on the invisible desktop of the test run)."""

    def start(self, scaling=1., size=None, code="en", checks=None, settle=True):
        from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root

        root = self.root = make_root()
        self.addCleanup(self.close, root)
        self.addCleanup(set_language, "de")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "settings.json"
        settings_file.save(settings_file.Settings(language=code), self.path)
        root.tk.call("tk", "scaling", scaling * 96 / 72)
        app = self.app = fenster.App(root, bridge_factory=FakeBridge, start_status_thread=False, settings_path=self.path,
                                     rekordbox_check=lambda: False, opener=lambda path: None,
                                     setup_check=lambda: SETUP_CHECKS if checks is None else checks, autostart_api=NO_AUTOSTART)
        app.hercules = True
        app.refresh_status()
        fenster.place_window(root)
        if size:
            root.minsize(1, 1)
            root.geometry(f"{size[0]}x{size[1]}")
        root.deiconify()
        if settle:
            root.update()
        self.look = widgets.look(root)
        return app

    @staticmethod
    def close(root):
        try:
            root.destroy()
        except tk.TclError:                    # closed already
            pass

    def key(self, widget, name):
        self.look.by_keyboard = True
        widget.focus_force()
        self.root.update()
        widget.event_generate(name)
        self.root.update()

    def all_widgets(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self.all_widgets(child)


class SettlesTest(Shown):
    """0.9.18: the Setup page changed its line breaks for ever while it had not been shown; every dialog then hung."""

    def quiet(self, about):
        """Works like the main loop, but never longer than a second; then nothing may be laid out any more."""
        end = monotonic() + 1
        while monotonic() < end:
            if not self.root.tk.dooneevent(2):
                sleep(.002)
                if not self.root.tk.dooneevent(2):
                    break
        laid_out, fit = [], widgets.WrapLabel.fit
        for label in self.all_widgets(self.root):
            if isinstance(label, widgets.WrapLabel):
                label.bind("<Configure>", lambda event, label=label: (laid_out.append(str(label)), fit(label, event)))
        end = monotonic() + .05
        while monotonic() < end:
            if not self.root.tk.dooneevent(2):
                sleep(.002)
        self.assertEqual(sorted(set(laid_out)), [], about)

    def test_every_page_comes_to_rest_also_the_ones_never_shown(self):
        real = [Check("hercules_driver", "ok", "setup.hercules_driver.ok"), Check("driver", "ok", "setup.driver.ok"),
                Check("hercules", "missing", "setup.hercules.missing"),
                Check("rekordbox", "ok", "setup.rekordbox.ok", (("version", "7.3.0"),)),
                Check("mapping", "unknown", "setup.mapping.unknown")]
        good = [*real[:2], Check("hercules", "ok", "setup.hercules.ok"), real[3], Check("mapping", "ok", "setup.mapping.ok")]
        for code in ("en", "de"):
            for scale, size in ((1., None), (1., (760, 560)), (1.25, None), (1.5, None), (2., None)):
                for checks in (real, good):
                    about = (code, scale, size, checks is good)
                    app = self.start(scale, size, code, [], settle=False)
                    self.quiet((*about, "empty"))
                    app.setup_check = lambda checks=checks: checks          # as in reality: the results come later
                    app.run_setup_check()
                    self.quiet(about)
                    for tab in app.tabs.tabs():
                        app.tabs.select(tab)
                        self.quiet((*about, str(tab)))
                    app.toggle_guide()
                    self.quiet((*about, "guide"))
                    self.root.destroy()


class SizeTest(Shown):
    def check_everything_fits(self, place):
        app, root = self.app, self.root
        for tab in app.tabs.tabs():
            app.tabs.select(tab)
            root.update()
            self.check_shown(place)
            page = root.nametowidget(tab)
            if isinstance(page, ScrollArea):
                needs = page.inner.winfo_reqheight() > page.canvas.winfo_height()
                self.assertEqual(bool(page.bar.winfo_manager()), needs, place)             # what does not fit can be reached
                self.assertEqual(page.inner.winfo_width(), page.canvas.winfo_width(), place)
            for widget in self.all_widgets(root):
                if not widget.winfo_ismapped() or isinstance(widget, (widgets.Slider, widgets.Field)):
                    continue
                if isinstance(widget, Label):
                    self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth(), (*place, widget.cget("text")))
                    if not isinstance(widget, WrapLabel):
                        self.assertGreaterEqual(widget.winfo_height(), widget.winfo_reqheight(), (*place, widget.cget("text")))
                elif isinstance(widget, (Button, Switch, widgets.Tabs)):
                    self.assertGreaterEqual(widget.winfo_width(), int(str(tk.Canvas.cget(widget, "width"))),
                                            (*place, widget.cget("text") if "text" in widget.own else "tabs"))
                right = widget.winfo_rootx() + widget.winfo_width()
                self.assertLessEqual(right, root.winfo_rootx() + root.winfo_width(), (*place, str(widget)))
        app.tabs.select(0)
        root.update()
        for box in app.slot_boxes:
            longest = max(self.look.strong.measure(text) for text in box.cget("values"))
            self.assertGreaterEqual(box.room(), longest, place)

    def test_nothing_is_cut_off_at_100_125_and_150_percent_also_in_the_smallest_window(self):
        for scaling in (1., 1.25, 1.5):
            for code in ("en", "de"):
                with self.subTest(scaling=scaling, code=code):
                    app = self.start(scaling, code=code)
                    for small in (False, True):
                        if small:
                            self.root.geometry("x".join(str(self.look.px(value)) for value in fenster.SMALLEST))
                        app.toggle_guide() if not app.guide_shown else None
                        app.saved_var.set(fenster.t("profile.saved_copy"))
                        self.root.update()
                        self.check_everything_fits((scaling, code, small))
                        app.hercules_lost = True                       # with the note for a problem as well
                        app.refresh_status()
                        self.root.update()
                        self.check_everything_fits((scaling, code, small, "lost"))
                        app.hercules_lost = False
                        app.refresh_status()

    def test_the_window_fits_on_small_screens(self):
        from unittest import mock

        for scaling, area in ((1., (0, 0, 1366, 728)), (1.25, (0, 0, 1366, 728)), (1.5, (0, 0, 1366, 720)), (1.5, (0, 0, 1920, 1030))):
            with mock.patch.object(widgets, "work_area", lambda _window, area=area: area):
                self.start(scaling)
            self.assertLessEqual(self.root.winfo_width(), area[2])
            self.assertLessEqual(self.root.winfo_height() + 30 * scaling, area[3])
            self.check_everything_fits((scaling, area))
            host = self.app.tabs.host
            self.assertGreater(host.winfo_height(), 120 * scaling, (scaling, area))

    def check_shown(self, place):
        page = self.app.tabs.pages[self.app.tabs.at]
        self.assertTrue(page.winfo_viewable(), place)
        self.assertEqual([other.winfo_viewable() for other in self.app.tabs.pages].count(1), 1, place)
        for widget in self.all_widgets(page):
            if widget.winfo_manager() and widget.master.winfo_viewable():
                self.assertTrue(widget.winfo_viewable(), (place, str(widget)))
        self.assertEqual(self.app.banner.winfo_viewable(), bool(self.app.banner.winfo_manager()), place)

    def test_every_tab_is_really_shown_however_often_and_in_which_order(self):
        import random

        app, order = self.start(), random.Random(51)
        for step in range(120):
            app.tabs.select(order.randrange(4))
            if order.random() < .3:
                app.hercules_lost = not app.hercules_lost
                app.refresh_status()
            if order.random() < .3:
                app.toggle_guide()
            if order.random() < .2:
                self.root.geometry(order.choice(("940x680", "840x420", "900x760")))
            self.root.update()
            self.check_shown(step)

    def test_the_fonts_are_the_own_ones_and_their_license_is_there(self):
        self.start()
        self.assertTrue(self.look.barlow)
        self.assertEqual(self.look.text.actual("family"), "Barlow")
        self.assertIn("SIL OPEN FONT LICENSE", (widgets.FONTS / "OFL.txt").read_text(encoding="utf-8"))

    def test_texts_can_be_read_against_their_background(self):
        def light(color):
            parts = [value / 255 for value in widgets.rgb(color)]
            parts = [value / 12.92 if value <= .03928 else ((value + .055) / 1.055) ** 2.4 for value in parts]
            return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]
        w = widgets
        for front, back in ((widgets.TEXT, w.SELECTED), (widgets.MUTED, w.FIELD), (w.ACCENT, w.CARD), (w.GREEN, w.BG), (w.RED, w.FIELD),
                            (w.DARK, w.ACCENT)):
            self.assertGreater((max(light(front), light(back)) + .05) / (min(light(front), light(back)) + .05), 4.5, (front, back))


class KeyboardTest(Shown):
    def test_tab_reaches_every_control(self):
        app = self.start()
        for number, wanted in ((0, [*app.slot_boxes, app.cycle_switch, app.scroll_switch]), (1, [app.scale, app.bend_scale]),
                               (2, [app.version_box, app.path_entry.entry, app.setup_buttons["rekordbox"], app.language_box,
                                    app.open_switch, app.autostart_switch]), (3, [app.log, app.report_button])):
            app.tabs.select(number)
            self.root.update()
            reached, at = [], app.guide_button
            for _ in range(60):
                reached.append(at)
                at = at.tk_focusNext()
                if at is app.guide_button:
                    break
            for widget in (app.run_button, app.tabs, app.profile_box, app.profile_new, app.profile_more, *wanted):
                self.assertIn(widget, reached, (number, str(widget)))

    def test_buttons_switches_sliders_and_tabs(self):
        app = self.start()
        self.key(app.run_button, "<space>")
        self.assertEqual((app.state, app.run_button.cget("text")), ("starting", "Stop"))
        self.key(app.run_button, "<Return>")
        self.assertFalse(app.bridge.alive)
        self.key(app.cycle_switch, "<space>")
        self.assertFalse(settings_file.load(self.path)[0].page_cycle)
        self.key(app.scroll_switch, "<space>")                      # grey now: nothing happens
        self.assertTrue(app.scroll_var.get())
        self.key(app.tabs, "<Right>")
        self.assertEqual(app.tabs.select(), app.tabs.tabs()[1])
        self.key(app.bend_scale, "<Right>")
        self.assertEqual((app.bend.get(), app.bend_label.cget("text")), (105, "105 %"))
        self.key(app.bend_scale, "<End>")
        self.key(app.bend_scale, "<Right>")
        self.assertEqual(app.bend.get(), 200)
        app.save_jog()
        self.assertEqual(settings_file.load(self.path)[0].bend_percent, 200)
        self.key(app.guide_button, "<Control-Tab>")
        self.assertEqual(app.tabs.select(), app.tabs.tabs()[2])

    def test_the_pages_card(self):
        for language, title, one, note, two, two_note in (
                ("en", "Pages", "Next page with the same mode button",
                 "2 pages: Hot Cue, Pad FX, Beat Loop · 4: Sampler, Key Shift · 5: Keyboard · 9: Beat Jump",
                 "Rekordbox scrolls along", "For Hot Cue, Pad FX and Beat Loop. The rest always does."),
                ("de", "Seiten", "Nächste Seite mit derselben Modus-Taste",
                 "2 Seiten: Hot Cue, Pad FX, Beat Loop · 4: Sampler, Key Shift · 5: Keyboard · 9: Beat Jump",
                 "Rekordbox blättert mit", "Für Hot Cue, Pad FX und Beat Loop. Die anderen blättern immer mit.")):
            app = self.start(code=language)
            shown = [widget.cget("text") for widget in self.all_widgets(app.tabs.pages[0]) if isinstance(widget, Label)]
            for text in (title, one, note, two, two_note):
                self.assertIn(text, shown)
            head = [widget.cget("text") for widget in self.all_widgets(self.root) if isinstance(widget, Label)]
            self.assertIn("Inpulse 500 Bridge Rekordbox", head)
            self.assertIn(f"Version {fenster.VERSION}", head)
            self.root.withdraw()

    def test_a_click_on_the_words_switches_and_the_second_line_turns_grey(self):
        app = self.start()
        app.cycle_note.event_generate("<ButtonRelease-1>")
        self.root.update()
        self.assertFalse(settings_file.load(self.path)[0].page_cycle)
        self.assertEqual({app.scroll_name.cget("fg"), app.scroll_note.cget("fg")}, {widgets.GREY})
        app.scroll_name.event_generate("<ButtonRelease-1>")                                # grey: nothing happens
        self.assertTrue(settings_file.load(self.path)[0].scroll_display)
        app.cycle_note.event_generate("<ButtonRelease-1>")
        self.assertEqual((app.scroll_name.cget("fg"), app.scroll_note.cget("fg")), (widgets.TEXT, widgets.MUTED))
        app.scroll_name.event_generate("<ButtonRelease-1>")
        self.assertFalse(settings_file.load(self.path)[0].scroll_display)

    def test_a_list_is_opened_moved_through_and_closed(self):
        app = self.start()
        box = app.slot_boxes[0]
        self.key(box, "<Down>")
        popup = self.look.popup
        self.assertIsInstance(popup, ListPopup)
        self.key(popup.canvas, "<End>")
        self.key(popup.canvas, "<Return>")
        self.assertIsNone(self.look.popup)
        self.assertEqual(box.get(), fenster.group_texts()[-1])
        self.assertEqual(settings_file.load(self.path)[0].pad_slots[0], fenster.GROUPS[-1].key)
        self.key(box, "<space>")
        self.key(self.look.popup.canvas, "<Home>")
        self.key(self.look.popup.canvas, "<Escape>")
        self.assertEqual((self.look.popup, box.get()), (None, fenster.group_texts()[-1]))      # nothing chosen
        for _ in range(3):                                                                     # no binding is left over
            self.key(box, "<space>")
            self.look.popup.close()
        self.assertNotIn("clicked", self.root.bind("<Button-1>"))

    def test_the_list_stays_in_the_window_and_entries_that_do_nothing_are_skipped(self):
        app = self.start(size=(860, 420))
        for box in (app.slot_boxes[3], app.slot_boxes[7], app.profile_box):
            box.open()
            self.root.update()
            popup = self.look.popup
            self.assertGreaterEqual(min(popup.winfo_x(), popup.winfo_y()), 0)
            self.assertLessEqual(popup.winfo_x() + popup.winfo_width(), self.root.winfo_width())
            self.assertLessEqual(popup.winfo_y() + popup.winfo_height(), self.root.winfo_height())
            popup.jump(len(popup.items) - 1, -1)
            row = popup.look.px(6) + popup.at * popup.row - popup.canvas.canvasy(0)
            self.assertTrue(0 <= row <= int(str(popup.canvas.cget("height"))) - popup.row)
            popup.close()
        app.open_profile_menu()
        self.assertEqual(self.look.popup.at, 2)                     # Rename and Delete do nothing for "Standard"
        self.look.popup.choose(0)
        self.assertIsNotNone(self.look.popup)
        self.look.popup.close()

    def test_choosing_a_profile_with_the_keyboard(self):
        app = self.start()
        self.key(app.profile_box, "<Down>")
        self.key(self.look.popup.canvas, "<Down>")
        self.key(self.look.popup.canvas, "<Return>")
        self.assertEqual((settings_file.load(self.path)[0].profile, app.current_pads()), ("DDJ-FLX4", FLX4_SLOTS))


class DialogTest(Shown):
    def answer(self, act):
        def later():
            dialog = self.look.dialogs[-1]
            self.texts = [part.cget("text") for part in self.all_widgets(dialog) if isinstance(part, Label)]
            act(dialog)
        self.root.after(150, later)

    def test_questions(self):
        app = self.start()
        for act, wanted in ((lambda d: d.buttons[0].invoke(), True), (lambda d: d.buttons[-1].invoke(), False),
                            (lambda d: d.event_generate("<Escape>"), False), (lambda d: d.end(d.escape), False)):
            self.answer(lambda dialog, act=act: (dialog.focus_force(), dialog.update(), act(dialog)))
            self.assertIs(app.ask_dialog("Title", "A question?"), wanted)
        self.assertEqual(self.texts, ["Title", "A question?"])
        self.assertEqual(self.look.dialogs, [])

    def test_a_name(self):
        app = self.start()
        self.answer(lambda dialog: (dialog.value.set("Club"), dialog.end(True)))
        self.assertEqual(app.ask_for_name("New", "Name:", "My profile"), "Club")
        self.answer(lambda dialog: dialog.end(None))
        self.assertIsNone(app.ask_for_name("New", "Name:", "My profile"))

    def test_a_message_also_shows_while_the_window_is_hidden(self):
        app = self.start()
        self.root.withdraw()
        self.answer(lambda dialog: (self.assertTrue(dialog.winfo_viewable()), dialog.end(None)))
        app.inform_dialog("Title", "Text")

    def test_the_note_about_the_driver_window(self):
        for code, scale in (("en", 1.), ("de", 1.5)):
            app = self.start(scale, code=code)
            app.bridge, app.state = FakeAlive(), "running"
            for act, off in ((lambda d: d.end(None), False), (lambda d: (d.tick.invoke(), d.tick.invoke(), d.buttons[0].invoke()), False),
                             (lambda d: (self.assertLessEqual(d.tick.bbox("all")[2], d.tick.winfo_width()),
                                         d.tick.event_generate("<ButtonRelease-1>"), d.buttons[0].invoke()), True)):
                self.answer(act)
                app.take_line("@@BEREIT")
                self.assertTrue(app.hint_open)
                end = monotonic() + 5
                while app.hint_open and monotonic() < end:
                    self.root.update()
                self.assertFalse(app.hint_open)
                self.assertEqual(settings_file.load(self.path)[0].driver_hint_off, off)
            self.assertIn("“Skip”" if code == "en" else "„Überspringen“", self.texts[1])
            app.take_line("@@BEREIT")
            self.root.update()
            self.assertEqual((app.hint_open, self.look.dialogs), (False, []))

    def test_the_window_does_not_close_under_an_open_question(self):
        app = self.start()
        self.answer(lambda dialog: (app.on_close(), self.assertFalse(app.closing), dialog.end(None)))
        app.inform_dialog("Title", "Text")
        self.assertTrue(self.root.winfo_exists())


class SmallPartsTest(Shown):
    def test_long_names_end_with_dots(self):
        self.start()
        font = self.look.text
        self.assertEqual(widgets.shorten(font, "short", 500), "short")
        cut = widgets.shorten(font, "a very long name of a profile", 100)
        self.assertTrue(cut.endswith("\u2026") and font.measure(cut) <= 100)

    def test_a_disabled_button_does_nothing(self):
        self.start()
        done = []
        button = Button(self.root, "x", lambda: done.append(1), state="disabled")
        button.invoke()
        button.state(["!disabled"])
        button.invoke()
        self.assertEqual(done, [1])

    def test_the_run_button_is_start_and_stop(self):
        app = self.start()
        app.run_button.invoke()
        self.assertTrue(app.bridge.alive)
        self.assertEqual((app.run_button.cget("text"), app.run_button.cget("kind")), ("Stop", "normal"))
        app.run_button.invoke()
        self.assertFalse(app.bridge.alive)

    def test_the_colors_of_the_design(self):
        self.assertEqual((widgets.BG, widgets.CARD, widgets.FIELD, widgets.BUTTON, widgets.TEXT, widgets.MUTED, widgets.ACCENT,
                          widgets.GREEN), ("#161618", "#212124", "#2E2E33", "#2A2A2E", "#F5F5F6", "#ABABB3", "#FFB454", "#58D68D"))


if __name__ == "__main__":
    unittest.main()
