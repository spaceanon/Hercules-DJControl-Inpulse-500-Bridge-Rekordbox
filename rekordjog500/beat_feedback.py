"""Beat-driven Hercules lamps: browser ring pulses and the Beatmatch Guide.

Both read the shared ``BeatSource`` and run in one small thread that only
queues LED packets; jog and MIDI translation never wait for it.
"""

from collections import deque
from queue import Full
from time import perf_counter

from .effects_mapping import BROWSER_LEDS, BROWSER_RED

TICK_S = .005

# Ring: one short pulse per beat, red on beat 1 of the bar, blue on 2-4.
BEAT_PULSE_S = .08
BEAT_PULSE_MAX_FRACTION = .5   # a pulse never fills more than this part of a beat

# Guide lamps on Hercules channel 91 (deck 1) / 92 (deck 2), page-01/02 "Guide On".
GUIDE_FWD, GUIDE_REV, GUIDE_BEAT_OK = 0x1C, 0x1D, 0x2D
GUIDE_TEMPO_UP, GUIDE_TEMPO_DOWN, GUIDE_TEMPO_OK = 0x1E, 0x1F, 0x2C
GUIDE_NOTES = (GUIDE_FWD, GUIDE_REV, GUIDE_BEAT_OK, GUIDE_TEMPO_UP, GUIDE_TEMPO_DOWN, GUIDE_TEMPO_OK)

# Tempo: BPM difference of the non-master deck to the master. "Match" is entered
# below ENTER and only left above EXIT; a new state must hold for HOLD_S.
# Tight values on purpose (20.12.2026: the beats were audibly off although Beat Align was green).
TEMPO_MATCH_ENTER_BPM = .10
TEMPO_MATCH_EXIT_BPM = .15
# Beat position: offset of the non-master beat to the master beat in ms.
# The position fit (0.4 s window, 10 ms polls) scatters by about 1-2 ms (sd) between two decks,
# at most +-5 ms peak to peak with coarse position steps (simulation), so 8/15 ms stays stable.
BEAT_MATCH_ENTER_MS = 8.
BEAT_MATCH_EXIT_MS = 15.
GUIDE_HOLD_S = .25
# A deck that stopped moving for less than this keeps its place in the start order.
GUIDE_RUN_HOLD_S = 1.
# After a press or release of the Guide button the device may switch lamps off by itself:
# send everything again at once and after the release once more, then refresh regularly.
GUIDE_RESEND_DELAY_S = .15
GUIDE_REFRESH_S = 1.

# Deck numbers (91 30 / 92 30): lit while the deck is On Air AND a track is loaded AND it
# plays. The number stays lit this long after the last movement or jog touch (cue jumps,
# loops and the end of a scratch do not flicker); a pause (PLAY LED off) ends it at once.
NUMBER_RUN_HOLD_S = 1.
# Track end: the last 30 s the number blinks slowly (1 Hz), the last 10 s fast (4 Hz).
TRACK_END_SLOW_S, TRACK_END_FAST_S = 30., 10.
BLINK_SLOW_PERIOD_S, BLINK_FAST_PERIOD_S = 1., .25
MIN_PLAY_RATE = .05
# Without memory reading (unknown Rekordbox version) the PLAY lamp alone tells whether a deck plays: steady = playing,
# blinking = pause. Its longest on-phase in pause was 0.76 s, usually 0.52 s (1243 phases, log of 24.12.2026).
PLAY_STEADY_S = .9


class Hysteresis:
    """Three-way state with a dead band and a hold time against flicker.

    ``value`` is signed (non-master minus master); positive maps to
    ``positive``, negative to ``negative``, small to "match".
    """

    MATCH = "match"

    def __init__(self, enter, exit_, positive, negative, hold=GUIDE_HOLD_S):
        self.enter, self.exit, self.positive, self.negative, self.hold = enter, exit_, positive, negative, hold
        self.reset()

    def reset(self):
        self.state = None
        self.candidate = None
        self.since = None

    def _wanted(self, value):
        size = abs(value)
        if self.state is None:
            if size <= self.enter:
                return self.MATCH
            return self.positive if value > 0 else self.negative
        if self.state == self.MATCH:
            if size <= self.exit:
                return self.MATCH
            return self.positive if value > 0 else self.negative
        if size < self.enter:
            return self.MATCH
        if size > self.exit:
            return self.positive if value > 0 else self.negative
        return self.state

    def update(self, value, now):
        wanted = self._wanted(value)
        if self.state is None:
            self.state = wanted
            self.candidate = None
        elif wanted == self.state:
            self.candidate = None
        elif wanted != self.candidate:
            self.candidate, self.since = wanted, now
        elif now - self.since >= self.hold:
            self.state, self.candidate = wanted, None
        return self.state


