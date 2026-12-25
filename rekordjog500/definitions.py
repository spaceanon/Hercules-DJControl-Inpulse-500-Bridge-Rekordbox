"""Inpulse 500 input and DDJ-SX preset target addresses."""

from enum import IntEnum

MidiMessage = tuple[int, int, int]
OUTPUT_NAME = "RekordJog Inpulse 500"
# One virtual port (teVirtualMIDI) for Tempo, Vinyl, Master, Quantize, loaded, On Air and pad colors.
# The real device is called "DJControl Inpulse 500" in Windows and must never be mixed up with it.
HERCULES_PORT = "Inpulse 500 Bridge Rekordbox"
VIRTUAL_PORT_NAMES = (OUTPUT_NAME, HERCULES_PORT, "RekordJog Mixer", "RekordJog Quantize", "PIONEER DDJ-SX")
DDJ_SX_PORT = "PIONEER DDJ-SX"
JOG_TICKS_PER_REVOLUTION = 720
SIGNED_JOG_CENTER = 0x40
SHIFT_MULTIPLIER = 4
DECK_CHANNELS = {1: (0, False), 2: (1, False), 4: (0, True), 5: (1, True)}


class HardwareNote(IntEnum):
    VINYL = 0x03
    SHIFT = 0x04
    JOG_TOUCH = 0x08


class HardwareCC(IntEnum):
    TEMPO_MSB = 0x08
    JOG_EDGE = 0x09
    JOG_TOP = 0x0A
    JOG_TOUCH = 0x0C
    TEMPO_LSB = 0x28


class TargetNote(IntEnum):
    VINYL = 0x17
    JOG_TOUCH = 0x36
    VINYL_STATE = 0x3A
    NEEDLE_TOUCH = 0x43
    JOG_TOUCH_SHIFT = 0x67


class TargetCC(IntEnum):
    TEMPO_MSB = 0x00
    NEEDLE_SEARCH = 0x03
    JOG_SEARCH = 0x1F
    TEMPO_LSB = 0x20
    WHEEL_BEND = 0x21
    JOG_SCRATCH = 0x22
    JOG_BEND = 0x23
    WHEEL_SEARCH = 0x26


JOG_ADDRESSES = {
    (0x90, TargetNote.JOG_TOUCH), (0x90, TargetNote.JOG_TOUCH_SHIFT),
    (0x90, TargetNote.VINYL_STATE),
    (0xB0, TargetCC.JOG_SCRATCH), (0xB0, TargetCC.JOG_BEND),
    (0xB0, TargetCC.WHEEL_BEND), (0xB0, TargetCC.JOG_SEARCH),
    (0xB0, TargetCC.WHEEL_SEARCH),
}


def is_jog_message(message: MidiMessage) -> bool:
    status, code, _ = message
    return (status & 0xF0, code) in JOG_ADDRESSES


def uses_ddj_sx_port(message: MidiMessage, probe_tempo: bool = False) -> bool:
    status, code, _ = message
    return is_jog_message(message) or (status & 0xF0, code) in (
        (0xB0, TargetCC.NEEDLE_SEARCH), (0x90, TargetNote.NEEDLE_TOUCH),
    ) or (
        probe_tempo and status == 0xB0 and code in (TargetCC.TEMPO_MSB, TargetCC.TEMPO_LSB))


# Subset of named Rekordbox functions for a regular MIDI Learn import.
# The deck cells use the channel nibble relative to the single base address.
TARGET_ROWS = (
    ("TempoSlider", "TempoSlider", "KnobSliderHiRes", TargetCC.TEMPO_MSB, 0xB0, "Fast"),
    ("Vinyl", "Vinyl", "Button", TargetNote.VINYL, 0x90, ""),
    ("JogTouch", "JogTouch", "JogTouch", TargetNote.JOG_TOUCH, 0x90, "RO"),
    ("JogScratch", "JogScratch", "JogRotate", TargetCC.JOG_SCRATCH, 0xB0, "RO"),
    ("JogPitchBend", "JogPitchBend", "JogRotate", TargetCC.JOG_BEND, 0xB0, "RO"),
    ("JogSearch", "JogSearch", "Difference", TargetCC.JOG_SEARCH, 0xB0, "RO"),
)

NOTICE_UNOFFICIAL = "Inoffizielles Projekt, nicht von Hercules oder AlphaTheta/Pioneer DJ und nicht mit ihnen verbunden."
NOTICE_UNOFFICIAL_EN = "Unofficial project, not made by or connected to Hercules or AlphaTheta/Pioneer DJ."

# Choices of the mixer measurement (mixer_value_probe.py); here, because the .exe does not contain the measuring tools.
PROBE_CONTROLS = {"low": 0x02, "mid": 0x03, "high": 0x04, "gain": 0x05, "filter": 0x01}
PROBE_FORMATS = ("native-14", "native-reversed", "native-msb", "native-center", "learn-14", "learn-7")
