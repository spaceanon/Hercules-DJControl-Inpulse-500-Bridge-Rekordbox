"""The pad groups the eight mode places of the Inpulse 500 can carry.

The Inpulse 500 has four mode keys (HOT CUE, LOOP, SLICER, SAMPLER) and the same four with SHIFT:
eight places, the same on both decks. Each place carries one whole pad group (all eight pads of it),
never single pads. The groups are the eight pad banks of the DDJ-SX that the bridge speaks to
Rekordbox (`pad_mapping.BANKS`, factory profile `PIONEER DDJ-SX.midi.csv` of Rekordbox 7.2.14).
Other Rekordbox groups (Beat Loop, Keyboard, Key Shift, Stems, Memory Cue, Active Censor) are not part of that
profile; they go through the bridge's own profile (pad_direct.py, Phases 30/31). Seq. Call is not built
(pad_direct.NOT_POSSIBLE). Velocity Sampler never worked and is gone.
"""

from dataclasses import dataclass

from .pad_direct import DIRECT_GROUPS
from .pad_mapping import DEVICE_BANK_FUNCTION, PadAssignment


@dataclass(frozen=True)
class PadGroup:
    key: str            # name in the settings file
    label: str          # shown in the window
    function: int       # index in pad_mapping.BANKS


GROUPS = (
    PadGroup("hot_cue", "Hot Cue", 0),
    PadGroup("pad_fx_1", "Pad FX 1", 1),
    PadGroup("pad_fx_2", "Pad FX 2", 5),
    PadGroup("slicer", "Slicer", 2),
    PadGroup("slicer_loop", "Slicer Loop", 4),
    PadGroup("beat_jump", "Beat Jump", 7),
    PadGroup("sampler", "Sampler", 3),
    *(PadGroup(group.key, group.label, group.function) for group in DIRECT_GROUPS
      if group.listed),
)
# Groups an old settings file may still name: they fall back to the default of the place.
REMOVED_GROUPS = {"velocity_sampler": "Velocity Sampler"}
GROUP_BY_KEY = {group.key: group for group in GROUPS}
GROUP_BY_FUNCTION = {group.function: group for group in GROUPS}

# The places in the order of the device banks (= mode keys 1-4, with SHIFT 5-8).
SLOT_LABELS = ("HOT CUE", "LOOP", "SLICER", "SAMPLER",
               "HOT CUE + SHIFT", "LOOP + SHIFT", "SLICER + SHIFT", "SAMPLER + SHIFT")

# Today's arrangement (Phase 27); the settings file's default and what the bridge used before.
DEFAULT_SLOTS = tuple(GROUP_BY_FUNCTION[function].key for function in DEVICE_BANK_FUNCTION)


# "Wie DDJ-FLX4" (Phase 31): HOT CUE = Hot Cue, LOOP = Pad FX 1, SLICER = Beat Jump, SAMPLER = Sampler;
# with SHIFT: Keyboard, Pad FX 2, Beat Loop, Key Shift. Only a button in the window; saving makes it the setting.
FLX4_SLOTS = ("hot_cue", "pad_fx_1", "beat_jump", "sampler", "keyboard", "pad_fx_2", "beat_loop", "key_shift")


def assignment_for(slots) -> PadAssignment:
    """The pad assignment for eight group keys (unknown keys are refused)."""
    if len(slots) != len(SLOT_LABELS):
        raise ValueError("Exactly eight places are expected.")
    return PadAssignment(tuple(GROUP_BY_KEY[key].function for key in slots))