def wrap_beats(value):
    return (value + .5) % 1 - .5


class MasterFollower:
    """Which deck drives the ring: the running master, else the only running deck."""

    @staticmethod
    def pick(states, master):
        if master is not None:
            state = states[master]
            return master if state is not None and state.running else None
        running = [deck for deck in (0, 1) if states[deck] is not None and states[deck].running]
        return running[0] if len(running) == 1 else None


class BeatRing:
    def __init__(self, protocol="hercules"):
        self.blue, _, self.off = BROWSER_LEDS[protocol]
        self.red = BROWSER_RED[protocol]

    def packet(self, states, master):
        deck = MasterFollower.pick(states, master)
        if deck is None or states[deck].beat_s is None:
            return self.blue
        state = states[deck]
        pulse = min(BEAT_PULSE_S, state.beat_s * BEAT_PULSE_MAX_FRACTION)
        if state.phase * state.beat_s >= pulse:
            return self.off
        return self.red if state.number == 1 else self.blue


class BeatGuide:
    """Guide lamps on the deck that has to be corrected (the follower).

    Reference deck: the MASTER deck; without a master and with both decks running
    the deck that was started first. The follower is the other one and shows
    - the tempo: arrows to move its tempo fader, green when it matches (needs both
      tempi and at least one running deck),
    - the beat: FWD (it lags behind, turn the jog forward) or REV (it is ahead, turn back),
      green when the beats lie on top of each other. Only with both decks running,
      both beat grids known and a matching tempo, never while the tempo is far off.
    """

    def __init__(self):
        self.tempo = Hysteresis(TEMPO_MATCH_ENTER_BPM, TEMPO_MATCH_EXIT_BPM, "up", "down")
        self.beat = Hysteresis(BEAT_MATCH_ENTER_MS, BEAT_MATCH_EXIT_MS, "rev", "fwd")
        self.pair = None
        self.started = [None, None]
        self.last_run = [None, None]

    def reset(self):
        self.tempo.reset()
        self.beat.reset()
        self.pair = None

    info = ("off", None, None, None, None)

    def _why(self, reason, reference=None, follower=None, tempo=None, beat_ms=None):
        """Remember why the lamps look as they do: (reason, reference deck, follower deck, BPM, ms)."""
        self.info = (reason, reference, follower, tempo, beat_ms)

    def _track_runs(self, states, now):
        for deck, state in enumerate(states):
            if state is not None and state.running:
                if self.started[deck] is None:
                    self.started[deck] = now
                self.last_run[deck] = now
            elif self.started[deck] is not None and now - self.last_run[deck] > GUIDE_RUN_HOLD_S:
                self.started[deck] = None   # a brief stop (scratch, hold) keeps the start order

    def _roles(self, states, master):
        """(reference deck, follower deck) or None."""
        if master is not None:
            return master, 1 - master
        if all(state is not None and state.running for state in states) and None not in self.started:
            follower = 1 if self.started[1] >= self.started[0] else 0
            return 1 - follower, follower
        return None

    def leds(self, states, master, now):
        """Return {(status, note): 127} for the lamps that should be lit."""
        self._track_runs(states, now)
        roles = self._roles(states, master)
        if roles is None:
            self.reset()
            self._why("no master and not both decks running" if master is None
                      else "master unknown")
            return {}
        if any(state is None for state in states):
            self.reset()
            missing = [str(deck + 1) for deck, state in enumerate(states) if state is None]
            self._why("no beat source data for deck " + "+".join(missing), *roles)
            return {}
        reference, follower = (states[deck] for deck in roles)
        if reference.bpm is None or follower.bpm is None:
            self.reset()
            self._why("tempo unknown", *roles)
            return {}
        if not (reference.running or follower.running):
            self.reset()
            self._why("no deck running", *roles)
            return {}
        if self.pair != roles:
            self.reset()
            self.pair = roles
        lit = set()
        # The follower must speed up when it is slower than the master. Hardware test 19.12.:
        # the arrow shows the fader direction, Down = faster, Up = slower.
        difference = reference.bpm - follower.bpm
        tempo = self.tempo.update(difference, now)
        lit.add({"match": GUIDE_TEMPO_OK, "up": GUIDE_TEMPO_DOWN, "down": GUIDE_TEMPO_UP}[tempo])
        have_beats = (reference.running and follower.running
                      and reference.beat_s is not None and follower.beat_s is not None
                      and reference.phase is not None and follower.phase is not None)
        offset_ms = (wrap_beats(follower.phase - reference.phase) * reference.beat_s * 1000
                     if have_beats else None)
        aligned = tempo == Hysteresis.MATCH and have_beats
        if tempo != Hysteresis.MATCH:
            self._why("tempo differs", *roles, difference, offset_ms)
        elif not have_beats:
            self._why("tempo only: deck stopped or beat grid missing", *roles, difference, offset_ms)
        else:
            self._why("ok", *roles, difference, offset_ms)
        if aligned:
            # Phase difference in beats, -0.5..0.5. Positive: the follower is further into
            # the beat, i.e. ahead of the master, and must go back (REV); negative: it lags
            # behind and must go forward (FWD). Wrapping keeps this right around the beat change.
            beat = self.beat.update(offset_ms, now)
            lit.add({"match": GUIDE_BEAT_OK, "rev": GUIDE_REV, "fwd": GUIDE_FWD}[beat])
        else:
            self.beat.reset()
        return {(0x91 + roles[1], note): 127 for note in lit}


