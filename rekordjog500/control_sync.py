"""Take over the real knob and fader positions once per Rekordbox start.

Rekordbox shows every controller at its default until it hears a value. The Inpulse 500 sends all
current knob and fader values when it receives ``B0 7F 7F`` (the Mixxx mapping does the same on
start: "Ask the controller to send all current knob/slider values over MIDI").

Sequence per Rekordbox start: the first message from Rekordbox arms a timer; after ``SETTLE_S``
the positions the bridge already knows are sent again, then the query goes out. For ``WINDOW_S``
only the knobs and faders in ``is_control`` may pass; everything else (buttons, pads, jog wheels,
encoders, master) is dropped. After the window nothing is ever sent again until Rekordbox restarts.

After the controller was plugged in again it needs about 3.6 s until its values come (log of 24.12.2026): `LateAnswer`.
"""

from threading import Lock

from .mixer_mapping import CROSSFADER

QUERY = (0xB0, 0x7F, 0x7F)
SETTLE_S = 1.
WINDOW_S = .6
RECONNECT_WAIT_S = 6.       # after plugging in again: so long the answer may take ...
ASK_AGAIN_S = 4.            # ... and after this time without one the query goes out once more
RUN_S = .02                 # the answer is 48 messages within about 5 ms ...
RUN_CONTROLS = 5            # ... from this many different controls on it is one: no hand moves five at once
ANSWER_SIGN = {(0xB0, 3), (0xB0, 4)}               # master and headphone mix together: the second and third control of it ...
ANSWER_START = ANSWER_SIGN | {(0xB0, 0)}           # ... after the crossfader
ANSWER_S = .05              # so long after it was recognized the rest of the answer may come
DECK_COARSE = frozenset((0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x08))  # fader, filter, EQ x3, gain, tempo


def coarse_of(code):
    return code - 0x20 if code >= 0x20 else code


def control_key(message, software_master=False):
    """(status, coarse code) for a knob or fader the bridge passes on, else None."""
    if len(message) != 3:
        return None
    status, code, _ = message
    if status == 0xB0:
        coarse = coarse_of(code)
        return (status, coarse) if coarse == 0 or (coarse == 3 and software_master) else None
    if status in (0xB1, 0xB2) and code < 0x60 and coarse_of(code) in DECK_COARSE:
        return status, coarse_of(code)
    return None


class LateAnswer:
    """The time after plugging in again: finds the answer among what the user does; a control the user moved wins.

    Nothing is held back and no button, pad or wheel is dropped. The answer starts with the crossfader, then come the
    master and the headphone mix (all logs): what passed before it was recognized is put right again (`again`).
    """

    def __init__(self, now, software_master):
        self.software_master = software_master
        self.query_at, self.ask_at, self.until = now + SETTLE_S, now + ASK_AGAIN_S, now + RECONNECT_WAIT_S
        self.report_at = None
        self.reported = False
        self.resent = 0
        self.moved = {}                # control -> {code: last message of the user}
        self.run = []                  # (time, control, message) of the last RUN_S
        self.answer_at = None
        self.seen = set()              # (status, code) of the answer so far
        self.answered, self.kept = set(), set()
        self.again = []

    def wake(self):
        return 0. if self.again else min(at for at in (self.query_at, self.ask_at, self.report_at, self.until) if at is not None)

    def remember(self, key, message):
        if key is not None:
            self.moved.setdefault(key, {})[message[1]] = message

    def stale(self, message, now):
        """True for the part of the answer about a control the user has moved meanwhile."""
        status, code = message[:2]
        key = control_key(message, self.software_master)
        if key is None and status != 0xB0:
            return False                                   # wheels, pads, buttons
        if self.answer_at is not None and now - self.answer_at < ANSWER_S:
            if (status, code) in self.seen:
                self.remember(key, message)                # each control answers once: this is a movement
                return False
            self.seen.add((status, code))
            if key is not None:
                self.answered.add(key)
                if key in self.moved:
                    self.kept.add(key)
                    return True
            return False
        while self.run and now - self.run[0][0] >= RUN_S:
            _at, old_key, old = self.run.pop(0)
            self.remember(old_key, old)
        self.run.append((now, key, message))
        places = {(old[0], coarse_of(old[1])) for _at, _key, old in self.run}
        if len(places) >= RUN_CONTROLS or ANSWER_SIGN <= places:
            self.recognized(now)
        return False

    def recognized(self, now):
        """Split the last messages: the start of the answer, and what the user did right before it."""
        places = {(old[0], coarse_of(old[1])) for _at, _key, old in self.run}
        start = ANSWER_START if ANSWER_SIGN <= places else places
        last = {message[:2]: index for index, (_at, _key, message) in enumerate(self.run)}
        self.seen, answered = set(), set()
        for index, (_at, key, message) in enumerate(self.run):
            if (message[0], coarse_of(message[1])) in start and last[message[:2]] == index:
                self.seen.add(message[:2])
                if key is not None:
                    answered.add(key)
            else:
                self.remember(key, message)
        self.answered |= answered
        for key in answered & set(self.moved):
            self.kept.add(key)
            self.again.extend(self.moved[key][code] for code in sorted(self.moved[key]))
        self.run, self.answer_at, self.ask_at = [], now, None
        if not self.reported:
            self.report_at = now + ANSWER_S

    def poll(self, now, resend, query, report, replay):
        """What is due now; returns False when the time is over."""
        again, self.again = self.again, []
        for message in again:
            replay(message)
        if self.query_at is not None and now >= self.query_at:
            self.query_at = None
            self.resent = resend()
            if self.answer_at is None:
                query(QUERY)
        if self.ask_at is not None and now >= self.ask_at:
            self.ask_at = None
            query(QUERY)
        over = now >= self.until
        if not self.reported and (over or self.report_at is not None and now >= self.report_at and self.query_at is None):
            self.reported = True
            report(len(self.answered), self.resent, len(self.kept))
        if self.reported or self.report_at is not None and now >= self.report_at:
            self.report_at = None if self.reported else self.query_at
        return not over


