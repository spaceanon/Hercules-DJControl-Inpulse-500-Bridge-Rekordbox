"""Controlled Rekordbox knob sweeps. Checkpoints identify independent UI samples."""

from time import perf_counter, sleep

from .mixer_mapping import DECK_FADERS, high_resolution
from .definitions import PROBE_CONTROLS as CONTROLS, PROBE_FORMATS as FORMATS

VALUES = (0, 1, 63, 127, 128, 512, 1024, 1638, 2048, 4096, 6144, 8064, 8191, 8192, 8193,
          8319, 10240, 12288, 14335, 14745, 15360, 15872, 16255, 16256, 16382, 16383)
LEARN_ADDRESS = (0xBF, 0x10)


def packets_for(control, deck, format_name, value):
    offset = deck - 1
    if format_name.startswith("learn-"):
        address = LEARN_ADDRESS
    elif control == "filter":
        address = (0xB6, 0x17 + offset)
    else:
        address = (0xB0 + offset, DECK_FADERS[CONTROLS[control]])

    pair = high_resolution(address, value >> 7, value & 127)
    if format_name in ("native-msb", "learn-7"):
        return pair[:1]
    if format_name == "native-reversed":
        return pair[::-1]
    if format_name == "native-center":
        return (*pair, (0x96, 0x74 + offset, 0 if value == 8192 else 127))
    return pair


def run(sink, latency, *, control, deck, format_name, hold, wait=sleep, sample=None):
    """Run the same sequence in both directions and restore the midpoint."""
    native = not format_name.startswith("learn-")
    previous_center = None

    def send(value):
        nonlocal previous_center
        packets = packets_for(control, deck, format_name, value)
        if format_name == "native-center":
            center = value == 8192
            if center is previous_center:
                packets = packets[:2]
            previous_center = center
        for index, packet in enumerate(packets):
            if index:
                wait(.004)
            sink(packet, native=native)

    index = 0
    try:
        if format_name == "native-msb":
            # Start from a known LSB before sending only MSBs in the sweep.
            prime = packets_for(control, deck, "native-14", 8192)
            latency.mark("mixer_probe_prime", detail=f"{control}|{deck}|8192")
            sink(prime[0], native=True)
            wait(.004)
            sink(prime[1], native=True)
        for direction, values in (("up", VALUES), ("down", tuple(reversed(VALUES)))):
            for value in values:
                index += 1
                detail = f"{index}|{control}|{deck}|{format_name}|{direction}|{value}"
                latency.mark("mixer_probe_value", detail=detail)
                send(value)
                wait(hold / 2)
                latency.mark("mixer_probe_checkpoint", detail=detail)
                if sample is None:
                    wait(hold / 2)
                else:
                    started = perf_counter()
                    sample(detail)
                    wait(max(0., hold / 2 - (perf_counter() - started)))
    finally:
        latency.mark("mixer_probe_restore", detail=f"{control}|{deck}|{format_name}|8192")
        send(8192)
