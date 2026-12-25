import argparse
import csv
import json
import math
import sys
from collections import Counter
from contextlib import ExitStack, contextmanager
from io import StringIO
from pathlib import Path
from queue import Empty, Full
from threading import Event, Lock, Thread
from time import perf_counter
from types import SimpleNamespace

from .errors import describe
from .definitions import (
    HERCULES_PORT, NOTICE_UNOFFICIAL_EN, PROBE_CONTROLS, PROBE_FORMATS, VIRTUAL_PORT_NAMES, DDJ_SX_PORT, DECK_CHANNELS, HardwareCC, JOG_TICKS_PER_REVOLUTION, OUTPUT_NAME, SHIFT_MULTIPLIER,
    is_jog_message, uses_ddj_sx_port,
)
from .console_exit import console_close_guard, lights_off_packets
from .latency import LatencyLog
from .texte import choose, set_language, t
from .ddj_sx_protocol import SXGeometry
from .translate import DDJ_SX_BEND, JOG_MODES, Translator

CAPTURE_HEADER = ["seconds", "status", "data1", "data2"]


def gain(text: str) -> float:
    value = float(text)
    if not 0.1 <= value <= 63:
        raise argparse.ArgumentTypeError("expects 0.1 to 63")
    return value


def duration(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("expects a positive duration")
    return value


def format_midi(message) -> str:
    return " ".join(f"{part:02X}" for part in message)


def live(source, translator: Translator, sink, end: float | None = None, raw=None,
         *, jog_max_age: float = 0.020, latency: LatencyLog | None = None, wake=None,
         controls=None, control_timer=None) -> None:
    native = translator.native_motion
    motion_generations = [None, None]

    def current(deck):
        generation = motion_generations[deck]
        return generation is not None and source.events.is_current(deck, generation)

    def wait_input(now, timeout):
        if wake is None:
            return source.events.get(timeout=max(0.0, timeout))
        try:
            return source.events.get(timeout=0)
        except Empty:
            if wake(now + timeout):
                return None
            return source.events.get(timeout=0)

    while True:
        if source.error is not None:
            raise OSError(source.error)
        now = perf_counter()
        if end is not None and end <= now:
            return
        deadline = translator.deadline
        mixer_deadline = control_timer(now) if control_timer is not None else None
        timeout = min(t - now for t in (now + 0.1, deadline, mixer_deadline, end) if t is not None)
        try:
            event = wait_input(now, timeout)
        except Empty:
            due_by_deck = [None, None]
            if native is not None:
                for channel in range(2):
                    if not current(channel):
                        native.reset(channel, "superseded")
                    due_by_deck[channel] = native.streams[channel].deadline
            observed = perf_counter()
            for outgoing in translator.flush(observed):
                if native is not None and outgoing[0] & 0xF0 == 0xB0 and is_jog_message(outgoing):
                    channel = outgoing[0] & 15
                    if not current(channel):
                        continue
                    due = due_by_deck[channel]
                    if latency is not None and due is not None:
                        latency.mark("sx_timer", timestamp=observed, output=outgoing,
                                     detail=f"{max(0., observed - due) * 1000:.3f}")
                sink(outgoing)
            continue
        if event is None:
            continue
        if raw is not None:
            raw(event.arrival, event.message)
            continue
        if event.vinyl_feedback is not None:
            if latency is not None:
                latency.mark("midi_out_vinyl_applied", timestamp=event.arrival, output=event.message)
            for outgoing in translator.follow_vinyl(*event.vinyl_feedback):
                sink(outgoing)
            continue
        if event.track_loaded is not None:
            if latency is not None:
                latency.mark("midi_out_loaded_applied", timestamp=event.arrival, output=event.message)
            for outgoing in translator.track_loaded(event.track_loaded):
                sink(outgoing)
            continue
        if latency is not None:
            latency.current = event
            latency.mark("input", timestamp=event.arrival)
            latency.mark("dequeue")
        try:
            if controls is not None and controls(event.message):
                continue
            reason = source.events.rejection(event, jog_max_age)
            if reason:
                translator.reset_jog(event.deck)
                if latency is not None:
                    latency.mark("drop", detail=reason)
                continue
            if event.deck is not None and (translator.jog_uses_processing_clock or native is not None):
                motion_generations[event.deck] = event.generation
                observed_at = event.arrival
                if event.driver_arrival is not None:
                    observed_at = min(observed_at, event.driver_arrival)
                messages = translator.feed(event.message, event.arrival, observed_at=observed_at,
                                           processed_at=perf_counter())
            else:
                messages = translator.feed(event.message, event.arrival,
                                           processed_at=perf_counter() if native is not None else None)
            if latency is not None:
                latency.mark("translated", detail=str(len(messages)))
            for outgoing in messages:
                if event.deck is not None and outgoing[0] & 0xF0 == 0xB0 and is_jog_message(outgoing):
                    reason = source.events.rejection(event, jog_max_age)
                    if reason:
                        translator.reset_jog(event.deck)
                        if latency is not None:
                            latency.mark("drop", output=outgoing, detail=reason)
                        continue
                sink(outgoing)
        finally:
            if latency is not None:
                latency.current = None


class WindLog:
    """Log only: the playback position of a deck while it is wound with SHIFT, so that the winding speed
    Rekordbox really reaches can be read from the latency log (stage "wind_position"). Only with --wind-position."""

    STEP_S, TAIL_S = .05, .5

    def __init__(self, translator, source, latency):
        self.translator, self.source, self.latency = translator, source, latency
        self.until = [0., 0.]
        self.next_at = 0.

    def sample(self, now):
        motion = self.translator.native_motion
        if motion is None or self.source is None or now < self.next_at:
            return
        self.next_at = now + self.STEP_S
        jog = motion.active_at
        for index, deck in enumerate(self.translator.decks):
            if deck.searching and jog is not None and now - jog < self.TAIL_S:
                self.until[index] = now + self.TAIL_S
            if now >= self.until[index]:
                continue
            state = self.source.state(index, now)
            if state is None:
                continue
            length = "-" if state.length_s is None else f"{state.length_s:.1f}"
            self.latency.mark("wind_position", external=True, detail=(
                f"deck={index + 1} position={state.position_s:.3f} length={length} "
                f"search={motion.search_percent}"))


def replay(path: Path, translator: Translator, output_name: str = OUTPUT_NAME,
           probe_tempo: bool = False) -> None:
    def format_output(message):
        packet = format_midi(message)
        if not translator.ddj_sx_jog:
            return packet
        port = DDJ_SX_PORT if uses_ddj_sx_port(message, probe_tempo) else output_name
        return f"[{port}] {packet}"

    count = 0
    previous = 0.0
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, []) != CAPTURE_HEADER:
            raise ValueError(f"{path}: unknown CSV header")
        for line, row in enumerate(reader, 2):
            try:
                time, status, code, value = row
                timestamp = float(time)
                message = (int(status, 16), int(code, 16), int(value, 16))
                if (not math.isfinite(timestamp) or timestamp < previous
                        or not 0x80 <= message[0] <= 0xEF
                        or any(not 0 <= byte <= 0x7F for byte in message[1:])):
                    raise ValueError
            except ValueError as exc:
                raise ValueError(f"{path}:{line}: invalid MIDI event") from exc
            if translator.native_motion is not None:
                while (deadline := translator.deadline) is not None and deadline < timestamp:
                    for packet in translator.flush(deadline):
                        print(f"{deadline:10.6f}  [Timer] >  {format_output(packet)}")
            outgoing = translator.feed(message, timestamp)
            print(f"{timestamp:10.6f}  {format_midi(message)}  >  "
                  f"{' | '.join(map(format_output, outgoing)) or '-'}")
            previous = timestamp
            count += 1
    if translator.native_motion is not None:
        while (deadline := translator.deadline) is not None:
            for packet in translator.flush(deadline):
                print(f"{deadline:10.6f}  [Timer] >  {format_output(packet)}")
    for outgoing in translator.flush(float("inf")) + translator.release():
        print(f"            >  {format_output(outgoing)}")
    print(f"{count} inputs replayed (simulation in memory).")


