"""Isolate the two documented Inpulse 500 browser LED address variants."""

import argparse
from time import sleep

from .errors import describe
from .effects_mapping import BROWSER_LEDS, BROWSER_RED


def run(sink, *, wait=sleep):
    for protocol, (blue, green, off) in BROWSER_LEDS.items():
        try:
            colors = [("blue", blue), ("green", green)]
            if protocol in BROWSER_RED:
                colors.append(("red", BROWSER_RED[protocol]))
            for name, packet in colors:
                sink(packet)
                print(f"{protocol} {name}: {bytes(packet).hex(' ').upper()} (2 seconds)", flush=True)
                wait(2)
        finally:
            sink(off)
        wait(1)


def main(argv=None):
    from .winmm import Midi, choose

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="DJControl Inpulse 500")
    args = parser.parse_args(argv)
    try:
        midi = Midi()
        port = choose(midi.ports("Out"), args.output, "Hercules LED output")
        with midi.output(port) as output:
            run(output.send)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Browser LED: {describe(error)}\n")


if __name__ == "__main__":
    main()
