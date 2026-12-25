"""Light the Beatmatch Guide LEDs of the Inpulse 500 one by one.

Runs without Rekordbox and without the bridge. The documented addresses come in two
sets (references/hercules/page-01/02/11): "Guide On" (Fwd 1C, Rev 1D, Beat-Align 2D,
Tempo 2C, Up 1E, Down 1F) and "Guide Off" (21, 22, 2F, 2E, 23, 24), on 91 for deck 1
and 92 for deck 2. The answer file says which of them the hardware really shows. The Guide button belongs to the
device (red = lamps visible, dark = hidden); this test never sends 90 01.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path

from .errors import describe


LAMPS = (
    ("Fwd", 0x1C, 0x21), ("Rev", 0x1D, 0x22), ("Beat-Align", 0x2D, 0x2F),
    ("Tempo", 0x2C, 0x2E), ("Up", 0x1E, 0x23), ("Down", 0x1F, 0x24),
)
DECK_CHANNELS = {1: 0x91, 2: 0x92}


def candidates(decks=(1, 2)):
    """(deck, set name, lamp name, channel, note) in test order."""
    result = []
    for deck in decks:
        for name, on_note, off_note in LAMPS:
            result.append((deck, "guide on set", name, DECK_CHANNELS[deck], on_note))
            result.append((deck, "guide off set", name, DECK_CHANNELS[deck], off_note))
    return result


def all_off(decks=(1, 2)):
    """Every test LED switched off."""
    return [(channel, note, 0) for _, _, _, channel, note in candidates(decks)]


def run(sink, ask, say, record, decks=(1, 2)):
    """Send each candidate alone; `ask(prompt)` returns what the user saw (empty = nothing)."""
    title = "Guide button red"
    try:
        for packet in all_off(decks):
            sink(packet)
        say("The Guide button must light red (otherwise press it once so the lamps are visible). Then Enter.")
        button = ask("Guide button (Enter = red, otherwise describe briefly): ")
        record(title, "Guide button", "-", button or "red")
        for deck, group, name, channel, note in candidates(decks):
            packet = (channel, note, 0x7F)
            say(f"Deck {deck} {name} ({group}): {bytes(packet).hex(' ').upper()}")
            sink(packet)
            try:
                answer = ask("What lights up? (empty = nothing, q = abort): ")
            finally:
                sink((channel, note, 0))
            if answer.strip().lower() == "q":
                record(title, f"Deck {deck} {name} ({group})", bytes(packet).hex(" ").upper(), "ABORTED")
                return
            record(title, f"Deck {deck} {name} ({group})", bytes(packet).hex(" ").upper(),
                   answer.strip() or "nothing")
    finally:
        for packet in all_off(decks):
            sink(packet)


def main(argv=None):
    from .winmm import Midi, choose

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="DJControl Inpulse 500")
    parser.add_argument("--decks", default="1,2", help="decks, e.g. 1 or 1,2.")
    parser.add_argument("--result", type=Path, default=None,
                        help="result file, default captures/guide-led-test-<time>.txt")
    args = parser.parse_args(argv)
    try:
        decks = tuple(sorted({int(value) for value in args.decks.split(",")}))
        if not decks or not set(decks) <= set(DECK_CHANNELS):
            raise ValueError("--decks allows only 1 and 2.")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = args.result or Path("captures") / f"guide-led-test-{stamp}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        midi = Midi()
        port = choose(midi.ports("Out"), args.output, "Hercules LED output")
        with midi.output(port) as output, path.open("w", encoding="utf-8") as result:
            result.write(f"Guide LED test {stamp} UTC, output {port.name}\n")
            result.flush()

            def record(title, what, sent, answer):
                result.write(f"[{title}] {what} | sent {sent} | seen: {answer}\n")
                result.flush()

            def say(text):
                print(text, flush=True)

            try:
                run(output.send, input, say, record, decks)
            except KeyboardInterrupt:
                record("-", "Abort with Ctrl+C", "-", "all test LEDs off")
                say("\nAborted, all test LEDs are off.")
        print(f"Result saved: {path}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Guide LED test: {describe(error)}\n")


if __name__ == "__main__":
    main()
