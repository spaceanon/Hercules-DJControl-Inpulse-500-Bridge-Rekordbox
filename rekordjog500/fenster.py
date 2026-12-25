"""The window: start and stop the bridge, choose the pad groups, set the winding speed.

tkinter only, English and German, no new dependency. The bridge runs as a process of its own (bridge_process.py),
so this window can never slow down the jog wheels or MIDI. Start it with "2 - START WINDOW.bat"
or `pythonw -m rekordjog500.fenster`.
"""

import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from time import monotonic

from .errors import describe, without_user
from . import autostart as autostart_module
from . import driver_check
from . import einrichtung
from . import error_report
from . import loopmidi
from . import settings as settings_file
from . import widgets as w
from .bridge_process import BridgeProcess
from .ddj_sx_protocol import (BEND_PERCENT_DEFAULT, BEND_PERCENT_MAX, BEND_PERCENT_MIN, SEARCH_PERCENT_DEFAULT, SEARCH_PERCENT_MAX,
                              SEARCH_PERCENT_MIN)
from .pad_direct import PAGE_COUNT
from .pad_groups import GROUP_BY_KEY, GROUPS, SLOT_LABELS
from .pfade import EDITION, FROZEN, LOGS, ROOT, WINDOW_ICON
from .profile_view import ProfileBar
from .setup_view import SetupTab
from .single_instance import EDITION_MUTEX, WINDOW_MUTEX, ShowSignal, single_instance
from .system_status import hercules_connected, rekordbox_running, rekordbox_state
from .texte import LANGUAGE_NAMES, choose, language, set_language, t
from .widgets import ACCENT, GREEN, GREY, RED
from .window_link import parse_event

TITLE = "Inpulse 500 Bridge Rekordbox"
VERSION = "1.0.0"
POLL_MS = 150            # how often the window takes over messages from the bridge and the status thread
STATUS_S = 2.            # how often the status thread looks at the Hercules and Rekordbox
HIGHLIGHT_MS = 1500
DRIVER_RECHECK_S = 3.       # after the loopMIDI installer started: look for the driver this often ...
DRIVER_WAIT_S = 900.        # ... for this long
PROFILE_RECHECK_S = 5.     # how often the missing-mapping note checks the profile again
LOG_LINES = 2000
ORANGE = ACCENT            # something is not as it should be, but works
SIZE, SMALLEST = (940, 680), (840, 420)      # of the window at 100 percent


def group_text(group):
    """Name of a pad group in the window: the same in both languages."""
    return group.label


def group_texts():
    return [group_text(group) for group in GROUPS]


def key_by_text():
    return {group_text(group): group.key for group in GROUPS}


def pages_note():
    """How many pages each group has, from the numbers the bridge counts with."""
    by_count = {}
    for group in GROUPS:
        if group.key in PAGE_COUNT:
            by_count.setdefault(PAGE_COUNT[group.key], []).append(group.label)
    return " · ".join([t("win.pages.two"), *(f"{count}: {', '.join(names)}" for count, names in sorted(by_count.items()))])


