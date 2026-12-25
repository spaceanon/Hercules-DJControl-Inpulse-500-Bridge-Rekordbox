"""Settings changes while the bridge runs.

A watcher thread (never the jog loop) notices a changed settings file, reads it and keeps the
result as `pending`. The main loop calls `poll()` a few times per second; the new pad assignment
is taken over only while no pad or mode key is held and the jog wheels have been quiet for
`QUIET_S`. Until then the old assignment stays in use.
"""

from dataclasses import replace
from threading import Event, Lock, Thread
from time import perf_counter

from . import settings as settings_file
from .pad_direct import DIRECT_BY_KEY
from .pad_mapping import PAD_FX_FUNCTIONS
from .pad_groups import GROUP_BY_KEY, SLOT_LABELS, assignment_for
from .settings import DEFAULT_SETTINGS
from .texte import LANGUAGES, set_language, t

WATCH_S = .5
QUIET_S = .4


def relight_leds(old, new, lit):
    """LED packets after a change of the assignment: [(packet, in_device_order)].

    `lit` are the lit (status, note, color) of the function order. What moved away from an
    address goes dark first (device order), then the state is shown at the new places.
    """
    keep = {device for status, note, _ in lit for device in new.device_addresses(status, note)}
    packets = [((*device, 0), True) for status, note, _ in lit
               for device in old.device_addresses(status, note) if device not in keep]
    packets.extend((led, False) for led in lit)
    return packets


def scroll_switches(settings):
    return {function: settings.scroll_display
            for function in (DIRECT_BY_KEY["beat_loop"].function, 0, *PAD_FX_FUNCTIONS)}


def describe(slots) -> str:
    return "; ".join(f"{label}: {GROUP_BY_KEY[key].label}" for label, key in zip(SLOT_LABELS, slots))


class LiveSettings:
    def __init__(self, path, pads, layout, relight, jog_active_at=lambda: None, report=print,
                 clock=perf_counter, set_search=None, set_bend=None):
        self.path = path
        self.pads = pads
        self.layout = layout
        self.relight = relight          # relight(old_assignment) after the assignment changed
        self.set_bend = set_bend        # set_bend(percent): pushing on the rim (pitch bend)
        self.set_search = set_search    # set_search(percent): winding speed (SHIFT, platter top)
        self.jog_active_at = jog_active_at
        self.report = report
        self.clock = clock
        self.current = settings_file.DEFAULT_SETTINGS
        self.pending = None
        self.lock = Lock()
        self.signature = None
        self.reported = set()
        self.stop = Event()
        self.thread = None

    def notice(self, text):
        if text and text not in self.reported:
            self.reported.add(text)
            self.report(text)

    def start(self, announce=True):
        """Read the file once (the start values) and begin watching it."""
        settings, text = settings_file.load(self.path)
        self.signature = self.stat()
        self.notice(text)
        self.current = settings
        if settings.language in LANGUAGES:
            set_language(settings.language)
        if self.set_search is not None:
            self.set_search(settings.search_percent)
            if settings.search_percent != DEFAULT_SETTINGS.search_percent:
                self.report(t("br.settings.search_start", percent=settings.search_percent))
        if self.set_bend is not None:
            self.set_bend(settings.bend_percent)
            if settings.bend_percent != DEFAULT_SETTINGS.bend_percent:
                self.report(t("br.settings.bend_start", percent=settings.bend_percent))
        if self.pads is not None:
            self.pads.cycle = settings.page_cycle
            self.pads.scroll = scroll_switches(settings)
            assignment = assignment_for(settings.pad_slots)
            self.pads.assignment = assignment
            self.layout.assignment = assignment
            if announce and settings.changed_slots():
                self.report(t("br.settings.pads_start", text=describe(settings.pad_slots)))
        self.thread = Thread(target=self.watch, name="settings-watch", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=2)

    def stat(self):
        try:
            info = self.path.stat()
        except OSError:
            return None
        return info.st_mtime_ns, info.st_size

    def watch(self):
        while not self.stop.wait(WATCH_S):
            self.check()

    def check(self):
        signature = self.stat()
        if signature == self.signature:
            return
        self.signature = signature
        settings, text, usable = settings_file.load_checked(self.path)
        self.notice(text)
        if not usable:
            return                    # a damaged file in operation: the settings in use stay
        if settings.language in LANGUAGES:
            set_language(settings.language)          # the language of the messages follows the window at once
        with self.lock:
            self.pending = settings if settings != self.current else None

    def poll(self):
        """Called by the main loop; True when something was taken over."""
        if self.pending is None:
            return False
        with self.lock:
            settings = self.pending
        if settings is None:
            return False
        active_at = self.jog_active_at()
        if active_at is not None and self.clock() - active_at < QUIET_S:
            return False
        done = True
        if self.set_search is not None and settings.search_percent != self.current.search_percent:
            self.set_search(settings.search_percent)
            self.current = replace(self.current, search_percent=settings.search_percent)
            self.report(t("br.settings.search_now", percent=settings.search_percent))
        if self.set_bend is not None and settings.bend_percent != self.current.bend_percent:
            self.set_bend(settings.bend_percent)
            self.current = replace(self.current, bend_percent=settings.bend_percent)
            self.report(t("br.settings.bend_now", percent=settings.bend_percent))
        if self.pads is not None and settings.page_cycle != self.current.page_cycle:
            with self.pads.lock:        # nothing is held then, or only a page press: the next press counts the new way
                self.pads.cycle = settings.page_cycle
            self.current = replace(self.current, page_cycle=settings.page_cycle)
            self.report(t("br.settings.pages_now", cycle="on" if settings.page_cycle else "off"))
        if self.pads is not None and scroll_switches(settings) != self.pads.scroll:
            with self.pads.lock:
                self.pads.scroll = scroll_switches(settings)
            self.current = replace(self.current, scroll_display=settings.scroll_display)
            self.report(t("br.settings.scroll_now", state="on" if settings.scroll_display else "off"))
        if self.pads is not None and settings.pad_slots != self.current.pad_slots:
            assignment = assignment_for(settings.pad_slots)
            old = self.pads.assignment
            if assignment == old or self.pads.replace_assignment(assignment):
                self.current = replace(self.current, pad_slots=settings.pad_slots)
                if assignment != old:
                    self.layout.set_assignment(assignment)
                    self.relight(old)
                    self.report(t("br.settings.pads_now", text=describe(settings.pad_slots)))
            else:
                done = False
        if done:
            with self.lock:
                if self.pending is settings:
                    self.pending = None
            self.current = settings
        return done
