"""Play a timed A/B sequence into the already connected Rekordbox DDJ-SX port."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from threading import Event, Thread
from time import perf_counter

from .input_events import InputEvent
from .definitions import MidiMessage, TargetCC, TargetNote
from .jog_benchmark import Profile
from .jog_sampling_benchmark import STANDARD
from .windows_timing import WindowsTimer

BASE = replace(STANDARD, sampling="aggregate", every=2, sampling_modes=("bend",))
SEARCH_PROFILES = (
    ("reference", BASE),
    ("cadence-3", replace(BASE, search_cadence_ms=3)),
    ("gain-18", replace(BASE, search=18, search_accel=0)),
    ("cadence-3-gain-18", replace(BASE, search_cadence_ms=3, search=18, search_accel=0)),
    ("cadence-5-gain-18", replace(BASE, search_cadence_ms=5, search=18, search_accel=0)),
)
TICK_SECONDS = .002
TICKS = 24
TRIAL_SLOT = 1.08
GRID_SLOT = 1.50


@dataclass(frozen=True)
class Trial:
    label: str
    profile: Profile
    vinyl: bool
    duration: float
    events: tuple[tuple[float, MidiMessage], ...] = ()
    phases: tuple[tuple[float, str], ...] = ()
    direct: bool = False


def pulses(status, control, direction, count, start=0.):
    return tuple((start + index * TICK_SECONDS, (status, control, 1 if direction > 0 else 127))
                 for index in range(count))


def full_trials(repeats: int) -> list[Trial]:
    press, release = (0x91, 8, 127), (0x91, 8, 0)
    trials = []
    for rep in range(1, repeats + 1):
        prefix = f"{rep:02d}-"
        def append(name, vinyl, duration, events=(), phases=(), profile=BASE):
            trials.append(Trial(prefix + name, profile, vinyl, duration, events, phases))
        append("control", True, .24)
        order = SEARCH_PROFILES if rep % 2 else tuple(reversed(SEARCH_PROFILES))
        for name, profile in order:
            for direction in (1, -1) if rep % 2 else (-1, 1):
                suffix = "cw" if direction > 0 else "ccw"
                strokes = pulses(0xB4, 9, direction, 120)
                append(f"shift-{name}-{suffix}", True, strokes[-1][0], strokes, profile=profile)
        append("bend-rim", True, .222, pulses(0xB1, 9, 1, 112))
        bend = pulses(0xB1, 9, 1, 72) + pulses(0xB1, 9, -1, 72, .144)
        append("bend-reversal", True, bend[-1][0], bend, ((.144, "reverse-ccw"),))
        append("touch-vinyl-on", True, .26, ((0, press), (.26, release)), ((.26, "release"),))
        scratch = ((0, press),) + pulses(0xB1, 10, 1, 74, .060) + pulses(0xB1, 10, -1, 74, .208)
        append("scratch-reverse-hold", True, .52, scratch + ((.52, release),),
               ((.060, "motion"), (.208, "reverse-ccw"), (.354, "last-motion"), (.52, "release")))
        append("touch-vinyl-off", False, .26, ((0, press), (.26, release)), ((.26, "release"),))
        surface = ((0, press),) + pulses(0xB1, 10, 1, 112, .030) + ((.29, release),)
        append("platter-vinyl-off", False, .29, surface, ((.030, "motion"), (.252, "last-motion")))
        shift = pulses(0xB4, 9, 1, 112)
        append("shift-bend-vinyl-off", False, shift[-1][0], shift)
    return trials


def native_search_trials(repeats: int) -> list[Trial]:
    trials = []
    for rep in range(1, repeats + 1):
        prefix = f"{rep:02d}-"

        def append(name, duration, packets, phases=()):
            trials.append(Trial(prefix + name, BASE, True, duration, tuple(packets), phases, True))

        def needle(name, value):
            append(name, .018, ((0, (0x90, TargetNote.NEEDLE_TOUCH, 127)),
                                (.012, (0xB0, TargetCC.NEEDLE_SEARCH, value)),
                                (.018, (0x90, TargetNote.NEEDLE_TOUCH, 0))))

        def relative(name, code, interval, count, distance, *, neutral=False):
            for direction, direction_name in ((1, "cw"), (-1, "ccw")):
                packets = [(index * interval, (0xB0, code, 64 + direction * (
                    (index + 1) * distance // count - index * distance // count)))
                           for index in range(count)]
                stop = packets[-1][0]
                phases = ()
                if neutral:
                    packets.append((stop + .008, (0xB0, code, 0x40)))
                    phases = ((stop + .008, "neutral"),)
                append(f"{name}-{direction_name}", stop, packets, phases)

        needle("needle-25pct", 32)
        cadence = ((.003, 120), (.005, 72), (.008, 45))
        for ms, count in cadence if rep % 2 else tuple(reversed(cadence)):
            relative(f"cc26-{ms * 1000:g}ms-equal-units", TargetCC.WHEEL_SEARCH, ms, count, 2160)
        relative("cc26-5ms-neutral", TargetCC.WHEEL_SEARCH, .005, 72, 2160, neutral=True)
        relative("cc26-address-check", TargetCC.WHEEL_SEARCH, .003, 6, 6)
        needle("needle-50pct", 64)
        relative("cc1f-address-check", TargetCC.JOG_SEARCH, .003, 6, 6)
        relative("cc1f-3ms-18units", TargetCC.JOG_SEARCH, .003, 9, 18)
        relative("cc1f-5ms-18units", TargetCC.JOG_SEARCH, .005, 9, 18)
    return trials


def search_grid_trials(repeats: int) -> list[Trial]:
    trials = []
    for rep in range(1, repeats + 1):
        prefix = f"{rep:02d}-"
        trials.append(Trial(prefix + "grid-control", BASE, True, .24, direct=True))
        for label, count, spacing in (("single", 1, .003), ("burst-six", 6, .003),
                                      ("spaced-six", 6, .12), ("continuous-fast", 24, .006),
                                      ("continuous-slow", 18, .025)):
            for name, value in (("cw", 65), ("ccw", 63)):
                packets = tuple((index * spacing, (0xB0, TargetCC.JOG_SEARCH, value))
                                for index in range(count))
                trials.append(Trial(prefix + f"grid-{label}-{name}", BASE, True,
                                    max(.004, packets[-1][0]), packets, direct=True))
    return trials


def audio_latency_trials(repeats: int) -> list[Trial]:
    wanted = ("-control", "-bend-rim", "-touch-vinyl-on", "-scratch-reverse-hold")
    return [trial for trial in full_trials(repeats) if trial.label.endswith(wanted)]


PROBE_SUITES = {
    "full": (full_trials, TRIAL_SLOT),
    "native-search": (native_search_trials, TRIAL_SLOT),
    "search-grid": (search_grid_trials, GRID_SLOT),
    "audio-latency": (audio_latency_trials, TRIAL_SLOT),
}


@contextmanager
def windows_timer():
    with WindowsTimer() as timer:
        yield timer.wait


def run(sink, latency, *, clock=perf_counter, timer=windows_timer, suite="shift", repeats=2):
    """Same SHIFT-rim gesture in both directions for every profile."""
    if suite in PROBE_SUITES:
        make_trials, slot = PROBE_SUITES[suite]
        run_full(sink, latency, make_trials(repeats), clock=clock, timer=timer, slot=slot)
        return
    sequence = 0
    with timer() as wait_until:
        start = clock() + .75
        for index, (name, profile) in enumerate(SEARCH_PROFILES):
            for reverse in (False, True):
                label = f"{name}-{'ccw' if reverse else 'cw'}"
                at = start + (index * 2 + reverse) * .75
                translator = profile.translator()
                for tick in range(TICKS):
                    due = at + tick * TICK_SECONDS
                    wait_until(due)
                    now = clock()
                    if tick == 0:
                        latency.mark("app_probe_start", timestamp=due, detail=label)
                    if now - due > .003:
                        latency.mark("app_probe_late", timestamp=now, detail=label)
                        translator.reset_jog(0)
                        continue
                    sequence += 1
                    message = (0xB4, 0x09, 127 if reverse else 1)
                    latency.current = InputEvent(sequence, due, 0, message, 1, 0)
                    try:
                        latency.mark("input", timestamp=due)
                        latency.mark("dequeue", timestamp=now)
                        for outgoing in translator.feed(message, due, processed_at=now):
                            sink(outgoing)
                    finally:
                        latency.current = None
                latency.mark("app_probe_stop", timestamp=at + (TICKS - 1) * TICK_SECONDS,
                             detail=label)
        wait_until(start + len(SEARCH_PROFILES) * 1.5)


def run_full(sink, latency, trials, *, clock, timer, slot=TRIAL_SLOT, sequence=0):
    actual_vinyl = True
    active = None
    held_buttons = set()

    def apply_vinyl(value):
        active.decks[0].vinyl = not value
        t = clock()
        for message in active.feed((0x91, 3, 127), t) + active.feed((0x91, 3, 0), t):
            sink(message)

    try:
        with timer() as wait_until:
            start = clock() + .80
            for index, trial in enumerate(trials):
                at = start + index * slot
                active = trial.profile.translator()
                active.decks[0].shift_vinyl_off_bend = not trial.vinyl
                if actual_vinyl != trial.vinyl:
                    wait_until(at - .28)
                    apply_vinyl(trial.vinyl)
                    actual_vinyl = trial.vinyl
                    latency.mark("app_probe_vinyl", detail=f"{trial.label}|{'on' if actual_vinyl else 'off'}")
                active.decks[0].vinyl = actual_vinyl
                for when, label in trial.phases:
                    latency.mark("app_probe_phase", timestamp=at + when, detail=f"{trial.label}|{label}")
                wait_until(at)
                latency.mark("app_probe_start", timestamp=at, detail=trial.label)
                expected = str(len(trial.events)) if trial.direct else ""
                latency.mark("app_probe_plan", timestamp=at,
                             detail=f"{trial.label}|{len(trial.events)}|{expected}")
                previous = None
                delay_before = 0.
                end_delay = 0.
                peak_slip = 0.
                timing_stretched = False
                for delay, packet in trial.events:
                    due = at + delay
                    if trial.direct and previous is not None:
                        due = max(due, previous + delay - delay_before - .00025)
                    wait_until(due)
                    observed = clock()
                    slip = observed - (at + delay)
                    peak_slip = max(peak_slip, slip)
                    timing_stretched |= trial.direct and (observed - due > .003 or slip > .020)
                    too_late = slip > .150 if trial.direct else observed - due > .003
                    if packet[0] >> 4 == 0xB and too_late:
                        latency.mark("app_probe_late", timestamp=observed, detail=trial.label)
                        active.reset_jog(0)
                        continue
                    if trial.direct:
                        previous, delay_before = observed, delay
                        if delay <= trial.duration:
                            end_delay = max(0., slip)
                    sequence += 1
                    latency.current = InputEvent(sequence, due, 0, packet, 1, 0)
                    try:
                        latency.mark("app_probe_command" if trial.direct else "input", timestamp=due)
                        latency.mark("dequeue", timestamp=observed)
                        messages = (packet,) if trial.direct else active.feed(packet, due, processed_at=observed)
                        for message in messages:
                            sink(message)
                            if trial.direct and message[0] & 0xF0 == 0x90:
                                if message[2]:
                                    held_buttons.add(message[:2])
                                else:
                                    held_buttons.discard(message[:2])
                    finally:
                        latency.current = None
                stop = at + trial.duration + end_delay
                wait_until(stop)
                latency.mark("app_probe_stop", timestamp=stop, detail=trial.label)
                latency.mark("app_probe_timing", timestamp=stop,
                             detail=f"{trial.label}|{peak_slip * 1000:.3f}|{int(timing_stretched)}")
            wait_until(start + len(trials) * slot)
    finally:
        for status, note in sorted(held_buttons):
            sink((status, note, 0))
        if active is not None:
            for message in active.release():
                sink(message)
            if not actual_vinyl:
                apply_vinyl(True)
                latency.mark("app_probe_vinyl", detail="restore|on")
    return sequence


def audio_paths(wav):
    return tuple(wav.with_suffix(suffix) for suffix in
                 (".clock.json", ".position.csv", ".actions.csv", ".summary.csv"))


@contextmanager
def capture_audio(wav, seconds, *, line_input=False):
    from .audio_clock import record

    clock, *_ = audio_paths(wav)
    if any(path.exists() for path in (wav, *audio_paths(wav))):
        raise ValueError(f"{wav}: Choose a new name for the measurement files.")
    wav.parent.mkdir(parents=True, exist_ok=True)
    started, stopped = Event(), Event()
    errors = []

    def capture():
        try:
            record(wav, clock, seconds + 2,
                   line_input=line_input, ready=started, stopped=stopped)
        except (OSError, ValueError) as error:
            errors.append(error)
        finally:
            started.set()

    worker = Thread(target=capture, name="Jog application audio", daemon=True)
    worker.start()
    try:
        if not started.wait(3.0):
            raise OSError("The audio device was not ready in time.")
        if errors:
            raise errors[0]
        yield
    finally:
        stopped.set()
        worker.join(timeout=3)
    if worker.is_alive():
        raise OSError("The audio driver did not end the recording.")
    if errors:
        raise errors[0]


def run_with_audio(sink, latency, wav, *, line_input=False, suite="shift", repeats=2):
    if suite in PROBE_SUITES:
        make_trials, slot = PROBE_SUITES[suite]
        seconds = len(make_trials(repeats)) * slot
    else:
        seconds = len(SEARCH_PROFILES) * 1.5
    with capture_audio(wav, seconds, line_input=line_input):
        run(sink, latency, suite=suite, repeats=repeats)


def report_audio(wav, midi, *, deck=1, label_prefix=""):
    from .audio_response import report as response_report
    from .position_probe import aligned_offset, position_points, write_actions, write_points

    clock, positions, actions, report = audio_paths(wav)
    series = position_points(wav)
    if sum(point.position is not None for point in series) < 20:
        raise ValueError("Too few stereo position data. Check the test track and the stereo capture path.")
    write_points(positions, series)
    write_actions(midi, actions, deck, aligned_offset(midi, clock, None), label_prefix=label_prefix)
    with report.open("x", encoding="utf-8", newline="") as stream:
        response_report(wav, actions, midi, clock, stream, points=series)
    print(f"Jog application comparison: {report}")
