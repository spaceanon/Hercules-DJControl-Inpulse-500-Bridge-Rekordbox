"""The real bridge (__main__.run_windows) against a simulated Hercules and simulated virtual ports.

Run by test_hotplug in a process of its own; prints one JSON line. No real MIDI port is opened and
Rekordbox is neither needed nor touched. Real: winmm.Input/Output, the queue, translator, LED worker,
watcher, reconnect. Simulated: the WinMM calls, teVirtualMIDI, the clock jump of a standby.
"""

import _thread
import contextlib
import io
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from rekordjog500 import __main__ as bridge
from rekordjog500 import environment, hotplug, mapping_check, virtualmidi, winmm

NAME = "DJControl Inpulse 500"


class Device:
    """The simulated Hercules behind the WinMM calls."""

    def __init__(self):
        self.plugged = True
        self.number = 0             # a replugged device may get another port number
        self.opened = []            # (operation, port number)
        self.lamps = []             # packets sent to the device
        self.input = None
        self.clock_offset = 0.


device = Device()


class FakeMidi(winmm.Midi):
    def __init__(self):
        self.handles = {}

    def ports(self, direction):
        others = [winmm.Port(0, "Other device")]
        return others + ([winmm.Port(1 + device.number, NAME)] if device.plugged else [])

    def check(self, operation, *args):
        if not device.plugged:
            raise OSError(f"{operation}: error 6 (MMSYSERR_NODRIVER)")
        if operation in ("midiInOpen", "midiOutOpen"):
            device.opened.append((operation, args[1]))
        if operation == "midiOutShortMsg":
            packed = args[1]
            device.lamps.append((packed & 255, packed >> 8 & 255, packed >> 16 & 255))

    def input(self, port, **options):
        device.input = winmm.Input(self, port, **{"touch": None, "jog_limit": 16, "jog_40_is_motion": False,
                                                  "acknowledged_vinyl": False, **options})
        return device.input


class FakeVirtual:
    made = {}

    def __init__(self, name, callback=None):
        self.name, self.callback, self.packets, self.open, self.sent = name, callback, [], False, 0

    def __enter__(self):
        self.open = True
        FakeVirtual.made[self.name] = self
        return self

    def __exit__(self, *_):
        self.open = False

    def send(self, message):
        self.sent += 1
        self.packets.append(tuple(message))


# The order in which the real device sent its positions 3.6 s after plugging in (log rekordjog-20261224-090202, 1446.3)
ANSWER = [(int(place[:2], 16), int(place[2:], 16)) for place in (
    "B000 B020 B003 B023 B004 B024 B100 B120 B200 B220 B105 B125 B205 B225 B108 B128 B208 B228 B104 B124 B102 B122 "
    "B202 B222 B204 B224 B101 B121 B203 B223 B201 B221 B103 B123 B006 B026 B009 B029 B008 B028 B005 B025 B007 B027 "
    "B00A B02A 9018 B00B").split()]


def press(status, code, value):
    """The device sends one message (as the WinMM callback gets it)."""
    device.input.receive(None, winmm.MIM_DATA, 0, status | code << 8 | value << 16, 0)


def until(condition, seconds=6.):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(.02)
    return False


result = {}