class DeckNumbers:
    """Deck number lamps: On Air (BB 04/05) and playing, blinking before the track ends.

    Without a beat-source state of a deck the lamp follows On Air alone, as before.
    """

    def __init__(self, touched=lambda deck: False):
        self.on_air = [None, None]
        self.loaded = [None, None]       # from 9B 0x: 7F loaded, 00 empty; None = not reported yet
        self.play_led = [None, None]
        self.steady_since = [None, None]
        self.paused = [False, False]
        self.last_run = [None, None]
        self.touched = touched

    def set_on_air(self, deck, value):
        self.on_air[deck] = value > 0     # Rekordbox 7.2.14 reports 04, not 7F

    def set_loaded(self, deck, loaded):
        self.loaded[deck] = loaded
        if not loaded:
            self.paused[deck] = False
            self.last_run[deck] = None

    def set_play_led(self, deck, lit):
        """PLAY lamp as Rekordbox reports it: steady while playing, blinking in pause."""
        self.play_led[deck] = lit
        if not lit:
            self.paused[deck] = True      # off phase = pause: the number goes out at once
            self.steady_since[deck] = None

    @staticmethod
    def remaining_s(state):
        """Real seconds to the end at the current speed; None when length or direction are not reliable."""
        if state.length_s is None or not state.running or state.rate < MIN_PLAY_RATE:
            return None
        remaining = (state.length_s - state.position_s) / state.rate
        return remaining if remaining >= 0 else None

    def plays_by_lamp(self, deck, now):
        """Playing as far as MIDI alone tells it; a PLAY lamp never reported counts as playing."""
        if self.play_led[deck] is None:
            return True
        if not self.play_led[deck]:
            return False
        if self.steady_since[deck] is None:
            self.steady_since[deck] = now
        return now - self.steady_since[deck] >= PLAY_STEADY_S

    def wanted(self, states, now, memory=True):
        """Per deck: True/False, or None while On Air is not known yet. memory=False: nothing is read from Rekordbox."""
        result = []
        for deck in (0, 1):
            if not memory:
                plays = self.plays_by_lamp(deck, now)
                result.append(None if self.on_air[deck] is None
                              else bool(self.on_air[deck] and self.loaded[deck] and plays))
                continue
            air, state = self.on_air[deck], states[deck]
            if air is None:
                result.append(None)
                continue
            loaded = self.loaded[deck]
            if loaded is None:
                loaded = state is not None      # nothing reported: the beat source saw a track
            if not air or not loaded:
                result.append(False)
                continue
            if state is not None and state.running and self.play_led[deck]:
                self.paused[deck] = False       # playing again: steady lamp and a moving track
            if self.paused[deck]:
                result.append(False)
                continue
            if state is None:
                result.append(True)             # position unknown: On Air and loaded, nothing else known
                continue
            if state.running or self.touched(deck):
                self.last_run[deck] = now       # a held platter keeps the number on
            if self.last_run[deck] is None or now - self.last_run[deck] > NUMBER_RUN_HOLD_S:
                result.append(False)
                continue
            remaining = self.remaining_s(state)
            if remaining is not None and remaining <= TRACK_END_SLOW_S:
                period = BLINK_FAST_PERIOD_S if remaining <= TRACK_END_FAST_S else BLINK_SLOW_PERIOD_S
                result.append(now % period < period / 2)
            else:
                result.append(True)
        return result


