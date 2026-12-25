"""The "Setup" tab of the window: one line per step; done = green tick, not done = red cross with one button.

The list looks again by itself every few seconds while it is in front. The mapping has its own guide that
opens below the list ("How to"): the import in Rekordbox is the way, this program writes nothing there.
"""

import threading
import tkinter as tk
from pathlib import Path
from time import monotonic
from tkinter import filedialog

from . import einrichtung
from . import widgets as w
from .mapping_check import PROFILE_SOURCE
from .pfade import ROOT
from .texte import LANGUAGE_NAMES, language, t
from .widgets import ACCENT, GREEN, GREY, RED

HERCULES_PAGES = {"de": "https://support.hercules.com/de/product/djcontrolinpulse500-de/",
                  "en": "https://support.hercules.com/product/djcontrolinpulse500/"}
STEP_KEYS = einrichtung.CHECK_KEYS
MARKS = {einrichtung.OK: ("\u2714", GREEN), einrichtung.MISSING: ("\u2718", RED),
         einrichtung.UNKNOWN: ("?", GREY), einrichtung.WARN: ("!", ACCENT)}
READY = (einrichtung.OK, einrichtung.WARN)
REFRESH_S = 3.          # the list looks again this often while it is in front


class SetupTab:
    """Mixed into the window (App): the widgets and everything only this tab does."""

    def build_setup_tab(self, tab):
        px = w.look(tab).px
        self.path_var = tk.StringVar(tab, "")     # the path being typed or pasted
        self.path_problem = None                  # text key: why the last file was refused
        self.found_installs = self.installs       # what the last search found; None = not searched yet
        self.selection = einrichtung.select("", (), self.found_installs or [])
        self.setup_again = False                  # something was chosen while a check was running: look once more
        self.driver_known = False                 # the last check found the driver: no new test port until asked
        self.setup_busy = False
        rows = w.Card(tab)
        rows.grid(row=0, column=0, sticky="ew")
        rows.columnconfigure(2, weight=1)
        head = tk.Frame(rows, bg=w.CARD)
        head.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, px(6)))
        head.columnconfigure(0, weight=1)
        self.fixed(w.WrapLabel(head, "text", w.MUTED), "setup.intro").grid(row=0, column=0, sticky="ew")
        self.setup_summary = w.Label(head, "medium", GREEN)
        self.setup_summary.grid(row=0, column=1, padx=px(12))
        self.fixed(w.Button(head, command=self.run_setup_check, height=34, padding=14, kind="quiet"), "setup.recheck"
                   ).grid(row=0, column=2, sticky="e")
        commands = {"hercules_driver": lambda: self.opener(HERCULES_PAGES[language()]), "driver": self.install_loopmidi,
                    "hercules": self.run_setup_check, "rekordbox": self.path_browse, "mapping": self.toggle_guide}
        texts = {"hercules_driver": "setup.button.hercules_driver", "driver": "loopmidi.button",
                 "hercules": "setup.recheck", "rekordbox": "setup.button.rekordbox", "mapping": "setup.button.mapping"}
        self.setup_marks, self.setup_labels, self.setup_buttons = {}, {}, {}
        for number, key in enumerate(STEP_KEYS):
            row = 1 + number * 2
            rows.rowconfigure(row, minsize=px(40))
            mark = w.Label(rows, "medium", GREY, width=2)
            mark.grid(row=row, column=0, sticky="w")
            self.fixed(w.Label(rows, "strong"), f"setup.name.{key}").grid(row=row, column=1, sticky="w", padx=(px(4), px(20)))
            label = w.WrapLabel(rows, "text", w.MUTED)
            label.grid(row=row, column=2, sticky="ew", padx=(0, px(12)))
            button = self.fixed(w.Button(rows, command=commands[key], height=34, padding=14, kind="quiet"), texts[key])
            button.grid(row=row, column=3, sticky="e")
            if key != "rekordbox":                 # choosing another Rekordbox is always possible
                button.grid_remove()
            self.setup_marks[key], self.setup_labels[key], self.setup_buttons[key] = mark, label, button
        self.setup_driver_button = self.setup_buttons["driver"]
        self.build_rekordbox_choice(rows, STEP_KEYS.index("rekordbox") * 2 + 2)
        self.build_mapping_guide(tab)
        self.build_general(tab)

    def build_general(self, tab):
        """Settings that belong to no profile."""
        px = w.look(tab).px
        card = w.Card(tab)
        card.grid(row=2, column=0, sticky="ew", pady=(px(12), 0))
        card.columnconfigure(0, weight=1)
        self.fixed(w.Label(card, "strong"), "win.general").grid(row=0, column=0, sticky="w", pady=(0, px(10)))
        self.saved_label(card).grid(row=0, column=1, sticky="e", pady=(0, px(10)))
        line = w.Flow(card)
        line.grid(row=1, column=0, columnspan=2, sticky="ew")
        choice = line.add(tk.Frame(line, bg=w.CARD))
        self.language_label = self.fixed(w.Label(choice), "win.language")
        self.language_label.pack(side="left", padx=(0, px(12)))
        self.language_box = w.Select(choice, 150, LANGUAGE_NAMES.values())
        self.language_box.pack(side="left")
        self.language_box.bind("<<ComboboxSelected>>", lambda _event: self.language_chosen())
        self.open_switch = line.add(self.fixed(w.Switch(line, self.open_var, self.open_rekordbox_ticked), "win.open_rekordbox"))
        self.autostart_switch = line.add(self.fixed(w.Switch(line, self.autostart_var, self.autostart_ticked), "win.autostart"))

    def build_rekordbox_choice(self, rows, row):
        """Below the Rekordbox line: the list of versions, a field for a path, one note."""
        px = w.look(rows).px
        box = tk.Frame(rows, bg=w.CARD)
        box.grid(row=row, column=1, columnspan=3, sticky="ew", padx=(px(4), 0), pady=(px(2), px(8)))
        box.columnconfigure(1, weight=1)
        self.version_box = w.Select(box, 300)
        self.version_box.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.version_box.bind("<<ComboboxSelected>>", lambda _event: self.version_chosen())
        self.remove_button = self.fixed(w.Button(box, command=self.remove_version, kind="quiet"), "setup.path.remove")
        self.remove_button.grid(row=0, column=2, sticky="ew", padx=(px(10), 0))
        self.fixed(w.Label(box, "text", w.MUTED), "setup.path.paste").grid(row=1, column=0, sticky="w", pady=(px(8), 0))
        self.path_entry = w.Field(box, self.path_var)
        self.path_entry.grid(row=1, column=1, sticky="ew", padx=(px(10), 0), pady=(px(8), 0))
        self.path_entry.entry.bind("<Return>", lambda _event: self.path_applied())
        self.fixed(w.Button(box, command=self.path_applied, kind="quiet"), "setup.path.use"
                   ).grid(row=1, column=2, sticky="ew", padx=(px(10), 0), pady=(px(8), 0))
        self.path_note = w.WrapLabel(box, "text", ACCENT)
        self.path_note.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(px(8), 0))
        self.path_note.grid_remove()

    def build_mapping_guide(self, tab):
        px = w.look(tab).px
        guide = w.Card(tab)
        self.mapping_guide = guide
        guide.grid(row=1, column=0, sticky="ew", pady=(px(12), 0))
        guide.columnconfigure(2, weight=1)
        self.fixed(w.Label(guide, "strong"), "setup.name.mapping").grid(row=0, column=0, columnspan=3, sticky="w")
        self.fixed(w.WrapLabel(guide, "text", w.MUTED), "setup.mapping.intro"
                   ).grid(row=1, column=0, columnspan=3, sticky="ew", pady=(0, px(8)))
        for number in range(1, 6):
            guide.rowconfigure(number + 1, minsize=px(44))
            w.Label(guide, "strong", ACCENT, text=str(number)).grid(row=number + 1, column=0, sticky="w", padx=(0, px(14)))

        def button(number, key, command):
            made = self.fixed(w.Button(guide, command=command, height=36, padding=14, kind="quiet"), key)
            made.grid(row=number + 1, column=1, sticky="ew", padx=(0, px(14)))
            return made

        def text(number, key=None, column=2):
            label = w.WrapLabel(guide)
            if key:
                self.fixed(label, key)
            label.grid(row=number + 1, column=column, columnspan=3 - column, sticky="ew")
            return label

        self.guide_start, self.guide_start_state = button(1, "setup.mapping.step1.button", self.start), text(1)
        self.guide_open, self.guide_open_state = button(2, "setup.mapping.step2.button", self.open_rekordbox), text(2)
        text(3, "setup.mapping.step3", column=1)
        button(4, "setup.mapping.step4.button", self.copy_mapping_path)
        self.guide_path_state = text(4, "setup.mapping.step4")
        text(5, "setup.mapping.step5", column=1)
        bar = tk.Frame(guide, bg=w.CARD)
        bar.grid(row=7, column=0, columnspan=3, sticky="w", pady=(px(8), 0))
        self.fixed(w.Button(bar, command=self.open_mapping_folder, height=36, padding=14, kind="quiet"), "setup.mapping.open"
                   ).pack(side="left")
        self.guide_close = self.fixed(w.Button(bar, command=self.toggle_guide, height=36, padding=14, kind="quiet"),
                                      "setup.mapping.close")
        self.guide_close.pack(side="left", padx=(px(10), 0))
        self.guide_shown = False
        guide.grid_remove()

    # ---- the list ------------------------------------------------------------------------------
    def step_states(self):
        return {check.key: check.state for check in self.setup_results or ()}

    def render_setup(self):
        if self.setup_results is None:
            self.render_choice()
            return
        for check in self.setup_results:
            if check.key == "mapping" and check.state == einrichtung.OK and self.profile_missing:
                self.profile_missing = False                 # the mapping is fine now: the orange note goes, no restart
                self.refresh_status()
            if check.key == "driver":
                self.driver_known = check.state == einrichtung.OK
                self.driver_checked(check.state == einrichtung.MISSING)
            mark, color = MARKS[check.state]
            self.setup_marks[check.key].configure(text=mark, fg=color)
            values = check.text_values()
            if values.get("version") == "?":
                values["version"] = t("setup.rekordbox.unknown_version")
            self.setup_labels[check.key].configure(text=t(check.text_key, **values))
            button = self.setup_buttons[check.key]
            if check.key == "rekordbox" or check.state not in READY:
                button.grid()
            elif check.state == einrichtung.OK:
                button.grid_remove()
        self.render_choice()
        self.render_driver_button()
        states = self.step_states()
        done = all(states.get(key) in READY for key in STEP_KEYS)
        self.setup_summary.configure(text=t("setup.done") if done else "")
        self.render_guide()

    def render_driver_button(self):
        self.setup_driver_button.state(["disabled"] if self.driver_state == "working" else ["!disabled"])

    def run_setup_check(self, quiet=True, auto=False):
        """Look again. `auto`: the regular round, which does not test a driver that was fine (no new test port)."""
        self.setup_checked_at = monotonic()
        if self.setup_check is not None:
            self.setup_results = self.setup_check()
            self.render_setup()
            return
        if self.setup_busy:
            self.setup_again = self.setup_again or not auto
            return
        self.setup_busy = True
        driver = True if auto and self.driver_known else None
        threading.Thread(target=self.setup_worker, args=(self.saved.rekordbox_path, self.saved.rekordbox_own, driver),
                         name="setup", daemon=True).start()

    def setup_worker(self, path_text, own, driver):
        try:
            installs = einrichtung.search() if self.installs is None else self.installs
            checks = einrichtung.check_all(path_text=path_text, own=own, installs=installs, driver=driver)
            self.setup_queue.put((checks, installs))
        except Exception as error:                   # a failed check must never end anything
            self.setup_queue.put(error)

    def setup_done(self, result):
        """The result of a check that ran in its thread."""
        self.setup_busy = False
        if self.setup_again:                         # it looked at the choice of before
            self.setup_again = False
            self.run_setup_check()
        elif not isinstance(result, Exception):
            self.setup_results, self.found_installs = result
            self.update_selection()
            self.render_setup()

    def setup_refresh_step(self):
        """From the window's poll: while the list is in front it looks again every few seconds."""
        if monotonic() - self.setup_checked_at > REFRESH_S and self.tabs.select() == str(self.setup_tab):
            self.run_setup_check(auto=True)

    # ---- the guide for the mapping ---------------------------------------------------------------
    def toggle_guide(self):
        self.guide_shown = not self.guide_shown
        if self.guide_shown:
            self.mapping_guide.grid()
            self.render_guide()
            self.setup_tab.see(self.mapping_guide)
        else:
            self.mapping_guide.grid_remove()

    def render_guide(self):
        if not self.guide_shown:
            return
        running = self.state == "running"
        alive = self.bridge is not None and self.bridge.alive
        rekordbox = self.rekordbox is not None and self.rekordbox.running
        self.guide_start.state(["disabled"] if alive or self.closing else ["!disabled"])
        self.guide_start_state.configure(text=t("setup.mapping.running") if running else
                                         t("setup.mapping.wait") if alive else t("setup.mapping.step1"))
        self.guide_open.state(["!disabled"] if running else ["disabled"])
        self.guide_open_state.configure(text=t("setup.mapping.rb_running") if rekordbox else
                                        t("setup.mapping.step2") if running else t("setup.mapping.wait"))

    def copy_mapping_path(self):
        self.copier(str(PROFILE_SOURCE))
        self.guide_path_state.configure(text=t("setup.mapping.path_copied") + " \u2013 " + t("setup.mapping.step4"))

    def open_mapping_folder(self):
        folder = ROOT / "mappings"
        if not folder.is_dir():
            self.inform(t("win.dlg.guide.title"), t("setup.mapping.nofolder", path=folder))
            return
        self.opener(str(folder))

    # ---- which Rekordbox ------------------------------------------------------------------------
    def choose_rekordbox_file(self, initial):
        return filedialog.askopenfilename(parent=self.root, title="rekordbox.exe", initialdir=initial or None,
                                          filetypes=[("rekordbox.exe", "rekordbox.exe")])

    def update_selection(self):
        self.selection = einrichtung.select(self.saved.rekordbox_path, self.saved.rekordbox_own,
                                            self.found_installs or [])
        self.refresh_status()

    def version_name(self, item):
        """Only the version; the folder too when the list holds the same version twice."""
        name = item.version or t("setup.rekordbox.unknown_version")
        if [other.version for other in self.selection.items].count(item.version) > 1 or item.version is None:
            folder = str(item.path.parent)
            name += " \u2013 " + (folder if len(folder) <= 40 else folder[:12] + " \u2026 " + folder[-25:])
        return name if item.present else t("setup.path.gone", version=name)

    def render_choice(self):
        items, chosen, target = self.selection.items, self.selection.chosen, self.selection.target
        automatic = einrichtung.select("", self.saved.rekordbox_own, self.found_installs or []).target
        self.version_box.configure(values=[
            t("setup.path.automatic_version", version=automatic.version) if automatic is not None and automatic.version
            else t("setup.path.automatic"), *map(self.version_name, items)])
        self.version_box.current(0 if chosen is None else items.index(chosen) + 1)
        self.remove_button.state(["!disabled"] if chosen is not None and chosen.own else ["disabled"])
        text = ""
        if self.path_problem:
            text = t(self.path_problem) + " " + t("setup.path.kept")
        elif self.selection.missing:
            text = self.missing_text()
        elif self.step_states().get("rekordbox") == einrichtung.WARN and target is not None:
            text = t("setup.path.limits")
        elif any(check.text_key == "setup.rekordbox.by_version" for check in self.setup_results or ()):
            text = t("setup.path.by_version")
        self.path_note.configure(text=text)
        if text:
            self.path_note.grid()
        else:
            self.path_note.grid_remove()

    def missing_text(self):
        target = self.selection.target
        if target is None:
            return t("setup.path.missing_none")
        return t("setup.path.missing_uses", version=target.version or t("setup.rekordbox.unknown_version"))

    def choose_version(self, path, own=None):
        """Save the choice ("" = automatic), show it at once and check it. False: it could not be saved."""
        changes = {"rekordbox_path": str(path)}
        if own is not None:
            changes["rekordbox_own"] = tuple(own)
        if not self.save_section(**changes):
            self.render_choice()
            return False
        self.path_problem = None
        self.update_selection()
        mark, color = MARKS[einrichtung.UNKNOWN]
        self.setup_marks["rekordbox"].configure(text=mark, fg=color)
        self.setup_labels["rekordbox"].configure(text=t("setup.path.checking"))
        self.setup_results = [check for check in self.setup_results or () if check.key != "rekordbox"]
        self.render_setup()
        self.run_setup_check()
        return True

    def version_chosen(self):
        index = self.version_box.current()
        self.choose_version(self.selection.items[index - 1].path if index > 0 else "")

    def use_path(self, text):
        """A file or folder the user named: checked at once. A wrong one is refused and the choice of before stays."""
        path, problem = einrichtung.check_choice(text)
        if problem:
            self.path_problem = problem
            self.render_choice()
            return
        known = next((item for item in self.selection.items if einrichtung.same_path(item.path, path)), None)
        own = self.saved.rekordbox_own if known else (*self.saved.rekordbox_own, str(path))
        if self.choose_version(known.path if known else path, own):
            self.path_var.set("")

    def path_applied(self):
        self.use_path(self.path_var.get())

    def path_browse(self):
        target = self.selection.target
        chosen = self.chooser(str(target.path.parent) if target else "")
        if chosen:
            self.use_path(chosen)

    def remove_version(self):
        """Takes the entry out of the list; the file itself is never touched."""
        item = self.selection.chosen
        if item is not None and item.own:
            self.choose_version("", [text for text in self.saved.rekordbox_own
                                     if not einrichtung.same_path(text, item.path)])