def run_windows(args, translator: Translator) -> None:
    from .controller_mapping import ControllerCommands, LedFeedback, led_sender
    from .deck_mapping import DECK_MIDI_QUANTIZE_NOTE, QUANTIZE_NOTE, hercules_route, quantize_address
    from .effects_mapping import GUIDE_SWITCH, TEMPO_LED_NOTES, BrowserLight
    from .control_sync import ControlSync, resend_known
    from .mixer_mapping import NATIVE_FADERS, SOFTWARE_MASTER, MixerCommands
    from .pad_direct import (DIRECT_BY_FUNCTION, DIRECT_BY_KEY, DIRECT_STATUS, SAMPLER_FUNCTION_INDEX, DirectLights, ModeLamps,
                             effective_functions)
    from .pad_mapping import (BANK_BY_SELECTOR, LowerEffects, PadCommands, PadFeedback, PadLayout, ShiftLayer, fx_shift_echo,
                              read_color_map)
    from .einrichtung import rekordbox_to_use
    from .environment import rekordbox_running, report, wait_for_rekordbox_ports
    from .hotplug import HardwareWatch, LedPort, Reconnector
    from .winmm import Midi, choose, hardware

    midi = Midi()
    inputs, outputs = midi.ports("In"), midi.ports("Out")
    if args.check:
        report()
    if args.check or args.list:
        for direction, ports in (("IN", inputs), ("OUT", outputs)):
            print(f"{direction}: {', '.join(p.name for p in ports) or '(none)'}")
        return
    if args.probe_mixer_screen is not None:
        from .mixer_screen import run_windows_probe

        run_windows_probe(args, midi, inputs, outputs)
        return
    source = choose(inputs, args.input, "MIDI input")
    if args.ddj_sx_jog_test:
        hardware(source, "Hardware input")
    if args.capture:
        args.capture.parent.mkdir(parents=True, exist_ok=True)
        with midi.input(source) as handle, args.capture.open(
                "x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(CAPTURE_HEADER)
            start = perf_counter()
            if args.capture_clock:
                with args.capture_clock.open("x", encoding="utf-8") as clock:
                    json.dump({"midi_origin_qpc": start}, clock)

            def record(timestamp, message):
                relative = max(0.0, timestamp - start)
                writer.writerow((f"{relative:.6f}", *(f"{byte:02X}" for byte in message)))
                if args.trace:
                    print(f"{relative:10.6f}  {format_midi(message)}")

            print(f"Recording from {source.name}: {args.capture} (Ctrl+C ends it)")
            live(handle, translator, None, start + args.seconds, raw=record)
        return

    print(NOTICE_UNOFFICIAL_EN, flush=True)      # the console is always English
    ddj_name = DDJ_SX_PORT.casefold()
    if any(port.name.casefold() == ddj_name for port in inputs + outputs):
        raise ValueError(t("br.err.busy_ddj", name=DDJ_SX_PORT))
    from .mapping_check import startup_notice

    notice = startup_notice()
    if notice:
        print("\n".join(["", "=" * 70, *notice, "=" * 70, ""]), flush=True)
    # Tempo, Vinyl, Quantize, Master, loaded, On Air and pad colors share this one port; the bridge owns it itself.
    target = SimpleNamespace(name=args.hercules_port)
    if any(port.name.casefold() == target.name.casefold() for port in inputs + outputs):
        raise ValueError(t("br.err.busy", name=target.name))
    if rekordbox_running():
        raise ValueError(t("br.err.rb_running"))
    if source.name.casefold() == target.name.casefold():
        raise ValueError(t("br.err.separate_ports"))
    commands = (ControllerCommands(mixer=args.mixer_mapping, decks=args.deck_mapping,
                                   effects=args.effects_mapping)
                if args.controller_mapping else None)
    feedback = (LedFeedback(mixer=args.mixer_mapping, decks=args.deck_mapping,
                            effects=args.effects_mapping)
                if commands is not None else None)
    pads = PadCommands() if args.pad_mapping else None
    if args.deck_ui_profile is not None:
        from .live_deck_ui import DeckProfile, DeckUi

        try:
            ui_profile = DeckProfile(args.deck_ui_profile)
        except (KeyError, TypeError) as error:
            raise ValueError(f"Invalid Rekordbox deck profile: {error}") from error
    else:
        ui_profile = None
    deck_ui = None
    pad_feedback = (PadFeedback(read_color_map(args.pad_color_map) if args.pad_color_map else None,
                                ui_hot_cues=ui_profile.hot_cues if ui_profile is not None else ())
                    if pads is not None else None)
    if args.mixer_pad_feedback:
        from .performance_feedback import MixerPadFeedback

        mixer_cues = MixerPadFeedback(pad_feedback, read_color_map(args.mixer_pad_color_map)
                                      if args.mixer_pad_color_map else None)
    elif args.mixer_cue_feedback:
        from .sx2_led_probe import MixerCueFeedback

        mixer_cues = MixerCueFeedback(pad_feedback)
    else:
        mixer_cues = None
    from .hot_cue_pages import HOT_CUE, HOT_CUE_2, STORED_BANK, HotCuePage2, page_leds

    cues_2 = HotCuePage2() if pad_feedback is not None else None      # Hot Cue I to P (page 2 of the HOT CUE key)
    lower_effects = LowerEffects(pad_feedback) if pad_feedback is not None else None      # Pad FX 9 to 16
    pad_lock = Lock()
    mixer = (MixerCommands(software_master=args.master_software)
             if args.mixer_mapping or args.effects_mapping else None)
    sync = (ControlSync(software_master=args.master_software)
            if mixer is not None and commands is not None else None)
    browser = BrowserLight(args.browser_ring_midi) if args.effects_mapping else None
    browser_lock = Lock()
    beat_wanted = args.browser_ring_beat or args.beatmatch_guide
    master_flags = None
    beat_feedback = None
    if beat_wanted:
        from .beat_source import MasterFlags

        master_flags = MasterFlags()
    extra_pad_frames = set()
    mixer_ready = Event()
    mixer_started = False
    led_port = None
    if feedback is not None:
        led_port = choose(outputs, args.controller_led_output or source.name, "Hercules LED output")
        hardware(led_port, "Hercules LED output")
        if led_port.name.casefold() in (target.name.casefold(), ddj_name):
            raise ValueError("The Hercules LED output must be a hardware port of its own.")
    installed = rekordbox_to_use()
    feedback_packets = 0
    play_feedback = Counter()
    vinyl_feedback = {}
    latency = None
    queue_led = None

    def observe_jog_input(at, message):
        status, code, _ = message
        if (status & 0xF0 == 0xB0 and (status & 0x0F) in DECK_CHANNELS
                and code in (HardwareCC.JOG_EDGE, HardwareCC.JOG_TOP)):
            latency.mark("winmm_jog", timestamp=at, input_message=message, external=True)

    shift_layer = ShiftLayer()
    pad_layout = PadLayout()

    def direct_led(led):
        """A LED packet of a direct pad group (device order, both layers written explicitly)."""
        queue_led(led)

    direct_lights = DirectLights(direct_led)
    mode_lamps = ModeLamps()

    def enqueue_led(led, *, device=False):
        """Queue one LED packet; pad and mode-key packets come in function order unless `device`."""
        if not device and mode_lamps.holds(led):
            return                     # the lamp of the active group stays on, whatever Rekordbox reports
        for converted in (led,) if device else pad_layout.to_device(led):
            for packet in shift_layer.expand(converted):
                queue_led(packet)

    def show_cues_2(leds):
        """Pad lights of Hot Cue I to P, on every device bank that shows that page now."""
        for status, pad, color in leds:
            for bank in pad_layout.banks_of(status - 0x96, HOT_CUE_2):
                enqueue_led((status, bank * 16 + pad, color), device=True)

    def show_hot_cues(deck):
        """All eight Hot Cue pads of the page that is active (after the page or the assignment changed)."""
        with pad_lock:
            for led in page_leds(pad_feedback, deck):
                enqueue_led(led)
            show_cues_2(cues_2.page(deck))

    link = None                        # the window's pipe (--fenster), set once the bridge is running
    sampler_turned = Event()           # set when the bridge turned the Sampler page (wakes the stored-color reader)

    if pads is not None:
        def mode_pressed(deck, key):
            if link is not None:
                link.event(f"MODUS {deck + 1} {key}")
            pad_layout.mode_pressed(deck, key)
            if pad_feedback is not None and pads.assignment.device_bank_function[key] in DIRECT_BY_FUNCTION:
                pad_feedback.mode[deck] = None           # Rekordbox leaves the old bank and does not say so on this port
            for led in mode_lamps.pressed(deck, key):
                enqueue_led(led, device=True)

        def direct_pressed(deck, bank, function, layer, pad, down):
            if pad_feedback is not None:
                pad_feedback.mode[deck] = None
            direct_lights.pressed(deck, bank, function, layer, pad, down)

        def fx_pad(deck, function, pad, down):
            """Pad of an effect 9 to 16 pressed or let go."""
            if lower_effects is not None:
                with pad_lock:
                    for led in lower_effects.pressed(deck, function, pad, down):
                        enqueue_led(led)

        def page_changed(deck, function, page):
            """The bridge turned a page of a group: pads of an old group show neutral colors until Rekordbox reports."""
            if function == SAMPLER_FUNCTION_INDEX:
                sampler_turned.set()       # the stored Sampler colors of the new bank are read at once, not 3 s later
            if pad_feedback is not None:
                with pad_lock:
                    leds = pad_feedback.set_page(deck, function, page)
                for led in leds:
                    enqueue_led(led)

        PAD_FX = (1, 5)                    # pad_mapping.BANKS order

        def fx_turned(deck, device_bank):
            """The key turned its group (Pad FX 1-8 / 9-16, Beat Loop 1 / 2, Hot Cue A-H / I-P): the pads show it now."""
            if latency is not None:
                page = effective_functions(pads.assignment, pads.fx_flipped[deck])[device_bank]
                names = {1: "Pad FX 1", 5: "Pad FX 2", HOT_CUE: "Hot Cue A-H", HOT_CUE_2: "Hot Cue I-P",
                         DIRECT_BY_KEY["beat_loop"].function: "Beat Loop 1 (PAD1-8)",
                         DIRECT_BY_KEY["beat_loop_2"].function: "Beat Loop 2 (PAD9-16)"}
                half = " effects 9-16" if page in pads.fx_lower[deck] else " effects 1-8" if page in PAD_FX else ""
                latency.mark("pad_page", external=True,
                             detail=f"deck={deck + 1} key={device_bank} shows {names[page]}{half}")
            if pads.assignment.device_bank_function[device_bank] == HOT_CUE:
                show_hot_cues(deck)
                return
            if pads.assignment.device_bank_function[device_bank] not in PAD_FX:
                with pad_lock:
                    direct_lights.show_bank(pads.assignment, deck, device_bank)
                return
            if pad_feedback is None:
                return
            leds = []
            with pad_lock:
                function = pads.assignment.device_bank_function[device_bank]
                for note in range(function * 16, function * 16 + 16):
                    address = 0x96 + deck, note
                    color = pad_feedback.pad_color(address)
                    pad_feedback.last[address] = color
                    leds.append((*address, color))
            for led in leds:
                enqueue_led(led)

        pad_layout.flipped = direct_lights.flipped = pads.fx_flipped
        pad_layout.lower = pads.fx_lower
        pads.on_fx = fx_turned
        pads.on_mode = mode_pressed
        pads.on_direct = direct_pressed
        pads.on_fx_pad = fx_pad
        pads.on_page = page_changed

    live_settings = None

    def relight_pads(old_assignment):
        """The pad assignment changed: switch off what moved away, show the state at the new places."""
        from .live_settings import relight_leds

        with pad_lock:
            lit = [(*address, color) for address, color in pad_feedback.last.items() if color]
        for deck in (0, 1):            # Hot Cue may have shown I to P there: dark first
            for bank in old_assignment.function_device_banks[HOT_CUE]:
                for pad in range(8):
                    enqueue_led((0x96 + deck, bank * 16 + pad, 0), device=True)
        direct_lights.clear(old_assignment)
        shift_layer.forget()
        for led, device in relight_leds(old_assignment, pads.assignment, lit):
            enqueue_led(led, device=device)
        direct_lights.show(pads.assignment)
        for deck in (0, 1):
            for led in mode_lamps.lamps(deck):
                enqueue_led(led, device=True)
        with pad_lock:
            for led in pad_feedback.slicers_not_on():
                enqueue_led(led)

    def apply_led_feedback(packet, *, quantize_port=False):
        if feedback is not None and (leds := feedback.hardware_packets(packet, quantize_port=quantize_port)):
            for led in leds:
                enqueue_led(led)
            if latency is not None:
                stage = "quantize_feedback" if quantize_port else "controller_feedback"
                latency.mark(stage, output=tuple(packet), external=True)

    def observe_feedback(packet: bytes):
        nonlocal feedback_packets
        feedback_packets += 1
        if (pad_feedback is not None and latency is not None and
                (len(packet) != 3 or packet[0] in (0x8F, 0x9F))):
            preview = packet[:256]
            if len(extra_pad_frames) < 128 and preview not in extra_pad_frames:
                extra_pad_frames.add(preview)
                latency.mark("sx_extra_rx", output=tuple(preview), detail=f"bytes={len(packet)}", external=True)
        if len(packet) != 3:
            return
        if master_flags is not None:
            master_flags.receive(packet)
        if latency is not None:
            status, note, _ = packet
            if ((status, note & ~0x20) in NATIVE_FADERS
                    or status in (0x8B, 0x9B) and note in (0x0C, 0x0D)
                    or status == 0xBB and note in (4, 5)):
                latency.mark("native_state_rx", output=tuple(packet), external=True)
        if (args.mixer_mapping and not mixer_ready.is_set()
                and (packet[0] in (0x90, 0x91, 0x9B)
                     or (packet[0] in (0xB0, 0xB1) and packet[1] == 0x02))):
            mixer_ready.set()
        if sync is not None and (packet[0] in (0x90, 0x91, 0x9B)
                                 or (packet[0] in (0xB0, 0xB1) and packet[1] == 0x02)):
            sync.rekordbox_ready(perf_counter())
        apply_led_feedback(packet)
        if args.effects_mapping and packet[0] in (0x80, 0x81, 0x90, 0x91) and packet[1] in TEMPO_LED_NOTES:
            if latency is not None:
                latency.mark("guide_rx", output=tuple(packet), external=True)
        if pad_feedback is not None:
            if deck_ui is not None:
                deck_ui.observe_cue(packet)
            if latency is not None and packet[0] in (0x87, 0x88, 0x97, 0x98):
                latency.mark("pad_rx", output=tuple(packet), external=True)
            if latency is not None and packet[0] in (0x80, 0x81, 0x90, 0x91) and packet[1] in BANK_BY_SELECTOR:
                latency.mark("pad_mode_rx", output=tuple(packet), external=True)
            if (packet[0] in (0x87, 0x88, 0x97, 0x98)
                    or packet[0] in (0x80, 0x81, 0x90, 0x91) and packet[1] in BANK_BY_SELECTOR):
                with pad_lock:
                    if not fx_shift_echo(packet) and (led := pad_feedback.receive(packet)) is not None:
                        enqueue_led(led)
                    for led in pad_feedback.slicer_is_on(packet):
                        enqueue_led(led)
            if deck_ui is not None and packet[0] in (0x90, 0x91) and packet[1:] == bytes((0x1B, 0x7F)):
                deck_ui.refresh_cues(packet[0] - 0x90)
        if packet[0] in (0x8B, 0x9B) and packet[1] < 2:
            at = perf_counter()
            if beat_feedback is not None and beat_feedback.numbers is not None and (
                    packet[0] == 0x8B or packet[2] in (0, 0x7F)):
                beat_feedback.numbers.set_loaded(packet[1], packet[0] == 0x9B and packet[2] != 0)
            if pad_feedback is not None and (packet[0] == 0x8B or packet[2] in (0, 0x7F)):
                with pad_lock:
                    if mixer_cues is not None:
                        leds = mixer_cues.primary_load(packet[1], packet[0] == 0x9B and packet[2] == 0x7F, now=at)
                        show_cues_2(cues_2.load(packet[1], packet[0] == 0x9B and packet[2] == 0x7F, "primary", at))
                    elif args.pad_metadata_colors or packet[0] == 0x8B or packet[2] == 0:
                        leds = pad_feedback.clear_hot_cues(packet[1])
                    else:
                        leds = ()
                    for led in leds:
                        enqueue_led(led)
            if browser is not None and (packet[0] == 0x8B or packet[2] in (0, 0x7F)):
                with browser_lock:
                    if (led := browser.receive(packet[1], packet[0] == 0x9B and packet[2] != 0, at)) is not None:
                        enqueue_led(led)
            if latency is not None:
                latency.mark("midi_out_loaded", timestamp=at, output=tuple(packet), external=True)
            if deck_ui is not None and packet[0] == 0x9B and packet[2] == 0x7F:
                deck_ui.refresh_cues(packet[1], load=True)
            if (translator.native_motion is not None and not args.jog_app_probe
                    and (packet[0] == 0x8B or packet[2] in (0, 0x7F))):
                try:
                    handle.events.put_track_indicator(at, packet[1], packet[0] == 0x9B and packet[2] != 0)
                except Full:
                    handle.error = "MIDI input buffer full during the load indicator."
        elif 0x90 <= packet[0] <= 0x93:
            if packet[1] in (0x0B, 0x47):
                play_feedback[packet[:2]] += 1
            if (packet[1] == 0x0B and packet[0] in (0x90, 0x91) and beat_feedback is not None
                    and beat_feedback.numbers is not None):
                beat_feedback.numbers.set_play_led(packet[0] - 0x90, packet[2] != 0)
                if latency is not None:
                    latency.mark("midi_out_play", output=tuple(packet), external=True)
            elif packet[1] == 0x0C and latency is not None:
                latency.mark("midi_out_cue", output=tuple(packet), external=True)
            elif packet[1] in (0x40, 0x63, 0x3E) and latency is not None:
                latency.mark("midi_out_slip", output=tuple(packet), external=True)
            elif packet[1] == 0x0D and packet[2] in (0, 0x7F):
                vinyl_feedback[packet[:2]] = packet[2]
                at = perf_counter()
                if latency is not None:
                    latency.mark("midi_out_vinyl", timestamp=at, output=tuple(packet), external=True)
                if args.ddj_sx_follow_vinyl and not args.jog_app_probe and packet[0] <= 0x91:
                    try:
                        handle.events.put_vinyl_feedback(at, packet[0] & 0x0F, packet[2] != 0)
                    except Full:
                        handle.error = "MIDI input buffer full during vinyl feedback."

    def observe_quantize(packet):
        if latency is not None and len(packet) == 3:
            latency.mark("quantize_rx", output=tuple(packet), external=True)
        if len(packet) == 3 and packet[1] == DECK_MIDI_QUANTIZE_NOTE:
            apply_led_feedback((packet[0], QUANTIZE_NOTE, packet[2]), quantize_port=True)

    def observe_hercules(packet):
        # One port: quantize lamps (90/91 0B) and the mixer/pad reports are told apart by the status.
        route = hercules_route(packet)
        if route == "quantize":
            observe_quantize(packet)
        elif route == "direct":
            observe_direct(packet)
        else:
            observe_mixer_utility(packet)

    def observe_direct(packet):
        """Report of Rekordbox for a row of the direct pad groups (status 8C/9C/8F/9F): log it, light the pads."""
        with pad_lock:
            whole = len(packet) == 3
            leds = cues_2.receive(tuple(packet)) if cues_2 is not None and whole else None
            effects = lower_effects.receive(tuple(packet)) if lower_effects is not None and whole else None
            if leds is not None:
                show_cues_2(leds)
                touched = len(leds)
            elif effects is not None:
                for led in effects:
                    enqueue_led(led)
                touched = 1
            else:
                touched = direct_lights.reported(pads.assignment, tuple(packet)) if pads is not None else 0
        if latency is not None:
            latency.mark("direct_rx", output=tuple(packet), detail=f"pads={touched}", external=True)

    def observe_mixer_utility(packet):
        color_statuses = ((0x87, 0x88, 0x8B, 0x8D, 0x8E, 0x97, 0x98, 0x9B, 0x9D, 0x9E)
                          if args.mixer_pad_feedback else (0x8B, 0x9B, 0x8E, 0x9E))
        if mixer_cues is not None and len(packet) == 3 and packet[0] in color_statuses:
            if latency is not None:
                latency.mark("mixer_pad_rx" if args.mixer_pad_feedback else "mixer_cue_rx",
                             output=tuple(packet), external=True)
            with pad_lock:
                for led in mixer_cues.receive(packet) if not fx_shift_echo(packet) else ():
                    enqueue_led(led)
                for led in pad_feedback.slicer_is_on(packet):
                    enqueue_led(led)
                if packet[0] in (0x8B, 0x9B) and packet[1] < 2 and packet[2] in (0, 127):
                    show_cues_2(cues_2.load(packet[1], packet[0] == 0x9B and packet[2] == 127, "color", perf_counter()))
        if (latency is not None and len(packet) == 3 and packet[0] == SOFTWARE_MASTER[0]
                and packet[1] in (SOFTWARE_MASTER[1], SOFTWARE_MASTER[1] + 0x20)):
            latency.mark("mixer_value_rx", output=tuple(packet), external=True)
        if len(packet) == 3 and packet[0] == 0xBB and packet[1] in (4, 5):
            if latency is not None:
                latency.mark("mixer_utility_rx", output=tuple(packet), external=True)
            apply_led_feedback(packet)

    def reset_mixer_feedback():
        with pad_lock:
            if lower_effects is not None:
                for led in lower_effects.clear():
                    enqueue_led(led)
            for deck in (0, 1):
                leds = (mixer_cues.invalidate(deck) if mixer_cues is not None
                        else pad_feedback.clear_banks(deck, range(8)))
                for led in leds:
                    enqueue_led(led)
                if cues_2 is not None:
                    show_cues_2(cues_2.invalidate(deck))
                if args.mixer_cue_feedback:
                    for led in feedback.hardware_packets((0xBB, 4 + deck, 0)):
                        enqueue_led(led)
        if latency is not None:
            latency.mark("mixer_feedback_reset", external=True)

    jog_output = None
    quantize_output = None
    mixer_utility_output = None
    handle = None
    led_state = {}
    lights_lock = Lock()
    lights_swept = Event()
    closing_lights = Event()

    def sweep_lights():
        """All Hercules LEDs off, straight to the port (no queue, no feedback logic)."""
        with lights_lock:
            output_port = led_state.get("output")
            if output_port is None or lights_swept.is_set():
                return
            lights_swept.set()
            for packet in lights_off_packets():
                try:
                    output_port.send(packet)
                except OSError:
                    break

    def lights_off_on_close():
        # The queue worker drops everything from now on, so nothing lights up after the sweep.
        closing_lights.set()
        sweep_lights()

    try:
        with ExitStack() as stack:
            close_request = stack.enter_context(console_close_guard(lights_off_on_close))
            if args.fenster:
                from .console_exit import CTRL_CLOSE_EVENT
                from .window_link import WindowLink

                # The window's STOP line, or its pipe closing (crashed window), ends the bridge like Ctrl+C.
                link = WindowLink(lambda: close_request.handle(CTRL_CLOSE_EVENT))
                link.start()
                stack.callback(link.close)
            from .windows_timing import fine_sleep

            stack.enter_context(fine_sleep())
            if args.latency_log:
                try:
                    from .log_cleanup import cleanup_logs, cleanup_temp

                    cleanup_temp()

                    count, size = cleanup_logs(Path(args.latency_log).resolve().parent)
                    if count:
                        print(t("br.logs_cleaned", count=count, size=size / 1e6), flush=True)
                except Exception:
                    pass   # tidying up must never stop the start
            if args.latency_log:
                try:
                    latency = stack.enter_context(LatencyLog(args.latency_log, timestamped=True))
                except OSError as error:
                    if args.jog_app_probe or args.probe_audio is not None or args.sx_raw_jog:
                        raise                          # a measurement without its log is worth nothing
                    print(t("br.log.off", error=describe(error)), flush=True)      # playing goes on without a log
                    args.latency_log = None
            if latency is not None:
                args.latency_log = latency.path
                latency.mark("settings", detail=(
                    f"bend={translator.jog_gain:g} scratch={translator.scratch_gain:g} "
                    f"search={translator.search_gain:g} accel={translator.jog_accel:g} "
                    f"profile={args.ddj_sx_bend} age_ms={args.jog_age_ms:g} queue={args.jog_queue} "
                    f"vinyl={args.vinyl} vinyl_sync={args.ddj_sx_vinyl_sync} touch={args.touch} "
                    f"follow_vinyl={args.ddj_sx_follow_vinyl} search_target={args.search_target}"))
                if args.probe_context:
                    latency.mark("app_probe_context", detail=args.probe_context)
                if translator.native_motion is not None:
                    geometry = translator.native_motion.geometry
                    latency.mark("sx_geometry", detail=(f"rim={geometry.rim_ticks} surface={geometry.surface_ticks} "
                                                       f"target={geometry.target_ticks} cadence_ms={geometry.cadence_ms:g} "
                                                       f"fast_rim_degrees={geometry.fast_rim_degrees}"))
                    if args.sx_rim_bend_cc26 or geometry.platter_search_degrees is not None:
                        latency.mark("sx_final_candidates", detail=(
                            f"rim_cc26={args.sx_rim_bend_cc26} "
                            f"platter_search_degrees={geometry.platter_search_degrees}"))
                if args.sx_raw_jog:
                    latency.mark("sx_raw_jog_enabled")
            handle = stack.enter_context(midi.input(source, touch=args.touch, jog_limit=args.jog_queue,
                                                    jog_40_is_motion=translator.native_motion is not None,
                                                    acknowledged_vinyl=translator.native_motion is not None,
                                                    observe_input=observe_jog_input if args.sx_raw_jog else None))
            if latency is not None:
                latency.mark("midi_start", timestamp=handle.started_at)
            if led_port is not None:
                led_output = stack.enter_context(LedPort(midi.output, led_port))
                led_state["output"] = led_output
                stack.callback(led_state.pop, "output", None)
                # Runs after the LED worker has ended: the last word on the Hercules lights.
                stack.callback(sweep_lights)

                def send_led(message):
                    if closing_lights.is_set():
                        return
                    led_output.send(message)
                    if latency is not None:
                        latency.mark("hercules_led", output=message, external=True)

                def led_error(error):
                    handle.error = error

                queue_led = stack.enter_context(led_sender(send_led, led_error))
                def clear_deck_numbers():
                    for channel in (0x91, 0x92):
                        enqueue_led((channel, 0x30, 0))

                stack.callback(clear_deck_numbers)
                if mixer_cues is not None or args.pad_metadata_colors:
                    stack.callback(reset_mixer_feedback)
                if args.effects_mapping:
                    enqueue_led(browser.blue)

                    def clear_accessory_lights():
                        extra = beat_feedback.clear() if beat_feedback is not None else ()
                        for led in (*extra, browser.off):
                            enqueue_led(led)

                    stack.callback(clear_accessory_lights)
                    if beat_wanted:
                        from .beat_feedback import BeatFeedback, BeatGuide, BeatRing, DeckNumbers
                        from .beat_source import BeatSource
                        from .memory_sample import MemorySampler

                        def report_beat_source(message):
                            print(t("br.beat.source", message=message), flush=True)
                            if latency is not None:
                                latency.mark("beat_source", detail=message, external=True)

                        def queue_beat_led(led):
                            queue_led(led)

                        beat_feedback = BeatFeedback(
                            stack.enter_context(BeatSource(
                                report=report_beat_source, sampler=None if latency is None else MemorySampler(
                                    lambda text: latency.mark("memory_sample", detail=text, external=True)))), master_flags,
                            queue_beat_led,
                            ring=BeatRing(args.browser_ring_midi) if args.browser_ring_beat else None,
                            guide=BeatGuide() if args.beatmatch_guide else None,
                            offset_s=args.beat_offset_ms / 1000,
                            suppressed=lambda: browser.deadline is not None, numbers=DeckNumbers(lambda deck: handle.events.touched[deck]),
                            report=(lambda text: latency.mark("guide_diag", detail=text, external=True))
                            if latency is not None else None,
                            problem=lambda text: print(t("br.lamps.problem", error=text), flush=True))
                        if feedback is not None:
                            feedback.on_air_sink = beat_feedback.numbers.set_on_air
                        beat_stop = Event()
                        beat_thread = Thread(target=beat_feedback.run, args=(beat_stop,), name="Beat feedback")
                        beat_thread.start()

                        def stop_beat_feedback():
                            beat_stop.set()
                            beat_thread.join()

                        stack.callback(stop_beat_feedback)
            if args.ddj_sx_jog_test:
                from .virtualmidi import VirtualMidiDevice

                jog_output = stack.enter_context(VirtualMidiDevice(
                    DDJ_SX_PORT, observe_feedback
                    if args.trace or args.latency_log or args.ddj_sx_follow_vinyl or feedback else None))
                ports = [DDJ_SX_PORT]
                output = stack.enter_context(VirtualMidiDevice(target.name, observe_hercules))      # Tempo and Vinyl
                ports.append(target.name)
                quantize_output = output if args.deck_mapping else None
                mixer_utility_output = output if args.mixer_utility else None
                if pads is not None:
                    from .page_file import PageFile

                    pads.page_file = PageFile()
                    pads.page_file.start()
                    stack.callback(pads.page_file.close)
                wait_for_rekordbox_ports(*ports)
                if mixer_cues is not None or args.pad_metadata_colors or sync is not None:
                    from .environment import watch_rekordbox_session

                    def rekordbox_restarted():
                        if pads is not None:
                            pads.forget_pages()
                            with pad_lock:
                                direct_lights.show(pads.assignment)      # every pair is back on page 1
                            for deck in (0, 1):
                                show_hot_cues(deck)
                        if mixer_cues is not None or args.pad_metadata_colors:
                            reset_mixer_feedback()
                        if sync is not None:
                            sync.arm()     # one more transfer once the new Rekordbox answers

                    stopped = Event()
                    watcher = Thread(target=watch_rekordbox_session, args=(stopped, rekordbox_restarted),
                                     name="Rekordbox feedback session")
                    watcher.start()

                    def stop_watcher():
                        stopped.set()
                        watcher.join()

                    stack.callback(stop_watcher)
                if args.pad_metadata_colors:
                    from .pad_metadata import keep_watching, watch_metadata

                    metadata_stop = Event()

                    def generations():
                        with pad_lock:
                            return tuple(pad_feedback.track_generation)

                    def apply_metadata(deck, bank, colors, generation, revisions=None):
                        with pad_lock:
                            if generation is not None and generation != pad_feedback.track_generation[deck]:
                                return
                            if bank == STORED_BANK:
                                show_cues_2(cues_2.set_stored(deck, colors, revisions))
                                return
                            for led in pad_feedback.set_metadata_colors(deck, bank, colors, revisions):
                                if latency is not None:
                                    latency.mark("pad_metadata_led", output=led, external=True)
                                enqueue_led(led)

                    def report_metadata(error):
                        if latency is not None:
                            latency.mark("pad_metadata_unavailable", detail=error, external=True)

                    def sampler_page():
                        """Pages the bridge turned so far: SamplerBankGuess adds them to the bank of the file."""
                        return pads.turned.get(SAMPLER_FUNCTION_INDEX, 0) if pads is not None else None

                    def metadata_problem(error):
                        print(t("br.colors.problem", error=error), flush=True)

                    metadata_thread = Thread(target=keep_watching, args=(watch_metadata, metadata_stop, metadata_problem,
                                             metadata_stop, generations,
                                             apply_metadata, report_metadata, args.pad_cue_profile,
                                             sampler_page, sampler_turned),
                                             name="Rekordbox pad metadata")
                    metadata_thread.start()

                    def stop_metadata():
                        metadata_stop.set()
                        metadata_thread.join()

                    stack.callback(stop_metadata)
                if latency is not None:
                    latency.mark("ports_ready", detail="|".join(ports))
                print(t("br.ports.ready", name=target.name), flush=True)
                print(t("br.ports.sx_ready", name=DDJ_SX_PORT), flush=True)
                print(f"Jog -> {DDJ_SX_PORT} (teVirtualMIDI) | Pitch Bend {args.ddj_sx_bend}")
                if led_port is not None:
                    print(f"Transport and browser -> {DDJ_SX_PORT} | LEDs -> {led_port.name}")
                if args.jog_sampling != "direct":
                    spacing = (f"{args.jog_cadence_ms:g} ms" if args.jog_sampling == "cadence"
                               else str(args.jog_every))
                    print(f"Jog sampling: {args.jog_sampling}/{spacing} "
                          f"({', '.join(args.jog_sampling_modes)})")
                if args.search_cadence_ms is not None:
                    print(f"SHIFT search: minimum interval {args.search_cadence_ms:g} ms")
                if args.ddj_sx_probe_tempo:
                    print(f"Receive test: tempo deck 1 -> {DDJ_SX_PORT} | "
                          f"Tempo deck 2 and vinyl -> {target.name}")
            print(t("br.rb.installed", version=installed if installed else t("br.rb.not_found")))
            print(t("br.running", source=source.name, target=target.name, vinyl=args.vinyl))

            if ui_profile is not None:
                def observe_ui(stage, detail):
                    if latency is not None:
                        latency.mark(stage, detail=detail, external=True)

                deck_ui = stack.enter_context(DeckUi(ui_profile, enqueue_led, observe_ui, controls=False,
                                                    colors=args.pad_mapping).active())

            def send(message, *, native=False):
                if (mixer_utility_output is not None and message[0] == SOFTWARE_MASTER[0]
                        and message[1] in (SOFTWARE_MASTER[1], SOFTWARE_MASTER[1] + 0x20)):
                    if latency is not None:
                        latency.mark("master_level_begin", output=message)
                    mixer_utility_output.send(message)
                    if latency is not None:
                        latency.mark("master_level_end", output=message)
                    return
                jog = jog_output is not None and (native or uses_ddj_sx_port(message, args.ddj_sx_probe_tempo))
                if native and message[0] in DIRECT_STATUS:
                    # Pad group of the own Rekordbox profile (pad_direct.py): only the Hercules port carries it.
                    if latency is not None:
                        latency.mark("direct_tx", output=message, detail=f"to={target.name}", external=True)
                    if quantize_output is not None:
                        quantize_output.send(message)
                        if args.trace:
                            print(f"[{target.name}] " + format_midi(message))
                    return
                quantize = quantize_output is not None and native and quantize_address(*message[:2])
                transport = "quantize" if quantize else "sdk" if jog else "winmm"
                if quantize:
                    message = (message[0], DECK_MIDI_QUANTIZE_NOTE, message[2])
                if latency is not None:
                    latency.mark(f"{transport}_begin", output=message)
                if browser is not None and message[0] == 0x96 and message[1] in (0x46, 0x47) and message[2]:
                    with browser_lock:
                        browser.request(message[1] - 0x46, perf_counter())
                (quantize_output if quantize else jog_output if jog else output).send(message)
                if latency is not None:
                    latency.mark(f"{transport}_end", output=message)
                if args.trace:
                    port = DDJ_SX_PORT if jog and not quantize else target.name
                    prefix = f"[{port}] " if jog_output else ""
                    print(prefix + format_midi(message))

            def send_controls(message):
                if sync is not None and sync.swallow(message, perf_counter()):
                    return True        # answer to the state query that is no knob or fader: do nothing
                return translate_controls(message)

            def translate_controls(message):
                if args.effects_mapping and message[:2] == GUIDE_SWITCH and message[2] in (0, 0x7F):
                    # The device shows/hides the guide lamps itself; the button triggers nothing else.
                    if beat_feedback is not None:
                        beat_feedback.guide_button()   # press and release: send all guide LEDs again
                    return True
                packets = pads.translate(message) if pads is not None else None
                if packets is None:
                    packets = commands.translate(message)
                if packets is None and args.effects_mapping:
                    packets = mixer.translate_effect(message, perf_counter())
                if packets is None and args.mixer_mapping:
                    packets = mixer.translate(message, perf_counter())
                if packets is None:
                    return False
                for packet in packets:
                    send(packet, native=True)
                return True

            def resend_known_positions():
                return resend_known(mixer, translator, send, args.crossfader_start == "on")

            def replay_control(message):
                """A knob or fader message once more: the user's position after an answer that came too late."""
                if not translate_controls(message):
                    for packet in translator.feed(message, perf_counter()):
                        send(packet)

            def report_sync(answered, resent, moved=None):
                if moved is not None:
                    text = (t("br.sync.back", answered=answered, resent=resent, moved=moved) if answered
                            else t("br.sync.back_silent", resent=resent))
                elif answered:
                    text = t("br.sync.answered", answered=answered, resent=resent)
                else:
                    text = t("br.sync.silent", resent=resent)
                print(text)
                if latency is not None:
                    latency.mark("control_sync", detail=text, external=True)

            def present():
                return all(any(port.name.casefold() == name.casefold() for port in midi.ports(direction))
                           for direction, name in (("In", source.name), ("Out", led_port.name)))

            def hercules_lost(reason):
                """Close the device, let go of everything it held, keep the virtual ports."""
                handle.close()
                led_output.close()
                handle.events.forget_device()
                if sync is not None:
                    sync.lost()
                releases = [(packet, False) for packet in translator.device_lost()]
                if commands is not None:
                    releases += [(packet, True) for packet in commands.release()]
                    commands.shift[:] = [False, False]
                if pads is not None:
                    releases += [(packet, True) for packet in pads.release()]
                    if lower_effects is not None:
                        with pad_lock:
                            for led in lower_effects.clear():
                                enqueue_led(led)
                for packet, native in releases:
                    send(packet, native=native)
                print(t("br.hercules.lost", reason=reason), flush=True)
                if latency is not None:
                    latency.mark("hercules_lost", detail=reason, external=True)
                if link is not None:
                    link.event("GETRENNT")

            def hercules_connect():
                port = choose(midi.ports("In"), source.name, "Hardware input")
                lamps = choose(midi.ports("Out"), led_port.name, "Hercules LED output")
                led_output.open(lamps)
                try:
                    handle.reopen(port)
                except OSError:
                    led_output.close()
                    raise
                if sync is not None:
                    sync.reconnected(perf_counter())
                print(t("br.hercules.back"), flush=True)
                if latency is not None:
                    latency.mark("hercules_back", external=True)
                if link is not None:
                    link.event("VERBUNDEN")

            def relight_hercules():
                for packet in led_output.lamps():
                    queue_led(packet)

            wind_log = (WindLog(translator, beat_feedback.source, latency)
                        if args.wind_position and latency is not None and beat_feedback is not None else None)

            def flush_mixer(now):
                if sync is not None:
                    sync.poll(now, resend_known_positions, enqueue_led, report_sync, replay_control)
                deadline = flush_mixer_core(now)
                wake = sync.deadline() if sync is not None else None
                return deadline if wake is None else wake if deadline is None else min(deadline, wake)

            def flush_mixer_core(now):
                nonlocal mixer_started
                if live_settings is not None:
                    live_settings.poll()
                if wind_log is not None:
                    wind_log.sample(now)
                if not mixer_started and mixer_ready.is_set():
                    mixer_started = True
                    if sync is None:      # with the sync the assignment goes out once per Rekordbox start
                        if latency is not None:
                            latency.mark("crossfader_start")
                        for packet in mixer.initialize_crossfader(args.crossfader_start == "on"):
                            send(packet, native=True)
                deadline = mixer.deadline
                if deadline is not None and deadline <= now:
                    for packet in mixer.flush(now):
                        send(packet, native=True)
                    deadline = mixer.deadline
                if pads is not None:
                    for packet in pads.poll(now):           # the delayed packets of a page row
                        send(packet, native=True)
                    page_deadline = pads.next_deadline(now)
                    if page_deadline is not None:
                        deadline = page_deadline if deadline is None else min(deadline, page_deadline)
                if mixer_cues is not None and pad_feedback is not None:
                    # Hot Cue pads whose real color did not follow the "occupied" report.
                    with pad_lock:
                        for led in pad_feedback.poll(now):
                            enqueue_led(led)
                        pad_deadline = pad_feedback.next_deadline()
                        if cues_2.feedback.cue_wait:
                            show_cues_2(cues_2.poll(now))
                            due = [when for when in (pad_deadline, cues_2.next_deadline()) if when is not None]
                            pad_deadline = min(due, default=None)
                    if pad_deadline is not None:
                        deadline = pad_deadline if deadline is None else min(deadline, pad_deadline)
                if browser is not None:
                    with browser_lock:
                        if (led := browser.flush(now)) is not None and not args.browser_ring_beat:
                            enqueue_led(led)
                        if browser.deadline is not None:
                            return min(deadline, browser.deadline) if deadline is not None else browser.deadline
                return deadline

            if pads is not None or translator.native_motion is not None:
                from .live_settings import LiveSettings
                from .settings import settings_path

                native_motion = translator.native_motion

                def report_settings(text):
                    print(text, flush=True)
                    if latency is not None:
                        latency.mark("settings_applied", detail=text, external=True)

                live_settings = LiveSettings(
                    args.settings_file or settings_path(), pads, pad_layout, relight_pads,
                    jog_active_at=(lambda: native_motion.active_at) if native_motion is not None
                    else (lambda: None), report=report_settings,
                    set_search=native_motion.set_search_percent if native_motion is not None else None,
                    set_bend=native_motion.set_bend_percent if native_motion is not None else None)
                live_settings.start()
                stack.callback(live_settings.close)
                if pads is not None:
                    direct_lights.show(pads.assignment)
            if pads is not None:
                from .mapping_check import direct_groups_notice, direct_profile_complete

                if (any(function in DIRECT_BY_FUNCTION for function in pads.assignment.device_bank_function)
                        and direct_profile_complete() is False):
                    print(direct_groups_notice(), flush=True)
                    if link is not None:
                        link.event("PROFIL")
            if link is not None:
                link.event("BEREIT")
            controls = send_controls if commands is not None else None
            control_timer = flush_mixer if mixer is not None else None
            if led_port is not None and args.ddj_sx_jog_test:
                def keepalive():
                    if not closing_lights.is_set():
                        led_output.keepalive()

                watch = stack.enter_context(HardwareWatch(present, keepalive))
                reconnector = Reconnector(
                    watch, lost=lambda: "the connection broke" if led_output.broken or handle.lost else None,
                    disconnect=hercules_lost, connect=hercules_connect, relight=relight_hercules,
                    report=lambda text: print(t("br.hercules.retry", error=text), flush=True))
                handle.recoverable = True
                flush_controls = control_timer

                def control_timer(now):
                    reconnector.step(now)
                    return flush_controls(now) if flush_controls is not None else None
            try:
                if args.jog_app_probe:
                    if args.probe_suite == "mixer-values":
                        from .mixer_value_probe import run

                        input("Open Rekordbox, pause the test deck and press Enter. ")
                        with ExitStack() as probe:
                            sample = None
                            if args.probe_mixer_state:
                                from .runtime_memory import WindowsProcess
                                from .runtime_mixer import capture_checkpoint, locate_mixer

                                process = probe.enter_context(WindowsProcess())
                                mixer_sources = locate_mixer(process)

                                def sample(detail):
                                    capture_checkpoint(process, mixer_sources, latency, detail)

                            run(send, latency, control=args.probe_mixer_control, deck=args.probe_mixer_deck,
                                format_name=args.probe_mixer_format, hold=args.probe_mixer_hold, sample=sample)
                    elif args.probe_suite == "sx-search-conditions":
                        from .sx_search_conditions import run_conditions

                        run_conditions(lambda message: send(message, native=True), latency,
                                       args.probe_audio, deck=args.probe_search_deck,
                                       fine=args.probe_beat_jump_fine, line_input=args.probe_line_input)
                    elif args.probe_suite == "sx-final":
                        from .sx_final_probe import run_final

                        run_final(send, latency, args.probe_audio, line_input=args.probe_line_input)
                    else:
                        from .app_probe import run, run_with_audio

                        input("Play the test track in Rekordbox on deck 1 with vinyl ON. Enter starts the measurement. ")
                        if args.probe_audio is not None:
                            run_with_audio(send, latency, args.probe_audio, line_input=args.probe_line_input,
                                           suite=args.probe_suite, repeats=args.probe_repeats)
                        else:
                            run(send, latency, suite=args.probe_suite, repeats=args.probe_repeats)
                elif translator.native_motion is not None:
                    from .windows_timing import WindowsTimer

                    with ExitStack() as session:
                        end = None
                        if args.probe_audio is not None:
                            from .app_probe import capture_audio

                            if args.probe_audio.with_suffix(".load-audit.csv").exists():
                                raise ValueError("Choose a new file name for the load/jog analysis.")
                            input("Open Rekordbox. Enter starts the audio recording before loading. ")
                            session.enter_context(capture_audio(args.probe_audio, args.seconds,
                                                                line_input=args.probe_line_input))
                            started = perf_counter()
                            latency.mark("sx_audio_start", timestamp=started)
                            end = started + args.seconds
                        timer = session.enter_context(WindowsTimer(with_input=True))
                        handle.events.set_waker(timer.signal)
                        try:
                            live(handle, translator, send, end, jog_max_age=args.jog_age_ms / 1000,
                                 latency=latency, wake=timer.wait, controls=controls, control_timer=control_timer)
                        finally:
                            handle.events.set_waker(None)
                else:
                    live(handle, translator, send, jog_max_age=args.jog_age_ms / 1000,
                         latency=latency, controls=controls, control_timer=control_timer)
            finally:
                active_error = sys.exc_info()[1]
                if latency is not None:
                    drops = ", ".join(f"{key}={value}" for key, value in handle.events.drops.copy().items())
                    latency.mark("queue_summary", detail=f"peak={handle.events.peak}; "
                                 f"winmm_moredata={handle.more_data}; {drops}")
                    if translator.native_motion is not None:
                        latency.mark("sx_discarded_units",
                                     detail=str(dict(translator.native_motion.discarded())))
                        latency.mark("sx_vinyl_timeouts",
                                     detail=" ".join(f"deck{channel + 1}={deck.vinyl_timeouts}"
                                                     for channel, deck in enumerate(translator.decks)))
                for outgoing in translator.release():
                    try:
                        send(outgoing)
                    except OSError as cleanup_error:
                        if active_error is None:
                            raise
                        print(f"Touch release: {describe(cleanup_error)}", file=sys.stderr)
                if commands is not None:
                    releases = commands.release()
                    if pads is not None:
                        releases.extend(pads.release())
                    for outgoing in releases:
                        try:
                            send(outgoing, native=True)
                        except OSError as cleanup_error:
                            if active_error is None:
                                raise
                            print(f"Button release: {describe(cleanup_error)}", file=sys.stderr)
    finally:
        if handle is not None and (args.trace or args.latency_log or handle.events.drops):
            drops = ", ".join(f"{key}={value}" for key, value in sorted(handle.events.drops.items()))
            print(f"MIDI input queue | peak {handle.events.peak} | WinMM MOREDATA "
                  f"{handle.more_data} | {drops or 'no jog losses'}")
        if jog_output is not None and (args.trace or args.latency_log):
            print(f"SDK TX TRUE: {jog_output.sent} | Rekordbox MIDI OUT: {feedback_packets}")
            if play_feedback:
                summary = ", ".join(f"{key.hex().upper()}={n}" for key, n in sorted(play_feedback.items()))
                print(f"Play/Pause LED packets | {summary}")
            if vinyl_feedback:
                summary = ", ".join(f"{key.hex().upper()}={value:02X}"
                                    for key, value in sorted(vinyl_feedback.items()))
                print(f"Last vinyl LED value | {summary}")
    if args.probe_audio is not None:
        if args.jog_app_probe:
            if args.probe_suite == "sx-search-conditions":
                from .sx_search_conditions import report_conditions

                report_conditions(args.probe_audio, args.latency_log, deck=args.probe_search_deck)
            elif args.probe_suite == "sx-final":
                from .sx_final_probe import report_final

                report_final(args.probe_audio, args.latency_log)
            else:
                from .app_probe import report_audio

                report_audio(args.probe_audio, args.latency_log)
        else:
            from .sx_load_audit import write_audit

            report = args.probe_audio.with_suffix(".load-audit.csv")
            with StringIO() as stream:
                write_audit(args.latency_log, stream, wav=args.probe_audio)
                with report.open("x", encoding="utf-8", newline="") as target:
                    target.write(stream.getvalue())
            print(f"Load/jog analysis: {report}")


@contextmanager
def bridge_instance(args):
    """Only one live bridge at a time (window or batch file)."""
    if not args.ddj_sx_jog_test or args.check or args.list or args.capture:
        yield
        return
    from .single_instance import BRIDGE_MUTEX, single_instance

    with single_instance(BRIDGE_MUTEX) as first:
        if not first:
            raise ValueError(t("br.err.already_running"))
        yield


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Inpulse 500 Bridge Rekordbox")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="show software and MIDI ports")
    modes.add_argument("--list", action="store_true", help="show MIDI ports")
    modes.add_argument("--capture", type=Path, help="record raw MIDI input as CSV")
    modes.add_argument("--replay", type=Path, help="simulate a MIDI CSV without open ports")
    parser.add_argument("--input", help="exact name of the hardware input")
    parser.add_argument("--output", default=OUTPUT_NAME, help="MIDI output of --probe-mixer-screen")
    parser.add_argument("--hercules-port", nargs="?", const=HERCULES_PORT, default=None, metavar="NAME",
                        help="name of the virtual port (teVirtualMIDI) for tempo, vinyl, master, quantize, "
                             f"load indicator, On Air and pad colors (default: {HERCULES_PORT})")
    parser.add_argument("--seconds", type=duration, default=45, help="recording time (default: 45)")
    parser.add_argument("--capture-clock", type=Path, help="QPC zero mark of a raw MIDI recording as JSON")
    parser.add_argument("--touch", choices=("note", "cc"), default="note")
    parser.add_argument("--vinyl", choices=("on", "off"), default="on",
                        help="start state matching the vinyl setting in Rekordbox")
    parser.add_argument("--jog-gain", type=gain, help="common jog gain for earlier calls")
    parser.add_argument("--bend-gain", type=gain, help="sensitivity for plain pitch bend only")
    parser.add_argument("--scratch-gain", type=gain, help="sensitivity for scratch")
    parser.add_argument("--search-gain", type=gain, help="sensitivity with SHIFT")
    parser.add_argument("--jog-accel", type=float,
                        help="optional tick acceleration for bend and search (0 to 2)")
    parser.add_argument("--jog-age-ms", type=float,
                        help="maximum jog age in ms (DDJ-SX: 8, neutral: 20)")
    parser.add_argument("--jog-queue", type=int,
                        help="maximum jog queue per deck (DDJ-SX: 6, neutral: 16)")
    parser.add_argument("--jog-sampling", choices=("direct", "legacy", "aggregate", "cadence"),
                        help="direct, fixed steps, grouping or minimum interval")
    parser.add_argument("--jog-every", type=int, choices=range(1, 5),
                        help="pulse step (legacy: 4, aggregate: 2)")
    parser.add_argument("--jog-sampling-modes", nargs="+", choices=JOG_MODES,
                        help="limit the comparison to bend, scratch and/or search (default: all)")
    parser.add_argument("--jog-cadence-ms", type=float,
                        help="minimum interval in cadence mode in ms (1-13, default 3)")
    parser.add_argument("--search-accel", type=float,
                        help="acceleration for SHIFT search only (0-2, default as --jog-accel)")
    parser.add_argument("--search-cadence-ms", type=float,
                        help="minimum interval for SHIFT search only (DDJ-SX, 1-13 ms)")
    parser.add_argument("--search-target", choices=("native", "platter", "wheel"), default="native",
                        help="native split, or SHIFT on CC 1F / CC 26")
    parser.add_argument("--shift-vinyl-off", choices=("search", "bend"), default="search",
                        help="with vinyl OFF and SHIFT optionally use accelerated bend")
    parser.add_argument("--shift-bend-gain", type=gain, default=8,
                        help="bend with SHIFT and vinyl OFF in the comparison profile (default 8)")
    parser.add_argument("--latency-log", type=Path, help="name prefix for the MIDI CSV with UTC timestamp")
    parser.add_argument("--wind-position", action="store_true",
                        help="diagnosis: also log the playback position while winding with SHIFT (needs --latency-log)")
    parser.add_argument("--jog-app-probe", action="store_true",
                        help="send five fixed SHIFT profiles to a running Rekordbox test track")
    parser.add_argument("--probe-suite", choices=("shift", "full", "native-search", "search-grid",
                                                  "audio-latency", "sx-final", "sx-search-conditions",
                                                  "mixer-values"),
                        default="shift",
                        help="SHIFT, jog/touch, search or audio comparison")
    parser.add_argument("--probe-mixer-control", choices=PROBE_CONTROLS, default="high")
    parser.add_argument("--probe-mixer-deck", type=int, choices=(1, 2), default=1)
    parser.add_argument("--probe-mixer-format", choices=PROBE_FORMATS, default="native-14")
    parser.add_argument("--probe-mixer-hold", type=duration, default=1.)
    parser.add_argument("--probe-mixer-screen", type=Path,
                        help="calibrated JSON image profile for the control position measurement")
    parser.add_argument("--probe-mixer-state", action="store_true",
                        help="read the mixer engine at the measurement points")
    parser.add_argument("--probe-search-deck", type=int, choices=(1, 2), default=1,
                        help="deck for the controlled BPM/quantize comparison (default 1)")
    parser.add_argument("--probe-beat-jump-fine", action="store_true",
                        help="also measure the Beat Jump pads in the first comparison run")
    parser.add_argument("--probe-repeats", type=int, choices=(1, 2), default=2,
                        help="repeats in the full test (default 2)")
    parser.add_argument("--probe-context", help="measurement conditions such as BPM, quantize, audio driver and buffer")
    parser.add_argument("--probe-audio", type=Path,
                        help="record WASAPI audio and positions in the app test or SX live test")
    parser.add_argument("--probe-line-input", action="store_true",
                        help="stereo capture device instead of WASAPI playback loopback")
    parser.add_argument("--invert-jog", action="store_true")
    parser.add_argument("--shift-search", action="store_true", help="experimental jog search")
    parser.add_argument("--ddj-sx-jog-test", action="store_true",
                        help="jog and touch over a DDJ-SX port of its own, one per direction")
    parser.add_argument("--controller-mapping", action="store_true",
                        help="transport, browser and Hercules LEDs through the native DDJ-SX mapping")
    parser.add_argument("--mixer-mapping", action="store_true",
                        help="extend the controller mapping with the internal Rekordbox mixer")
    parser.add_argument("--mixer-utility", action="store_true",
                        help="separate regular MIDI port for master level and On Air")
    parser.add_argument("--master-software", action="store_true",
                        help="also pass the master knob on to Rekordbox as MasterLevel "
                        "(only when the sound goes through the PC sound card; default: never send)")
    parser.add_argument("--mixer-cue-feedback", action="store_true",
                        help="hot cue colors through the optional feedback profile of the mixer port")
    parser.add_argument("--mixer-pad-feedback", action="store_true",
                        help="optional SX2 color feedback of all eight pad banks on the mixer port")
    parser.add_argument("--mixer-pad-color-map", type=Path,
                        help="additional measured RGB values for the optional pad color port (JSON)")
    parser.add_argument("--pad-metadata-colors", action="store_true",
                        help="use stored hot cue, pad FX and sampler colors as a MIDI fallback")
    parser.add_argument("--pad-cue-profile", choices=("cdj", "cold1", "cold2", "colorful"),
                        help="color profile for standard cues; otherwise the stored Rekordbox profile")
    parser.add_argument("--crossfader-start", choices=("on", "off"), default="on",
                        help="initial crossfader assignment without a hardware switch packet (default: on)")
    parser.add_argument("--deck-mapping", action="store_true",
                        help="enable slip, loop and quantize with the controller mapping")
    parser.add_argument("--deck-ui-profile", type=Path,
                        help="calibrated JSON profile for Q, MT and hot cue colors in the visible deck")
    parser.add_argument("--browser-ring-midi", choices=("mixxx", "hercules"), default="mixxx",
                        help="MIDI address variant of the browser light ring")
    parser.add_argument("--browser-ring-beat", action="store_true",
                        help="browser ring pulses with the master deck (beat 1 red, 2-4 blue); "
                             "reads a supported Rekordbox read-only (--browser-ring-midi hercules)")
    parser.add_argument("--beat-offset-ms", type=float, default=0.,
                        help="time offset of the ring pulses in ms (positive = later, default 0)")
    parser.add_argument("--beatmatch-guide", action="store_true",
                        help="Beatmatch Guide (tempo and beat arrows); the Guide button shows and hides it on the device")
    parser.add_argument("--knob-end-zone", type=int, choices=range(16), default=0, help=argparse.SUPPRESS)
    parser.add_argument("--fenster", action="store_true",
                        help="started by the window: event lines (@@) and STOP over stdin")
    parser.add_argument("--settings-file", type=Path,
                        help="settings file (default: %%LOCALAPPDATA%%\\RekordJog\\settings.json)")
    parser.add_argument("--pad-mapping", action="store_true",
                        help="enable the eight performance pad banks per deck")
    parser.add_argument("--effects-mapping", action="store_true",
                        help="enable effects, assistant, browser lighting and guide switch")
    parser.add_argument("--pad-color-map", type=Path,
                        help="optional measured mapping of MIDI color values to RGB as JSON")
    parser.add_argument("--controller-led-output", help="Hercules MIDI output when the port name differs")
    parser.add_argument("--ddj-sx-bend", choices=DDJ_SX_BEND, default="native",
                        help="pitch bend in the DDJ-SX test (native: rim 21/platter 23)")
    parser.add_argument("--ddj-sx-probe-tempo", action="store_true",
                        help="receive test: temporarily send tempo deck 1 to the DDJ-SX port")
    parser.add_argument("--ddj-sx-vinyl-sync", action="store_true",
                        help="test VinylState 3A through the DDJ-SX factory profile")
    parser.add_argument("--ddj-sx-follow-vinyl", action="store_true",
                        help="take over vinyl LED 0D as the Rekordbox state")
    parser.add_argument("--native-sx", action="store_true",
                        help="3 ms, fixed jog scaling and vinyl feedback for DDJ-SX")
    parser.add_argument("--sx-protocol", action="store_true",
                        help="DDJ-SX with exact angle accumulation and timer")
    parser.add_argument("--sx-raw-jog", action="store_true",
                        help="for diagnosis log the jog CCs before the input queue")
    parser.add_argument("--sx-rim-ticks", type=int, default=720,
                        help="measured rim pulses per turn (provisional 720)")
    parser.add_argument("--sx-surface-ticks", type=int, default=720,
                        help="measured platter pulses per turn (default 720)")
    parser.add_argument("--sx-target-ticks", type=int, default=2048,
                        help="DDJ-SX target resolution per turn (reference 2048)")
    parser.add_argument("--fast-rim-search", type=int, metavar="GRAD",
                        help="optionally one CC 1F search step per given rim movement with SHIFT")
    parser.add_argument("--sx-rim-bend-cc26", action="store_true",
                        help="comparison: normal outer rim over CC 26 instead of CC 21")
    parser.add_argument("--sx-platter-search-degrees", type=int, metavar="GRAD",
                        help="comparison: one CC 1F search step per platter angle with SHIFT")
    parser.add_argument("--no-tempo", action="store_true")
    parser.add_argument("--no-invert-tempo", action="store_true")
    parser.add_argument("--trace", action="store_true", help="show MIDI bytes in the terminal")
    args = parser.parse_args(argv)
    args.controller_mapping |= args.mixer_mapping or args.deck_mapping or args.pad_mapping or args.effects_mapping
    if (args.browser_ring_beat or args.beatmatch_guide) and not (args.effects_mapping and args.ddj_sx_jog_test):
        parser.error("--browser-ring-beat and --beatmatch-guide require --effects-mapping and --ddj-sx-jog-test.")
    if args.browser_ring_beat and args.browser_ring_midi != "hercules":
        parser.error("--browser-ring-beat requires --browser-ring-midi hercules.")
    if not -500 <= args.beat_offset_ms <= 500:
        parser.error("--beat-offset-ms must be between -500 and 500.")
    if args.master_software and not args.mixer_utility:
        parser.error("--master-software requires --mixer-utility.")
    if args.mixer_utility and not args.mixer_mapping:
        parser.error("--mixer-utility requires --mixer-mapping.")
    if (args.mixer_cue_feedback or args.mixer_pad_feedback) and not (
            args.mixer_utility and args.pad_mapping and args.deck_ui_profile is None):
        parser.error("Mixer color feedback requires --mixer-utility and --pad-mapping without a deck UI profile.")
    if args.mixer_cue_feedback and args.mixer_pad_feedback:
        parser.error("Use only one of the two optional mixer color profiles.")
    if args.mixer_pad_color_map and not args.mixer_pad_feedback:
        parser.error("--mixer-pad-color-map requires --mixer-pad-feedback.")
    if args.pad_metadata_colors and (not args.pad_mapping or args.deck_ui_profile or args.mixer_cue_feedback):
        parser.error("--pad-metadata-colors requires --pad-mapping without a deck UI or phase 16 color profile.")
    if args.pad_cue_profile and not args.pad_metadata_colors:
        parser.error("--pad-cue-profile requires --pad-metadata-colors.")
    if args.deck_ui_profile and not args.pad_mapping:
        parser.error("--deck-ui-profile requires --pad-mapping.")
    if args.pad_color_map and not args.pad_mapping:
        parser.error("--pad-color-map requires --pad-mapping.")
    if args.controller_mapping and (not args.ddj_sx_jog_test or args.jog_app_probe
                                    or args.capture or args.replay or args.check or args.list):
        parser.error("--controller-mapping requires a DDJ-SX live run.")
    if not (args.check or args.list or args.capture or args.replay):
        if not args.ddj_sx_jog_test:
            parser.error("The bridge needs --ddj-sx-jog-test (start it with the window or the start file).")
        args.hercules_port = args.hercules_port or HERCULES_PORT
    elif args.hercules_port and not args.ddj_sx_jog_test:
        parser.error("--hercules-port requires --ddj-sx-jog-test.")
    if args.hercules_port and args.hercules_port.casefold() in {
            name.casefold() for name in VIRTUAL_PORT_NAMES if name != HERCULES_PORT}:
        parser.error("--hercules-port must not carry the name of another port of this program.")
    if args.controller_led_output and not args.controller_mapping:
        parser.error("--controller-led-output requires --controller-mapping.")
    if (args.native_sx or args.sx_protocol or args.ddj_sx_follow_vinyl
            or args.search_target != "native") and not args.ddj_sx_jog_test:
        parser.error("--native-sx, vinyl feedback and alternative search targets require --ddj-sx-jog-test.")
    if args.fast_rim_search is not None and (not args.sx_protocol or not 1 <= args.fast_rim_search <= 180):
        parser.error("--fast-rim-search requires --sx-protocol and an angle between 1 and 180 degrees.")
    if args.sx_rim_bend_cc26 and not args.sx_protocol:
        parser.error("--sx-rim-bend-cc26 requires --sx-protocol.")
    if args.sx_platter_search_degrees is not None and (
            not args.sx_protocol or not 1 <= args.sx_platter_search_degrees <= 180
            or args.search_target == "wheel"):
        parser.error("--sx-platter-search-degrees requires --sx-protocol, CC 1F and 1 to 180 degrees.")
    if args.sx_protocol:
        if args.native_sx or args.jog_app_probe:
            parser.error("--sx-protocol is a mode of its own (live/replay).")
        gains = (args.jog_gain, args.bend_gain, args.scratch_gain, args.search_gain,
                 args.jog_every, args.search_cadence_ms)
        if (any(value is not None for value in gains) or args.jog_accel not in (0, None)
                or args.search_accel not in (0, None) or args.jog_sampling not in (None, "cadence")):
            parser.error("--sx-protocol uses angle resolutions and one fixed common send interval.")
        if not all(1 <= count <= 16384 for count in (args.sx_rim_ticks, args.sx_surface_ticks,
                                                     args.sx_target_ticks)):
            parser.error("The angle resolution must be between 1 and 16384.")
        args.jog_accel = 0
    if args.jog_sampling is None:
        args.jog_sampling = "cadence" if args.native_sx or args.sx_protocol else "direct"
    args.ddj_sx_follow_vinyl |= args.native_sx or args.sx_protocol
    if args.jog_cadence_ms is not None and (args.jog_sampling != "cadence"
                                           or not 1 <= args.jog_cadence_ms <= 13):
        parser.error("--jog-cadence-ms requires cadence and 1-13 ms.")
    if args.jog_every is not None and args.jog_sampling not in ("legacy", "aggregate"):
        parser.error("--jog-every requires legacy or aggregate.")
    if args.jog_sampling == "direct":
        if args.jog_sampling_modes is not None:
            parser.error("--jog-sampling-modes requires legacy, aggregate or cadence.")
    elif not args.ddj_sx_jog_test or args.check or args.list or args.capture:
        parser.error("--jog-sampling requires the DDJ-SX live test or replay.")
    args.jog_every = args.jog_every or {"legacy": 4, "aggregate": 2}.get(args.jog_sampling, 1)
    args.jog_cadence_ms = 3 if args.jog_cadence_ms is None else args.jog_cadence_ms
    args.jog_sampling_modes = args.jog_sampling_modes or JOG_MODES
    if args.jog_accel is None:
        args.jog_accel = 0.5 if args.ddj_sx_jog_test and args.jog_gain is None and not args.native_sx else 0
    if args.jog_age_ms is None:
        args.jog_age_ms = 8 if args.ddj_sx_jog_test else 20
    if args.jog_queue is None:
        args.jog_queue = 6 if args.ddj_sx_jog_test else 16
    if (args.ddj_sx_probe_tempo or args.ddj_sx_vinyl_sync) and not args.ddj_sx_jog_test:
        parser.error("The DDJ-SX diagnosis options require --ddj-sx-jog-test.")
    if args.shift_vinyl_off == "bend" and not args.ddj_sx_jog_test:
        parser.error("--shift-vinyl-off bend requires --ddj-sx-jog-test.")
    if args.search_cadence_ms is not None and (not args.ddj_sx_jog_test
                                             or not 1 <= args.search_cadence_ms <= 13):
        parser.error("--search-cadence-ms requires the DDJ-SX test and 1-13 ms.")
    if args.search_accel is not None and not 0 <= args.search_accel <= 2:
        parser.error("--search-accel: 0-2")
    if args.ddj_sx_probe_tempo and args.no_tempo:
        parser.error("--ddj-sx-probe-tempo requires enabled tempo faders.")
    if not 0 <= args.jog_accel <= 2 or not 2 <= args.jog_age_ms <= 250 or not 2 <= args.jog_queue <= 64:
        parser.error("--jog-accel: 0-2; --jog-age-ms: 2-250; --jog-queue: 2-64")
    if args.latency_log and (args.replay or args.capture or args.check or args.list):
        parser.error("--latency-log is meant for live operation of the bridge.")
    if args.sx_raw_jog and not (args.sx_protocol and args.latency_log):
        parser.error("--sx-raw-jog requires --sx-protocol and --latency-log.")
    if args.jog_app_probe and (not args.ddj_sx_jog_test or args.latency_log is None):
        parser.error("--jog-app-probe requires --ddj-sx-jog-test and --latency-log.")
    if args.probe_suite != "shift" and not args.jog_app_probe:
        parser.error("--probe-suite requires --jog-app-probe.")
    if args.probe_suite == "mixer-values":
        if args.probe_audio is not None:
            parser.error("mixer-values evaluates visible controls and uses no audio recording.")
        if args.probe_mixer_format == "native-center" and args.probe_mixer_control != "filter":
            parser.error("native-center applies only to --probe-mixer-control filter.")
        if args.probe_mixer_state and args.probe_mixer_screen is not None:
            parser.error("Choose exactly one source for the automatic mixer position measurement.")
    elif args.probe_mixer_screen is not None or args.probe_mixer_state:
        parser.error("The mixer position measurement requires --probe-suite mixer-values.")
    if args.probe_suite in ("sx-final", "sx-search-conditions") and args.probe_audio is None:
        parser.error(f"--probe-suite {args.probe_suite} requires --probe-audio.")
    if (args.probe_search_deck != 1 or args.probe_beat_jump_fine) and args.probe_suite != "sx-search-conditions":
        parser.error("The search test options require --probe-suite sx-search-conditions.")
    if args.probe_audio is not None and not (args.jog_app_probe or args.sx_protocol and args.latency_log):
        parser.error("--probe-audio requires --jog-app-probe or --sx-protocol with --latency-log.")
    if args.probe_line_input and args.probe_audio is None:
        parser.error("Line-in requires --probe-audio.")
    if args.probe_audio is not None and args.sx_protocol and args.seconds > 120:
        parser.error("The SX live audio recording is limited to 120 seconds.")
    if args.capture_clock and not args.capture:
        parser.error("--capture-clock requires --capture.")
    if args.knob_end_zone:
        print("The phase 7 end-zone correction is disabled. Control values are sent unchanged.",
              file=sys.stderr)
    native_gain = 2048 / JOG_TICKS_PER_REVOLUTION
    base_gain = args.jog_gain or (native_gain if args.native_sx else 4.0 if args.ddj_sx_jog_test else 1.0)
    bend_gain = args.bend_gain or base_gain
    scratch_gain = args.scratch_gain or args.jog_gain or (
        native_gain if args.native_sx else 2.85 if args.ddj_sx_jog_test else 1.0)
    search_gain = args.search_gain
    if search_gain is None:
        if args.native_sx:
            search_gain = base_gain
        else:
            search_gain = (24 if args.ddj_sx_jog_test and args.jog_gain is None
                           else base_gain * SHIFT_MULTIPLIER)
    geometry = SXGeometry(args.sx_rim_ticks, args.sx_surface_ticks, args.sx_target_ticks,
                          args.jog_cadence_ms, args.fast_rim_search,
                          args.sx_platter_search_degrees) if args.sx_protocol else None
    translator = Translator(vinyl=args.vinyl == "on", touch=args.touch, jog_gain=bend_gain,
                            invert_jog=args.invert_jog, search=args.shift_search,
                            tempo=not args.no_tempo, invert_tempo=not args.no_invert_tempo,
                            ddj_sx_jog=args.ddj_sx_jog_test, ddj_sx_bend=args.ddj_sx_bend,
                            ddj_sx_vinyl_sync=args.ddj_sx_vinyl_sync, scratch_gain=scratch_gain,
                            search_gain=search_gain, jog_accel=args.jog_accel,
                            jog_sampling=args.jog_sampling, jog_every=args.jog_every,
                            jog_sampling_modes=args.jog_sampling_modes, jog_max_age=args.jog_age_ms / 1000,
                            jog_cadence_ms=args.jog_cadence_ms, search_accel=args.search_accel,
                            search_cadence_ms=args.search_cadence_ms,
                            shift_vinyl_off_bend=args.shift_vinyl_off == "bend",
                            shift_bend_gain=args.shift_bend_gain, search_target=args.search_target,
                            sx_geometry=geometry, sx_rim_bend_cc26=args.sx_rim_bend_cc26)
    try:
        if args.replay:
            replay(args.replay, translator, args.output, args.ddj_sx_probe_tempo)
        elif sys.platform == "win32":
            from . import settings as settings_file

            set_language(choose(settings_file.load(args.settings_file or None)[0].language))
            with bridge_instance(args):
                run_windows(args, translator)
        else:
            raise ValueError(t("br.err.windows_only"))
    except KeyboardInterrupt:
        print("\n" + t("br.ended"))
    except (OSError, ValueError) as exc:
        from .virtualmidi import DriverMissing

        if isinstance(exc, DriverMissing):
            print(t("br.driver_missing", error=describe(exc)), file=sys.stderr)
        else:
            print(t("br.error", error=describe(exc)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