class ControlSync:
    def __init__(self, *, software_master=False):
        self.software_master = software_master
        self.lock = Lock()
        self.armed = True
        self.due = None
        self.window_until = None
        self.answered = set()
        self.resent = 0
        self.late = None               # LateAnswer after plugging in again; `window_until` is its next time then

    def arm(self):
        """Rekordbox restarted: the next start of Rekordbox gets its own transfer."""
        with self.lock:
            self.armed = True
            self.due = None

    def rekordbox_ready(self, now):
        with self.lock:
            if self.armed:
                self.armed = False
                self.due = now + SETTLE_S
                self.late = self.window_until = None

    def reconnected(self, now):
        """The controller is back: once more, if Rekordbox has been heard already (else the normal start does it)."""
        with self.lock:
            if not self.armed:
                self.due = None
                self.late = LateAnswer(now, self.software_master)
                self.window_until = self.late.wake()

    def lost(self):
        """The controller is gone: nothing to ask and nothing to wait for."""
        with self.lock:
            self.due = self.window_until = self.late = None

    def deadline(self):
        with self.lock:
            return self.due if self.due is not None else self.window_until

    def poll(self, now, resend, query, report, replay=None):
        """Run from the control loop. `resend()` returns how many known values it sent, `replay(message)` passes a
        message of the controller on as if it came just now."""
        with self.lock:
            start = self.due is not None and now >= self.due
            if start:
                self.due = None
            finish = not start and self.window_until is not None and now >= self.window_until
            late = self.late if finish else None
            if finish and late is None:
                self.window_until = None
                answered, resent = len(self.answered), self.resent
        if start:
            resent = resend()
            with self.lock:
                self.answered = set()
                self.resent = resent
                self.window_until = now + WINDOW_S
            query(QUERY)
        elif late is not None:
            open_still = late.poll(now, resend, query, report, replay)
            with self.lock:
                if self.late is late:
                    self.late = late if open_still else None
                    self.window_until = late.wake() if open_still else None
        elif finish:
            report(answered, resent)

    def swallow(self, message, now):
        """True for a message that must trigger nothing while the answers arrive."""
        with self.lock:
            if self.window_until is None:
                return False
            if self.late is not None:
                stale = self.late.stale(message, now)
                self.window_until = self.late.wake()
                return stale
            if now >= self.window_until:
                return False
            key = control_key(message, self.software_master)
            if key is None:
                return True
            self.answered.add(key)
            return False


def resend_known(mixer, translator, send, crossfader_default=None):
    """Send the positions the bridge already knows once more; returns the number of values.

    With `crossfader_default` (True = crossfader on) the crossfader assignment goes out first, once.
    """
    count = 0
    if crossfader_default is not None:
        for packet in mixer.initialize_crossfader(crossfader_default):
            send(packet, native=True)
            count += packet[0] == 0xB6 and packet[1] < 0x20
    for target, position in mixer.positions.items():
        if crossfader_default is not None and target == CROSSFADER:
            continue                        # already sent with the assignment, or blocked by it
        position.last_sent = None
        for packet in mixer.emit(target, position):
            send(packet, native=True)
            count += packet[1] < 0x20
    for channel, deck in enumerate(translator.decks):
        deck.tempo.last_sent = None
        for packet in deck.tempo.flush(channel, translator.invert_tempo):
            send(packet)
            count += packet[1] < 0x20
    return count