def enable_dpi_awareness():
    """Sharp text at 125 and 150 percent Windows scaling instead of a blurred bitmap."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


class App(ProfileBar, SetupTab):
    def __init__(self, root, *, bridge_factory=BridgeProcess, status=None, settings_path=None,
                 ask=None, inform=None, start_status_thread=True, rekordbox_check=None, opener=None,
                 setup_check=None, launcher=None, installs=None, tray_factory=None, autostart_api=None,
                 show_signal=None, from_windows=False, chooser=None, loopmidi_installer=None, driver_probe=None,
                 copier=None, ask_name=None, choose_save=None, choose_open=None, driver_hint=None):
        self.root = root
        self.bridge_factory = bridge_factory
        self.settings_path = Path(settings_path) if settings_path else settings_file.settings_path()
        self.ask = ask or self.ask_dialog
        self.inform = inform or self.inform_dialog
        self.driver_hint = driver_hint or self.driver_hint_dialog     # (done): shows the note, then done(never again)
        self.hint_open = False
        self.opener = opener or os.startfile
        self.launcher = launcher or os.startfile          # opens the Rekordbox program (a placeholder in tests)
        self.installs = installs                        # replaces the search for installations (tests)
        self.chooser = chooser or self.choose_rekordbox_file   # "Browse" for the Rekordbox path (a placeholder in tests)
        self.ask_name = ask_name or self.ask_for_name       # (title, text, suggestion) -> name or None
        self.choose_save, self.choose_open = choose_save or self.choose_save_file, choose_open or self.choose_open_file
        self.jog_job = self.saved_job = None                # waiting `after` calls: save a slider, hide "Saved"
        self.open_pending = False
        self.tray_factory = tray_factory or self.make_tray
        self.autostart_api = autostart_api or autostart_module
        self.show_signal = show_signal
        self.from_windows = from_windows               # Windows started the program: small, the bridge starts by itself
        self.auto_run = from_windows
        self.auto_failures = 0
        self.poll_errors = set()                             # unexpected errors already named in the log
        self.auto_notes = set()
        self.hercules_seen = None
        self.quitting = False
        self.tray = None
        self.tray_queue = queue.Queue()
        self.copier = copier or self.copy_to_clipboard   # "Copy the file path" (a stand-in in tests)
        self.hercules_lost = False       # the bridge says: the device is gone, it waits
        if driver_probe is None:                          # does the virtual MIDI driver work? (tests: the replaced checks)
            driver_probe = driver_check.driver_works if setup_check is None else lambda: not any(
                check.key == "driver" and check.state == einrichtung.MISSING for check in setup_check())
        self.driver_probe = driver_probe
        self.probe_queue = queue.Queue()
        self.probing = False             # the driver test after a failed start is running
        self.setup_check = setup_check       # replaces einrichtung.check_all (tests); then it runs without a thread
        self.setup_queue = queue.Queue()
        self.setup_results = None
        self.setup_checked_at = 0.
        self.loopmidi_installer = loopmidi_installer or loopmidi.install     # downloads and starts loopMIDI (tests: a stand-in)
        self.loopmidi_queue = queue.Queue()
        self.report_maker, self.report_shower = error_report.create, error_report.show_in_folder     # (tests: stand-ins)
        self.report_queue = queue.Queue()
        self.driver_state = None          # None (fine or not known yet) | missing | working | started | page (+ driver_reason)
        self.driver_reason = ""
        self.driver_wait_until = 0.
        self.status_source = status or self.read_status
        self.rekordbox_check = rekordbox_check or rekordbox_running
        self.lines = queue.Queue()
        self.status_queue = queue.Queue()
        self.bridge = None
        self.state = "stopped"            # stopped | starting | running | ending
        self.user_stop = False
        self.closing = False
        self.last_text = ""
        self.hercules = False
        self.rekordbox = None
        self.profile_missing = False      # the bridge says: the new pad groups need the new Rekordbox mapping
        self.highlight_jobs = {}
        self.stop_status = threading.Event()
        self.first_start = not self.settings_path.exists()
        self.texts_of = []                # (widget, option, key) of every fixed text: re-set when the language changes
        saved, _notice = settings_file.load(self.settings_path)
        set_language(choose(saved.language))
        self.build()
        self.load_settings_into_fields()
        self.apply_language()
        self.run_setup_check()
        self.sync_autostart_box()
        if self.first_start:                  # the very first start: the Setup list is in front
            self.tabs.select(self.setup_tab)
            self.save_section(setup_seen=True)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self.on_exception
        root.after(POLL_MS, self.poll)
        if start_status_thread:
            threading.Thread(target=self.status_loop, name="status", daemon=True).start()

    def copy_to_clipboard(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def ask_dialog(self, title, text):
        return w.Dialog(self.root, title, text, [(t("dlg.yes"), True, "normal"), (t("dlg.no"), False, "accent")], False).run()

    def inform_dialog(self, title, text):
        w.Dialog(self.root, title, text, [(t("dlg.ok"), None, "accent")]).run()

    def driver_hint_dialog(self, done):
        """Not from inside `poll`: the window keeps following the bridge while the note is open."""
        def show():
            never = tk.BooleanVar(self.root, False)
            w.Dialog(self.root, t("win.dlg.sx_driver.title"), t("win.dlg.sx_driver.text"), [(t("dlg.ok"), None, "accent")],
                     tick=(t("dlg.never_again"), never)).run()
            try:
                off = bool(never.get())
            except tk.TclError:                         # the whole window was closed
                return
            done(off)

        self.root.after_idle(show)

    # ---- construction -------------------------------------------------------------------------
    def build(self):
        root = self.root
        root.title(TITLE)
        root.configure(bg=w.BG)
        px = w.look(root).px
        outer = tk.Frame(root, bg=w.BG, padx=px(28), pady=px(20))
        outer.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        head = tk.Frame(outer, bg=w.BG)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        w.Label(head, "title", text=TITLE).grid(row=0, column=0, sticky="sw")
        self.version_label = w.Label(head, "small", w.MUTED)
        self.version_label.grid(row=1, column=0, sticky="nw")
        self.guide_button = self.fixed(w.Button(head, command=self.open_guide, height=48, radius=24), "win.guide")
        self.guide_button.grid(row=0, column=1, rowspan=2)
        self.run_button = w.Button(head, command=self.toggle_run, height=48, radius=24, minwidth=148, font="strong", kind="accent")
        self.run_button.grid(row=0, column=2, rowspan=2, padx=(px(10), 0))

        tiles = tk.Frame(outer, bg=w.BG)
        tiles.grid(row=1, column=0, sticky="ew", pady=(px(16), 0))
        self.dots, self.texts = [], []
        for column, key in enumerate(("win.tile.hercules", "win.tile.bridge", "win.tile.rekordbox")):
            tiles.columnconfigure(column, weight=1, uniform="tile")
            tile = w.Card(tiles, radius=12, pad=(16, 9))
            tile.grid(row=0, column=column, sticky="ew", padx=w.between(tiles, 12, column, 3))
            tile.columnconfigure(1, weight=1)
            dot = w.Dot(tile)
            dot.grid(row=0, column=0, rowspan=2, padx=(0, px(12)))
            self.fixed(w.Label(tile, "small", w.MUTED), key).grid(row=0, column=1, sticky="w")
            text = w.Label(tile, "strong")
            text.grid(row=1, column=1, sticky="w")
            self.dots.append(dot)
            self.texts.append(text)

        self.banner = w.Card(outer, w.FIELD, 12, (16, 10))          # what is wrong: above the tabs, so it is on every one
        self.banner.grid(row=2, column=0, sticky="ew", pady=(px(12), 0))
        self.banner.columnconfigure(1, weight=1)
        self.banner_dot = w.Dot(self.banner)
        self.banner_dot.grid(row=0, column=0, padx=(0, px(12)))
        self.notice = w.WrapLabel(self.banner, "medium")
        self.notice.grid(row=0, column=1, sticky="ew")
        self.driver_button = self.fixed(w.Button(self.banner, command=self.install_loopmidi), "loopmidi.button")
        self.driver_button.grid(row=0, column=2, padx=(px(12), 0))
        self.driver_button.grid_remove()

        self.open_var, self.autostart_var = tk.BooleanVar(root, False), tk.BooleanVar(root, False)
        self.saved_var = tk.StringVar(root, "")
        bar = tk.Frame(outer, bg=w.BG)
        bar.grid(row=3, column=0, sticky="ew", pady=(px(16), px(16)))
        bar.columnconfigure(1, weight=1)
        host = tk.Frame(outer, bg=w.BG)
        host.grid(row=4, column=0, sticky="nsew")
        host.columnconfigure(0, weight=1)
        host.rowconfigure(0, weight=1)
        self.tabs = w.Tabs(bar, host)
        self.tabs.grid(row=0, column=0, sticky="w")
        self.build_profile_bar(bar).grid(row=0, column=2, sticky="e")
        self.tab_keys = []
        self.build_pads_tab(self.page("win.tab.pads"))
        self.build_jog_tab(self.page("win.tab.jog"))
        self.build_setup_tab(self.page("win.tab.setup"))
        self.setup_tab = self.tabs.pages[-1]
        self.build_log_tab(self.page("win.tab.log", scroll=False))
        self.fixed(w.Label(outer, "small", GREY), "unofficial.short").grid(row=5, column=0, sticky="w", pady=(px(10), 0))
        root.bind("<Control-Tab>", lambda _event: self.tabs.turn(1))
        root.bind("<Control-Shift-Tab>", lambda _event: self.tabs.turn(-1))

    def page(self, key, scroll=True):
        """A new tab; returns the frame its content goes into."""
        page = w.ScrollArea(self.tabs.host) if scroll else tk.Frame(self.tabs.host, bg=w.BG)
        self.tabs.add(page)
        self.tab_keys.append((page, key))
        inner = page.inner if scroll else page
        inner.columnconfigure(0, weight=1)
        return inner

    def saved_label(self, parent):
        """"Saved" in green: one on every tab, all show the same."""
        return w.Label(parent, "medium", GREEN, textvariable=self.saved_var)

    def build_pads_tab(self, tab):
        px = w.look(tab).px
        card = w.Card(tab)
        card.grid(row=0, column=0, sticky="ew")
        self.slot_boxes = []
        for layer, caption in enumerate(("win.pads.no_shift", "win.pads.shift")):
            self.fixed(w.Label(card, "strong"), caption).grid(row=layer * 2, column=0, columnspan=4, sticky="w",
                                                             pady=(px(16) if layer else 0, px(8)))
            for column in range(4):
                card.columnconfigure(column, weight=1, uniform="slot")
                box = w.Select(card, 150, group_texts(), SLOT_LABELS[layer * 4 + column].replace(" + SHIFT", "").upper())
                box.grid(row=layer * 2 + 1, column=column, sticky="ew", padx=w.between(card, 12, column, 4))
                box.bind("<<ComboboxSelected>>", lambda _event: self.pads_changed())
                self.slot_boxes.append(box)
        pages = w.Card(tab)
        pages.grid(row=1, column=0, sticky="ew", pady=(px(12), 0))
        pages.columnconfigure(0, weight=1)
        self.fixed(w.Label(pages, "strong"), "win.pages.title").grid(row=0, column=0, sticky="w", pady=(0, px(6)))
        self.saved_note = self.saved_label(pages)
        self.saved_note.grid(row=0, column=0, columnspan=2, sticky="ne")
        self.cycle_var, self.scroll_var = tk.BooleanVar(tab, True), tk.BooleanVar(tab, True)

        def line(row, key, variable, command):
            """Name and a small note on the left, the switch on the right; a click on the words switches too."""
            name = self.fixed(w.Label(pages, "text"), key)
            name.grid(row=row, column=0, sticky="w")
            note = w.WrapLabel(pages, "small", w.MUTED)
            note.grid(row=row + 1, column=0, sticky="ew")
            switch = w.Switch(pages, variable, command)
            switch.grid(row=row, column=1, rowspan=2, sticky="e", padx=(px(16), 0))
            for words in (name, note):
                words.bind("<ButtonRelease-1>", lambda _event: switch.clicked())
            return switch, name, note

        self.cycle_switch, _name, self.cycle_note = line(1, "win.pages.cycle", self.cycle_var, self.cycle_ticked)
        tk.Frame(pages, bg=w.LINE, height=max(1, px(1))).grid(row=3, column=0, columnspan=2, sticky="ew", pady=px(8))
        self.scroll_switch, self.scroll_name, self.scroll_note = line(4, "win.pages.scroll", self.scroll_var, self.scroll_ticked)
        self.fixed(self.scroll_note, "win.pages.scroll.note")

    def build_jog_tab(self, tab):
        px = w.look(tab).px
        self.percent, self.bend = tk.IntVar(tab, SEARCH_PERCENT_DEFAULT), tk.IntVar(tab, BEND_PERCENT_DEFAULT)

        def section(row, title, text, caption, variable, low, high):
            card = w.Card(tab)
            card.grid(row=row, column=0, sticky="ew", pady=(px(12) if row else 0, 0))
            card.columnconfigure(1, weight=1)
            self.fixed(w.Label(card, "strong"), title).grid(row=0, column=0, columnspan=3, sticky="w")
            self.fixed(w.WrapLabel(card, "text", w.MUTED), text).grid(row=1, column=0, columnspan=3, sticky="ew", pady=(px(4), px(12)))
            self.fixed(w.Label(card, "medium"), caption).grid(row=2, column=0, sticky="w", padx=(0, px(16)))
            slider = w.Slider(card, variable, low, high, 5, lambda _value: self.jog_changed())
            slider.grid(row=2, column=1, sticky="ew")
            value = w.Label(card, "strong", width=6)
            value.configure(anchor="e")
            value.grid(row=2, column=2, sticky="e", padx=(px(8), 0))
            ends = tk.Frame(card, bg=w.CARD)
            ends.grid(row=3, column=1, sticky="ew")
            w.Label(ends, "small", GREY, text=f"{low} %").pack(side="left")
            w.Label(ends, "small", GREY, text=f"{high} %").pack(side="right")
            return slider, value

        self.scale, self.percent_label = section(0, "win.jog.title", "win.jog.native.text", "win.jog.speed", self.percent,
                                                 SEARCH_PERCENT_MIN, SEARCH_PERCENT_MAX)
        self.bend_scale, self.bend_label = section(1, "win.jog.bend.title", "win.jog.bend.text", "win.jog.strength", self.bend,
                                                   BEND_PERCENT_MIN, BEND_PERCENT_MAX)
        row = tk.Frame(tab, bg=w.BG)
        row.grid(row=2, column=0, sticky="ew", pady=(px(14), 0))
        row.columnconfigure(0, weight=1)
        self.fixed(w.WrapLabel(row, "small", w.MUTED), "win.jog.footer").grid(row=0, column=0, sticky="ew")
        self.saved_label(row).grid(row=0, column=1, sticky="ne", padx=(px(12), 0))

    def build_log_tab(self, tab):
        px = w.look(tab).px
        tab.rowconfigure(0, weight=1)
        card = w.Card(tab, pad=(16, 12))
        card.grid(row=0, column=0, sticky="nsew")
        card.columnconfigure(0, weight=1)
        card.rowconfigure(0, weight=1)
        self.log = tk.Text(card, height=4, width=20, wrap="word", font=w.look(tab).mono, state="disabled", bg=w.CARD, fg=w.TEXT,
                           relief="flat", bd=0, highlightthickness=px(1), highlightbackground=w.CARD, highlightcolor=ACCENT,
                           selectbackground=ACCENT, selectforeground=w.DARK, insertbackground=w.TEXT, spacing1=px(2), takefocus=1)
        scroll = w.Scrollbar(card, self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns", padx=(px(6), 0))
        bar = tk.Frame(tab, bg=w.BG)
        bar.grid(row=1, column=0, sticky="ew", pady=(px(12), 0))
        bar.columnconfigure(2, weight=1)
        self.fixed(w.Button(bar, command=self.open_logs), "win.logs.open").grid(row=0, column=0)
        self.report_button = self.fixed(w.Button(bar, command=self.create_report), "win.report.button")
        self.report_button.grid(row=0, column=1, padx=(px(10), 0))
        self.saved_label(bar).grid(row=0, column=2, sticky="e")

    # ---- language -----------------------------------------------------------------------------
    def fixed(self, widget, key, option="text"):
        """Remember a text that follows the language, set it now, return the widget."""
        self.texts_of.append((widget, option, key))
        widget.configure(**{option: t(key)})
        return widget

    def apply_language(self):
        """Every visible text in the language now chosen; nothing is rebuilt and nothing restarts."""
        for widget, option, key in self.texts_of:
            widget.configure(**{option: t(key)})
        for tab, key in self.tab_keys:
            self.tabs.tab(tab, text=t(key))
        self.cycle_note.configure(text=pages_note())
        self.language_box.set(LANGUAGE_NAMES[language()])
        self.version_label.configure(text=t("win.version", version=VERSION))
        self.root.title(TITLE)
        self.show_values()
        self.render_setup()
        self.refresh_status()

    def language_chosen(self):
        names = {name: code for code, name in LANGUAGE_NAMES.items()}
        code = names.get(self.language_box.get(), language())
        if code == language():
            return
        set_language(code)
        self.save_jog()
        self.apply_language()
        self.save_section(language=code)          # the bridge follows from the same file

    # ---- the virtual MIDI driver (loopMIDI) -----------------------------------------------------
    def driver_checked(self, missing):
        """The check found the driver missing or present: the note, the buttons and the waiting follow."""
        if missing:
            if self.driver_state is None:
                self.driver_state = "missing"
                self.refresh_status()
            return
        if self.driver_state is not None:
            waited = self.driver_state in ("started", "page", "working")
            self.driver_state = None
            self.driver_wait_until = 0.
            if waited:
                self.log_line(t("win.log.driver_found"))
            self.refresh_status()

    def driver_missing_dialog(self):
        """The bridge could not start because the driver is missing: say so, with the same "Install loopMIDI"."""
        self.driver_checked(True)
        self.run_setup_check(quiet=True)
        if self.ask(t("win.dlg.driver.title"), t("win.dlg.driver.text")):
            self.install_loopmidi()

    def install_loopmidi(self):
        """"Install loopMIDI": download from the official page and start the installer (a thread, the window stays free)."""
        if self.driver_state == "working":
            return
        self.driver_state = "working"
        self.log_line(t("win.log.loopmidi_download"))
        self.refresh_status()
        threading.Thread(target=self.loopmidi_worker, args=(self.loopmidi_installer, self.loopmidi_queue),
                         name="loopmidi", daemon=True).start()

    @staticmethod
    def loopmidi_worker(installer, results):
        """Runs in a thread that knows nothing of the window (no widget is touched or kept alive from here)."""
        try:
            results.put(installer())
        except Exception as error:                     # the installer helper falls back by itself; this is the last net
            results.put(("page", type(error).__name__))

    def loopmidi_done(self, result):
        kind, detail = result
        if kind == "started":
            self.driver_state = "started"
            self.driver_wait_until = monotonic() + DRIVER_WAIT_S
            self.log_line(t("win.log.loopmidi_started"))
        else:
            self.driver_state, self.driver_reason = "page", str(detail)
            self.driver_wait_until = monotonic() + DRIVER_WAIT_S
            self.log_line(t("win.log.loopmidi_page", reason=detail))
        self.run_setup_check(quiet=True)
        self.refresh_status()

    def driver_notice(self):
        state = self.driver_state
        if state is None:
            return ""
        if state == "page":
            return t("loopmidi.page", reason=self.driver_reason)
        return t({"missing": "win.notice.driver_missing", "working": "loopmidi.working",
                  "started": "loopmidi.started"}[state])

    # ---- start with Windows, the icon next to the clock -----------------------------------------
    @staticmethod
    def make_tray(on_command, labels, tip):
        from .tray import Tray

        return Tray(on_command, labels, tip)

    def tray_labels(self):
        return {name: t(f"tray.{name}") for name in ("open", "start", "stop", "quit")}

    def sync_autostart_box(self):
        """The Run entry is the truth; the tick and the icon follow it."""
        try:
            on = bool(self.autostart_api.is_set())
        except OSError:
            on = False
        self.autostart_var.set(on)
        self.update_tray(on)

    def autostart_ticked(self):
        on = self.autostart_var.get()
        try:
            if on:
                self.autostart_api.enable()
            else:
                self.autostart_api.disable()
        except OSError as error:
            self.autostart_var.set(not on)
            self.log_line(t("win.log.autostart_failed", error=describe(error)))
            self.inform(t("win.dlg.autostart_failed.title"), t("win.dlg.autostart_failed.text", error=error))
            return
        self.save_section(autostart=on)
        self.log_line(t("win.log.autostart_on" if on else "win.log.autostart_off"))
        self.update_tray(on)

    def update_tray(self, on):
        if on and self.tray is None:
            tray = self.tray_factory(self.tray_queue.put, self.tray_labels(), t("tray.tip"))
            if tray.start():
                self.tray = tray
            else:
                self.log_line(t("win.log.tray_failed"))
                if self.from_windows:
                    self.show_window()
        elif not on and self.tray is not None:
            self.tray.stop()
            self.tray = None

    def show_window(self):
        bring_to_front(self.root)

    def handle_tray(self, command):
        if command == "open":
            self.show_window()
        elif command == "start":
            self.auto_run = self.auto_run or self.from_windows
            self.start()
        elif command == "stop":
            self.stop()
        elif command == "quit":
            self.quitting = True
            if self.rekordbox is not None and self.rekordbox.running:
                self.show_window()                  # the question about the running Rekordbox needs the window
            self.on_close()
            if not self.closing:
                self.quitting = False

    def auto_step(self):
        """Started by Windows: wait quietly for the Hercules, start the bridge, never touch a running Rekordbox."""
        if not self.auto_run or self.closing or self.state != "stopped" or self.user_stop or self.probing:
            return
        if not self.hercules:
            if "waiting" not in self.auto_notes:
                self.auto_notes.add("waiting")
                self.log_line(t("win.log.waiting_hercules"))
            return
        if self.rekordbox is not None and self.rekordbox.running:
            if "rekordbox" not in self.auto_notes:
                self.auto_notes.add("rekordbox")
                self.log_line(t("win.log.auto_rb_running"))
                self.show_window()
                self.inform(t("win.dlg.rb_open.title"), t("win.dlg.rb_open.text"))
            return
        self.auto_notes.discard("rekordbox")
        if "waiting" in self.auto_notes:
            self.auto_notes.discard("waiting")
            self.log_line(t("win.log.hercules_back"))
        self.start()

    def note_hercules(self):
        """A Hercules that disappears while the bridge runs is reported clearly (the bridge itself is not touched)."""
        if self.hercules_seen and not self.hercules and self.state == "running":
            self.log_line(t("win.log.hercules_gone"))
        self.hercules_seen = self.hercules

    def open_rekordbox_ticked(self):
        self.save_section(open_rekordbox=self.open_var.get())

    def open_rekordbox(self):
        """Open the chosen Rekordbox (automatic: the newest found) unless one runs already. Never closes anything."""
        try:
            running = self.rekordbox_check()
        except Exception:
            running = False
        if running:
            self.log_line(t("win.log.rb_already"))
            return
        self.found_installs = einrichtung.search() if self.installs is None else self.installs
        self.update_selection()
        self.render_choice()
        if self.selection.missing:
            self.log_line(t("win.log.rb_path_invalid"))      # the automatic search takes over
        target = self.selection.target
        if target is None:
            self.log_line(t("win.log.rb_not_found"))
            return
        found = [item.version or "?" for item in self.selection.items if item.present]
        if len(found) > 1 and self.selection.chosen is not target:
            self.log_line(t("win.log.rb_versions", versions=", ".join(found), version=target.version or "?"))
        self.log_line(t("win.log.rb_opening", version=target.version or "?", path=target.path))
        try:
            self.launcher(str(target.path))
        except OSError as error:
            self.log_line(t("win.log.rb_open_failed", error=describe(error)))

    # ---- settings -----------------------------------------------------------------------------
    def load_settings_into_fields(self):
        self.start_profiles()
        self.open_var.set(self.saved.open_rekordbox)
        self.update_selection()
        self.render_choice()
        self.show_values()

    def set_pads(self, slots):
        for box, key in zip(self.slot_boxes, slots):
            box.set(group_text(GROUP_BY_KEY[key]))

    def current_pads(self):
        keys = key_by_text()
        return tuple(keys[box.get()] for box in self.slot_boxes)

    def render_jog(self):
        self.percent_label.configure(text=f"{int(self.percent.get())} %")
        self.bend_label.configure(text=f"{int(self.bend.get())} %")

    # ---- status -------------------------------------------------------------------------------
    @staticmethod
    def read_status():
        return hercules_connected(), rekordbox_state()

    def status_loop(self):
        while not self.stop_status.is_set():
            try:
                self.status_queue.put(self.status_source())
            except Exception as error:                       # a status lookup must never end the thread
                self.status_queue.put(error)
            self.stop_status.wait(STATUS_S)

    def refresh_status(self):
        alive = self.bridge is not None and self.bridge.alive
        connected = self.hercules and not self.hercules_lost
        hercules_text = t("win.hercules.lost" if self.hercules_lost else
                          "win.hercules.ok" if self.hercules else "win.hercules.missing")
        notes, trouble = [], False                # (what is wrong and what helps)
        if self.hercules_lost:
            notes, trouble = [t("win.notice.hercules_lost")], True
        elif not self.hercules and self.hercules_seen is not None:           # (looked for at least once)
            notes, trouble = [t("win.notice.hercules_missing")], True
        bridge_text = t({"stopped": "win.bridge.stopped", "starting": "win.bridge.starting",
                         "running": "win.bridge.running", "ending": "win.bridge.ending"}[self.state])
        bridge_color = {"running": GREEN, "starting": ORANGE, "ending": ORANGE}.get(self.state, GREY)
        rekordbox = self.rekordbox
        if rekordbox is None or not rekordbox.running:
            rekordbox_text, rekordbox_color = t("win.rb.off"), GREY
        else:
            version = f" ({rekordbox.version})" if rekordbox.version else ""
            rekordbox_text = t("win.rb.connected" if self.state == "running" else "win.rb.running_bridge_off", version=version)
            rekordbox_color = GREEN if self.state == "running" else ORANGE
            if self.state == "stopped":
                notes.append(t("win.notice.restart_order"))
            if not rekordbox.supported:                # any version may be used, a few extras are off
                notes.append(t("setup.path.limits"))
        for dot, label, (text, color) in zip(self.dots, self.texts, (
                (hercules_text, GREEN if connected else RED), (bridge_text, bridge_color),
                (rekordbox_text, rekordbox_color))):
            dot.configure(fg=color)
            label.configure(text=text)
        if self.profile_missing and self.state == "running":
            notes.append(t("win.notice.profile_missing"))
        if self.selection.missing:
            notes.append(self.missing_text())
        if self.driver_state is not None:
            notes.append(self.driver_notice())
            trouble = trouble or self.driver_state == "missing"
        if self.driver_state in ("missing", "page", "working"):
            self.driver_button.grid()
            self.driver_button.state(["disabled"] if self.driver_state == "working" else ["!disabled"])
        else:
            self.driver_button.grid_remove()
        self.render_driver_button()
        self.notice.configure(text="\n".join(notes))
        self.banner_dot.configure(fg=RED if trouble else ORANGE)
        if notes:
            self.banner.grid()
        else:
            self.banner.grid_remove()
        self.run_button.configure(text=t("win.stop" if alive else "win.start"), kind="normal" if alive else "accent",
                                  state="disabled" if self.closing or self.state == "ending" else "normal")
        self.render_guide()

    def toggle_run(self):
        """The one button: Start while the bridge is off, Stop while it runs."""
        if self.bridge is not None and self.bridge.alive:
            self.stop()
        else:
            self.start()

    # ---- bridge -------------------------------------------------------------------------------
    def start(self):
        if self.bridge is not None and self.bridge.alive:
            return
        try:
            running = self.rekordbox_check()
        except Exception:
            running = False
        if running:
            self.inform(t("win.dlg.rb_open.title"), t("win.dlg.rb_open.text"))
            self.log_line(t("win.log.start_cancelled"))
            return
        self.save_jog()
        self.user_stop = False
        self.bridge = self.bridge_factory(self.lines.put, self.on_bridge_exit)
        self.state = "starting"
        self.open_pending = self.open_var.get()
        self.log_line(t("win.log.starting"))
        try:
            self.bridge.start()
        except OSError as error:
            self.state = "stopped"
            self.open_pending = False
            self.log_line(t("win.log.start_failed", error=describe(error)))
            self.inform(t("win.dlg.start_failed.title"), t("win.dlg.start_failed.text", error=error))
        self.refresh_status()

    def on_bridge_exit(self, code):
        self.lines.put(("exit", code))

    def stop(self):
        if self.bridge is None or not self.bridge.alive:
            return
        if self.rekordbox is not None and self.rekordbox.running:
            if not self.ask(t("win.dlg.rb_stop.title"), t("win.dlg.rb_stop.text")):
                return
        self.begin_stop()

    def begin_stop(self, then=None):
        self.user_stop = True
        self.state = "ending"
        self.log_line(t("win.log.stopping"))
        self.bridge.request_stop()
        self.refresh_status()
        self.wait_for_exit(self.bridge, 80, then)

    def wait_for_exit(self, bridge, tries, then):
        if not bridge.alive:
            if then:
                then()
            return
        if tries <= 0:
            self.log_line(t("win.log.hard_stop"))
            bridge.stop(timeout=.1)
            if then:
                then()
            return
        self.root.after(100, lambda: self.wait_for_exit(bridge, tries - 1, then))

    def on_close(self):
        dialogs = w.look(self.root).dialogs
        if self.closing:
            return
        if dialogs:                                 # a question is open: that one first
            dialogs[-1].lift()
            return
        self.save_jog()
        if self.tray is not None and not self.quitting:
            self.root.withdraw()                    # the X only makes the window small: it lives on in the icon
            settings = settings_file.load(self.settings_path)[0]
            if not settings.tray_hint_shown:
                self.save_section(tray_hint_shown=True)
                self.inform(t("win.dlg.tray.title"), t("win.dlg.tray.text"))
            return
        alive = self.bridge is not None and self.bridge.alive
        if alive and self.rekordbox is not None and self.rekordbox.running:
            if not self.ask(t("win.dlg.rb_stop.title"), t("win.dlg.rb_close.text")):
                return
        self.closing = True
        self.stop_status.set()
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        if alive:
            self.begin_stop(then=self.root.destroy)
        else:
            self.root.destroy()

    def on_exception(self, exc_type, exc, _traceback):
        self.log_line(t("win.log.window_error", error=f"{exc_type.__name__}: {describe(exc)}"))

    # ---- messages from the bridge ---------------------------------------------------------------
    def poll(self):
        """Look at everything that arrived. One failing step never stops the others or the next round."""
        try:
            for step in (self.poll_bridge, self.poll_probe, self.poll_loopmidi, self.poll_report, self.poll_setup_check,
                         self.setup_refresh_step, self.poll_tray, self.poll_setup, self.poll_status):
                try:
                    step()
                except Exception as error:
                    self.poll_failed(step.__name__, error)
        finally:
            try:
                if not self.closing or self.root.winfo_exists():
                    self.root.after(POLL_MS, self.poll)
            except tk.TclError:
                pass                                         # the window is gone

    def poll_failed(self, step, error):
        """Name an unexpected error in the log, once for each kind (the step runs again a moment later)."""
        text = f"{type(error).__name__}: {describe(error)}"
        if self.closing or (step, text) in self.poll_errors:
            return
        self.poll_errors.add((step, text))
        try:
            self.log_line(t("win.log.window_error", error=text))
        except Exception:
            pass

    @staticmethod
    def drain(waiting, take):
        while True:
            try:
                item = waiting.get_nowait()
            except queue.Empty:
                return
            take(item)

    def poll_bridge(self):
        self.drain(self.lines, lambda item: self.bridge_ended(item[1]) if isinstance(item, tuple) else self.take_line(item))

    def poll_loopmidi(self):
        self.drain(self.loopmidi_queue, self.loopmidi_done)

    def poll_report(self):
        self.drain(self.report_queue, lambda result: self.report_done(*result))

    def poll_setup_check(self):
        if (self.driver_state in ("started", "page") and monotonic() < self.driver_wait_until
                and monotonic() - self.setup_checked_at > DRIVER_RECHECK_S):
            self.run_setup_check(quiet=True)                 # after the installer: look for the driver every few seconds
        if (self.profile_missing
                and monotonic() - self.setup_checked_at > PROFILE_RECHECK_S):
            self.run_setup_check(auto=True)                  # while the note is shown, look again every few seconds

    def poll_tray(self):
        self.drain(self.tray_queue, self.handle_tray)
        if self.show_signal is not None and self.show_signal.rung():
            self.show_window()

    def poll_setup(self):
        self.drain(self.setup_queue, self.setup_done)

    def poll_status(self):
        self.drain(self.status_queue, self.take_status)

    def take_status(self, result):
        if isinstance(result, Exception):
            return
        self.hercules, self.rekordbox = result
        self.note_hercules()
        self.refresh_status()
        self.auto_step()

    def take_line(self, line):
        event = parse_event(line)
        if event is None:
            self.log_line(line)
            if line.strip():
                self.last_text = line.strip()
            return
        name, values = event
        if name == "PROFIL":
            self.profile_missing = True
            self.log_line(t("win.log.profile_missing"))
            self.refresh_status()
        elif name == "BEREIT":
            self.state = "running"
            self.refresh_status()
            self.before_rekordbox()
        elif name in ("GETRENNT", "VERBUNDEN"):
            self.hercules_lost = name == "GETRENNT"
            self.refresh_status()
        elif name == "MODUS" and len(values) == 2 and values[1].isdigit():
            self.highlight(int(values[1]))

    def before_rekordbox(self):
        """The bridge is ready, Rekordbox comes next: first the note about its driver window, unless switched off."""
        if self.hint_open:
            return
        if settings_file.load(self.settings_path)[0].driver_hint_off:
            self.open_if_wanted()
            return
        self.hint_open = True
        self.driver_hint(self.driver_hint_done)

    def driver_hint_done(self, never_again):
        self.hint_open = False
        if never_again:
            self.save_section(driver_hint_off=True)
        if self.state == "running" and not self.closing:          # it may have ended while the note was open
            self.open_if_wanted()

    def open_if_wanted(self):
        if self.open_pending:
            self.open_pending = False
            self.open_rekordbox()

    def bridge_ended(self, code):
        was = self.state
        self.state = "stopped"
        self.open_pending = False             # a bridge that never got ready opens nothing
        self.profile_missing = False
        self.hercules_lost = False
        self.log_line(t("win.log.bridge_ended", code=code))
        self.refresh_status()
        if self.user_stop or self.closing:
            return
        if was == "running":
            self.after_bridge_end(was, True)
            return
        # Never got ready: is it the driver? The test port can take seconds, so the window does not wait for it.
        bridge, self.probing = self.bridge, True
        threading.Thread(target=lambda: self.probe_queue.put((bridge, was, self.probe_driver())),
                         name="driver test", daemon=True).start()

    def probe_driver(self):
        try:
            return self.driver_probe()
        except Exception:
            return True                            # cannot be told: the usual message

    def poll_probe(self):
        self.drain(self.probe_queue, self.probe_done)

    def probe_done(self, result):
        bridge, was, driver = result
        self.probing = False
        if bridge is self.bridge and self.state == "stopped" and not self.user_stop and not self.closing:
            self.after_bridge_end(was, driver)     # otherwise the user has started or closed something meanwhile

    def after_bridge_end(self, was, driver):
        """What the window does about a bridge that ended without being asked."""
        if not driver:
            self.auto_run = False                  # without the driver every further try fails the same way
            self.driver_missing_dialog()
            return
        if self.auto_run:
            self.auto_failures = self.auto_failures + 1 if was != "running" else 0
            if self.auto_failures < 3:
                self.log_line(t("win.log.auto_retry"))
                return
            self.auto_run = False                  # it keeps failing: stop trying, say it once as usual
        detail = t("win.dlg.bridge_ended.last", text=self.last_text) if self.last_text else ""
        self.inform(t("win.dlg.bridge_ended.title"),
                    t("win.dlg.bridge_ended.start" if was != "running" else "win.dlg.bridge_ended.running") + detail)

    def highlight(self, index):
        if not 0 <= index < len(self.slot_boxes):
            return
        self.slot_boxes[index].configure(marked=True)
        job = self.highlight_jobs.pop(index, None)
        if job:
            self.root.after_cancel(job)
        self.highlight_jobs[index] = self.root.after(HIGHLIGHT_MS, lambda: self.unhighlight(index))

    def unhighlight(self, index):
        self.highlight_jobs.pop(index, None)
        self.slot_boxes[index].configure(marked=False)

    def log_line(self, text):
        text = without_user(str(text))            # the log never shows the Windows user name
        self.log.configure(state="normal")
        self.log.insert("end", f"{text}\n")
        extra = int(self.log.index("end-1c").split(".")[0]) - LOG_LINES
        if extra > 0:
            self.log.delete("1.0", f"{extra + 1}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---- files --------------------------------------------------------------------------------
    def open_guide(self):
        guide = ROOT / ("GUIDE.html" if language() == "en" else "ANLEITUNG.html")
        if not guide.is_file():
            self.inform(t("win.dlg.guide.title"), t("win.dlg.guide_missing.text", path=guide))
            return
        self.opener(str(guide))

    def create_report(self):
        """One ZIP on the desktop, shown in its folder. Nothing is sent. Built in a thread: the logs are long."""
        self.report_button.configure(state="disabled")
        self.log_line(t("win.log.report_working"))
        text = self.log.get("1.0", "end-1c")
        threading.Thread(target=self.report_worker, args=(self.report_maker, text, self.settings_path, self.report_queue),
                         name="error report", daemon=True).start()

    @staticmethod
    def report_worker(maker, text, settings_path, results):
        try:
            results.put((maker(VERSION, window_text=text, settings_path=settings_path), None))
        except Exception as error:
            results.put((None, describe(error)))

    def report_done(self, path, problem):
        self.report_button.configure(state="normal")
        if path is None:
            self.log_line(t("win.log.report_failed", error=problem))
            self.inform(t("win.report.button"), t("win.dlg.report_failed.text"))
            return
        self.log_line(t("win.log.report_done", name=path.name))
        self.report_shower(path)

    def open_logs(self):
        folder = LOGS
        if not folder.is_dir():
            self.inform(t("win.dlg.logs.title"), t("win.dlg.logs.text"))
            return
        self.opener(str(folder))


def bring_to_front(root):
    """The window comes up in front, not minimized and not behind other windows (also after a hidden start)."""
    try:
        root.deiconify()
        root.state("normal")
        root.lift()
        root.attributes("-topmost", True)
        root.after(2500, lambda: root.attributes("-topmost", False))
        root.focus_force()
    except tk.TclError:
        return
    try:
        user32 = ctypes.windll.user32
        handle = user32.GetParent(root.winfo_id()) or root.winfo_id()
        user32.ShowWindow(handle, 9)             # SW_RESTORE
        # Windows lets a program come to the front when it made the last input: an empty mouse event (nothing moves, no
        # button). Never a key: a tapped ALT that arrives here opens the menu mode of the window, and a window not yet
        # drawn then stays blank and does nothing (seen on 24.12.2026, 07:41).
        user32.mouse_event(0, 0, 0, 0, 0)
        user32.SetForegroundWindow(handle)
    except (AttributeError, OSError):
        pass


def place_window(root):
    """The size of the design, smaller on a small screen (then the pages scroll), in the middle of the screen."""
    px = w.look(root).px
    left, top, room_x, room_y = w.work_area(root)
    room_x, room_y = room_x - px(8), room_y - px(40)                # the frame and the title bar of Windows
    wide, high = min(px(SIZE[0]), room_x), min(px(SIZE[1]), room_y)
    root.minsize(min(px(SMALLEST[0]), room_x), min(px(SMALLEST[1]), room_y))
    root.geometry(f"{wide}x{high}+{left + (room_x - wide) // 2}+{top + (room_y - high) // 2}")


def set_icon(root, path=WINDOW_ICON):
    """The icon of all windows. From a file of its own: asking Windows for the icon inside the .exe fails in some folders
    (on the desktop, for example). Without an icon the program still starts."""
    try:
        root.iconbitmap(default=str(path))
    except tk.TclError:
        pass


def main(argv=None):
    from . import startfehler

    from_windows = "--autostart" in (sys.argv[1:] if argv is None else argv)

    startfehler.note_start()
    enable_dpi_awareness()
    try:
        root = tk.Tk()
    except Exception as error:
        startfehler.report(error)
        return 1
    try:
        with single_instance(WINDOW_MUTEX) as first, single_instance(EDITION_MUTEX.format(edition=EDITION)) as only_one:
            if not first and only_one:                # the open window belongs to the other edition, or to an older version
                root.withdraw()
                if not from_windows:
                    set_language(choose(settings_file.load()[0].language))
                    startfehler.message_box(t("start.other_edition"))
                return 0
            signal = ShowSignal()
            if not first:
                ctypes.windll.user32.AllowSetForegroundWindow(-1)      # this start was the click: pass its right on
                signal.ring()                         # the window that exists comes to the front
                root.withdraw()
                return 0
            root.withdraw()                           # shown when it is complete, never half drawn
            if FROZEN:
                set_icon(root)
            try:
                autostart_module.replace_old()
            except OSError:
                pass                                  # the switch in the tab "Setup" can still do it
            app = App(root, show_signal=signal, from_windows=from_windows)
            place_window(root)
            w.dark_title(root)
            if not (from_windows and app.tray is not None):       # started by Windows: only the icon next to the clock
                bring_to_front(root)
                root.after(300, lambda: bring_to_front(root))
            try:
                root.mainloop()
            finally:
                app.stop_status.set()
                if app.tray is not None:
                    app.tray.stop()
                if app.bridge is not None and app.bridge.alive:
                    app.bridge.stop()        # no bridge may keep running unnoticed
    except Exception as error:                     # a start problem must be visible, not silent under pythonw
        startfehler.report(error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