class BeatFeedback:
    def __init__(self, source, master, send, *, ring=None, guide=None,
                 offset_s=0., suppressed=lambda: False, clock=perf_counter, numbers=None, report=None, problem=None):
        self.source, self.master, self.send = source, master, send
        self.numbers, self.number_sent = numbers, [None, None]
        self.report, self.diag_key = report, None
        self.ring, self.guide = ring, guide
        self.offset_s, self.suppressed, self.clock = offset_s, suppressed, clock
        self.problem = problem or (lambda text: None)
        self.ring_sent = None
        self.guide_sent = {}
        self.refresh_at = deque()
        self.last_refresh = None
        self.was_suppressed = False

    def guide_button(self, now=None):
        """The Guide button was pressed or released: all lamps are sent in full, now and shortly after."""
        now = self.clock() if now is None else now
        self.refresh_at.append(now)
        self.refresh_at.append(now + GUIDE_RESEND_DELAY_S)

    def _send(self, packet):
        try:
            self.send(packet)
        except Full:
            return False   # one dropped lamp update is better than a stalled bridge
        return True

    def tick(self, now=None):
        now = self.clock() if now is None else now
        master = self.master.deck()
        if self.ring is not None:
            if self.suppressed():
                self.was_suppressed = True
            else:
                if self.was_suppressed:
                    self.ring_sent = None   # the load pulse ended: restore the ring
                    self.was_suppressed = False
                at = now - self.offset_s
                packet = self.ring.packet([self.source.state(0, at), self.source.state(1, at)], master)
                if packet != self.ring_sent and self._send(packet):
                    self.ring_sent = packet
        if self.numbers is not None:
            wanted = self.numbers.wanted([self.source.state(0, now), self.source.state(1, now)], now,
                                         getattr(self.source, "connected", True))
            for deck, value in enumerate(wanted):
                if value is not None and value != self.number_sent[deck]:
                    if self._send((0x91 + deck, 0x30, 127 if value else 0)):
                        self.number_sent[deck] = value
        if self.guide is not None:
            # No guide state of our own: the device decides whether the lamps are visible.
            full = self.last_refresh is None or now - self.last_refresh >= GUIDE_REFRESH_S
            for due in list(self.refresh_at):
                if due <= now:
                    self.refresh_at.remove(due)
                    full = True
            if full:
                self.last_refresh = now
            wanted = self.guide.leds([self.source.state(0, now), self.source.state(1, now)], master, now)
            if not wanted:
                self.guide.reset()
            self._diagnose(master, wanted)
            for deck_status in (0x91, 0x92):
                for note in GUIDE_NOTES:
                    address = (deck_status, note)
                    value = wanted.get(address, 0)
                    if (full or self.guide_sent.get(address, 0) != value) and self._send((*address, value)):
                        self.guide_sent[address] = value

    def _diagnose(self, master, wanted):
        """One log line when the lamps shown, the reference deck or the reason change (not on every drift)."""
        if self.report is None:
            return
        reason, reference, follower, tempo, beat_ms = self.guide.info
        shown = tuple(sorted(note for (_, note), value in wanted.items() if value))
        key = (reason, reference, shown)
        if key == self.diag_key:
            return
        self.diag_key = key
        name = {GUIDE_FWD: "FWD", GUIDE_REV: "REV", GUIDE_BEAT_OK: "Beat-Align", GUIDE_TEMPO_UP: "Tempo-up",
                GUIDE_TEMPO_DOWN: "Tempo-down", GUIDE_TEMPO_OK: "Tempo-OK"}
        text = [f"Master {'-' if master is None else master + 1}",
                f"reference {'-' if reference is None else reference + 1}",
                f"shows {'-' if follower is None else follower + 1}",
                "Tempo " + ("-" if tempo is None else f"{tempo:+.2f} BPM"),
                "Beat " + ("-" if beat_ms is None else f"{beat_ms:+.0f} ms"),
                "LEDs " + (",".join(name[note] for note in shown) or "none"), reason]
        try:
            self.report("Guide | " + " | ".join(text))
        except Exception:
            self.report = None   # diagnostics must never disturb the lamps

    def clear(self):
        """Packets that switch off every guide lamp still lit."""
        packets = [(*address, 0) for address, value in self.guide_sent.items() if value]
        self.guide_sent.clear()
        return packets

    def run(self, stop):
        failed = None
        while not stop.wait(TICK_S):
            try:
                self.tick()
            except Exception as error:              # the lamps go on with the next round; each kind is said once
                text = f"{type(error).__name__}: {error}"
                if text != failed:
                    failed = text
                    self.problem(text)
