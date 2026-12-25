"""Native deck buttons and the Quantize link."""

QUANTIZE_NOTE = 0x35
DECK_MIDI_QUANTIZE_NOTE = 0x0B

# Hercules note -> native note (normal, SHIFT), per deck.
DECK_BUTTONS = {
    0x01: (0x40, 0x63),  # Slip
    0x02: (QUANTIZE_NOTE, 0x1A),  # Quantize / Master Tempo
    0x09: (0x10, 0x4C),  # Loop In / Re-trigger
    0x0A: (0x11, 0x4D),  # Loop Out / Reloop-Exit
    0x2C: (0x14, 0x4D),  # Auto Loop / Reloop-Exit
}

DECK_LEDS = {
    target: (source, 1 + 3 * shifted)
    for source, targets in DECK_BUTTONS.items()
    for shifted, target in enumerate(targets)
    if source != 0x2C and target != QUANTIZE_NOTE
}


def quantize_address(status, note):
    return status in (0x80, 0x81, 0x90, 0x91) and note == QUANTIZE_NOTE


def hercules_route(packet):
    """Which handler gets a packet that Rekordbox sent to the one Hercules port.

    Quantize lamps arrive as note on/off 90/91 0B; loaded (9B), On Air (BB) and all pad colors use
    other statuses, so the same note number 0B on a pad status is never taken for Quantize.
    """
    if len(packet) == 3 and packet[0] in (0x80, 0x81, 0x90, 0x91) and packet[1] == DECK_MIDI_QUANTIZE_NOTE:
        return "quantize"
    if len(packet) == 3 and packet[0] in (0x8C, 0x9C, 0x8F, 0x9F):
        return "direct"          # rows of the pad groups (pad_direct.py): never lamps of anything else
    return "mixer"


def loop_turn(deck, shifted, value):
    if not value:
        return ()
    counterclockwise = value >= 0x40
    note = (0x61 if counterclockwise else 0x62) if shifted else (0x12 if counterclockwise else 0x13)
    return ((0x90 + deck, note, 0x7F), (0x90 + deck, note, 0))