def story():
    try:
        sx = lambda: FakeVirtual.made["PIONEER DDJ-SX"]
        hercules = lambda: FakeVirtual.made["Inpulse 500 Bridge Rekordbox"]
        result["running"] = until(lambda: "Inpulse 500 Bridge Rekordbox" in FakeVirtual.made and device.input
                                  and device.input.opened and "Hercules watch" in
                                  [thread.name for thread in threading.enumerate()])
        time.sleep(.3)
        sx().callback(bytes((0x90, 0x0B, 0x7F)))              # Rekordbox: deck 1 plays
        result["lamp_before"] = until(lambda: (0x91, 0x07, 0x7F) in device.lamps)
        press(0x91, 0x08, 0x7F)                                # the platter of deck 1 is touched ...
        result["touch_on"] = until(lambda: (0x90, 0x36, 0x7F) in sx().packets)

        device.plugged = False                                  # ... and the cable comes out
        result["touch_released"] = until(lambda: (0x90, 0x36, 0) in sx().packets)
        time.sleep(.6)
        sx().callback(bytes((0x90, 0x58, 0x7F)))               # Rekordbox changes a lamp meanwhile (Sync)
        time.sleep(.6)
        result["ports_stay_open"] = sx().open and hercules().open
        result["no_output_while_gone"] = (0x91, 0x05, 0x7F) not in device.lamps

        device.number, device.lamps[:], device.opened[:] = 1, [], []
        device.plugged = True                                   # plugged in again, under a new number
        result["lamps_again"] = until(lambda: (0x91, 0x07, 0x7F) in device.lamps and (0x91, 0x05, 0x7F) in device.lamps)
        result["reopened_new_number"] = sorted(device.opened) == [("midiInOpen", 2), ("midiOutOpen", 2)]
        result["positions_asked"] = until(lambda: (0xB0, 0x7F, 0x7F) in device.lamps)
        before = len(sx().packets)
        last = lambda *place: next((p[2] for p in reversed(sx().packets[before:]) if p[:2] == place), None)
        for status, code, value in ((0xB1, 0x00, 0x50), (0xB0, 0x00, 0x60), (0xB1, 0x08, 0x70)):
            press(status, code, value)                          # the user moves a fader, the crossfader and the tempo
            press(status, code + 0x20, 0x00)
        result["fader_reaches_rekordbox"] = until(lambda: last(0xB0, 0x13) == 0x50, 1.)
        press(0x91, 0x07, 0x7F)                                 # PLAY works while the bridge waits for the answer
        press(0x91, 0x07, 0)
        result["keys_work_while_waiting"] = until(lambda: (0x90, 0x0B, 0x7F) in sx().packets[before:], 1.)
        time.sleep(1.5)
        tempo = [p for p in hercules().packets if p[:2] in ((0xB0, 0x00), (0xB0, 0x20))]
        for status, code in ANSWER:                             # the late answer, with other values
            press(status, code, 0x7F if status == 0x90 else 0 if code == 0x0B else 0x11)
        result["late_answer_arrives"] = until(lambda: last(0xB1, 0x13) == 0x11)
        time.sleep(.3)
        result["moved_controls_win"] = [last(0xB0, 0x13), last(0xB6, 0x1F)] == [0x50, 0x60]
        result["moved_tempo_wins"] = bool(tempo) and tempo == [p for p in hercules().packets
                                                               if p[:2] in ((0xB0, 0x00), (0xB0, 0x20))]
        press(0xB1, 0x00, 0x33)                                 # moved again afterwards
        press(0xB1, 0x20, 0x00)
        result["later_movement_counts"] = until(lambda: last(0xB0, 0x13) == 0x33, 1.)
        before = len(sx().packets)
        press(0x91, 0x07, 0x7F)                                 # PLAY works again
        press(0x91, 0x07, 0)
        result["keys_work_again"] = until(lambda: (0x90, 0x0B, 0x7F) in sx().packets[before:])

        opened = len(device.opened)
        device.clock_offset += 3600                             # the PC slept for an hour
        result["standby_reconnects"] = until(lambda: len(device.opened) >= opened + 2)
        result["ports_stay_open_after_standby"] = sx().open and hercules().open

        time.sleep(.3)
        device.plugged = False                                  # end while the device is gone
        time.sleep(1.2)
    finally:
        _thread.interrupt_main()


def main():
    folder = Path(tempfile.mkdtemp())
    watch = hotplug.HardwareWatch

    def sleepy_watch(present, keepalive):
        return watch(present, keepalive, wall=lambda: time.time() + device.clock_offset)

    def watch_session(stopped, _restarted):
        stopped.wait()

    arguments = ["--ddj-sx-jog-test", "--hercules-port", "--sx-protocol", "--mixer-mapping", "--mixer-utility",
                 "--deck-mapping", "--pad-mapping", "--effects-mapping", "--mixer-pad-feedback",
                 "--browser-ring-midi", "hercules", "--latency-log", str(folder / "log.csv"),
                 "--settings-file", str(folder / "settings.json")]
    out = io.StringIO()
    with patch.object(winmm, "Midi", FakeMidi), patch.object(virtualmidi, "VirtualMidiDevice", FakeVirtual), \
            patch.object(hotplug, "HardwareWatch", sleepy_watch), \
            patch.object(environment, "installations", lambda: []), \
            patch.object(environment, "rekordbox_running", lambda: False), \
            patch.object(environment, "wait_for_rekordbox_ports", lambda *_ports: None), \
            patch.object(environment, "watch_rekordbox_session", watch_session), \
            patch.object(mapping_check, "startup_notice", lambda: []), \
            patch.object(mapping_check, "direct_profile_complete", lambda: True), \
            patch.object(bridge, "bridge_instance", lambda _args: contextlib.nullcontext()):
        teller = threading.Thread(target=story, daemon=True)
        teller.start()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = bridge.main(arguments)
    result["exit_code"] = code
    result["output"] = out.getvalue()
    print(json.dumps(result))


if __name__ == "__main__":
    sys.exit(main())
