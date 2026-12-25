"""Test program: does Rekordbox recognize ports that only exist after its own start?

Run it with Rekordbox open and the bridge closed (`intern\\Anschluss-Test.bat`). For `SECONDS` it creates the two ports
"PIONEER DDJ-SX" and "Inpulse 500 Bridge Rekordbox", only records whether Rekordbox sends anything to them, then closes them
again. It sends nothing to Rekordbox. The normal bridge keeps its own check (Rekordbox closed at start) unchanged.
"""

import argparse
import sys
import time
from pathlib import Path

from .definitions import DDJ_SX_PORT, HERCULES_PORT
from .texte import choose, set_language, t

SECONDS = 60
ROOT = Path(__file__).resolve().parent.parent
PORTS = (DDJ_SX_PORT, HERCULES_PORT)


def verdict(received) -> tuple[str, list]:
    """("detected" | "partial" | "none", names that received data)."""
    heard = [name for name in PORTS if received.get(name)]
    return ("detected" if len(heard) == len(PORTS) else "partial" if heard else "none"), heard


def message_for(kind, heard):
    return t(f"at.result.{kind}", names=" + ".join(heard))


def run(seconds=SECONDS, *, device_factory=None, rekordbox_running=None, out=print, clock=time.monotonic,
        sleep=time.sleep, log_path=None, bridge_free=None):
    """Returns 0 for a finished test (whatever the result), 1 when it could not run."""
    out(t("at.title"))
    out(t("at.sends_nothing"))
    if rekordbox_running is None:
        from .system_status import rekordbox_running as rekordbox_running_now

        rekordbox_running = rekordbox_running_now
    if not rekordbox_running():
        out(t("at.need_rekordbox"))
        return 1
    if device_factory is None:
        from .virtualmidi import VirtualMidiDevice as device_factory
    from contextlib import ExitStack

    from .single_instance import BRIDGE_MUTEX, single_instance

    received = {name: bytearray() for name in PORTS}
    lines = []

    def note(text):
        lines.append(text)
        out(text)

    with ExitStack() as stack:
        if bridge_free is None:                       # hold the bridge's own name: no bridge can start meanwhile
            first = stack.enter_context(single_instance(BRIDGE_MUTEX))
            if not first:
                out(t("at.bridge_running"))
                return 1
        elif not bridge_free():
            out(t("at.bridge_running"))
            return 1
        devices = []
        for name in PORTS:
            try:
                device = device_factory(name, lambda data, name=name: received[name].extend(data))
                devices.append(stack.enter_context(device))
            except OSError as error:
                text = str(error)
                out(t("at.driver_missing", error=text) if "DLL" in text else t("at.busy", name=name, error=text))
                return 1
        note(t("at.created", names=", ".join(PORTS)))
        end = clock() + seconds
        reported = {name: 0 for name in PORTS}
        shown_hint = False
        next_tick = clock() + 10
        while clock() < end:
            sleep(.2)
            for name in PORTS:
                count = len(received[name])
                if count and count != reported[name] and reported[name] == 0:
                    note(t("at.got", name=name, count=count, first=bytes(received[name][:6]).hex(" ").upper()))
                reported[name] = count
            if clock() >= next_tick:
                next_tick += 10
                note(t("at.left", seconds=max(0, int(end - clock()))))
                if not shown_hint and not any(received.values()):
                    shown_hint = True
                    note(t("at.hint"))
    note(t("at.closed"))
    kind, heard = verdict(received)
    note(message_for(kind, heard))
    path = Path(log_path) if log_path else ROOT / "captures" / f"anschluss-test-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out(t("at.saved", path=path))
    except OSError:
        pass
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=SECONDS)
    args = parser.parse_args(argv)
    from . import settings as settings_file

    set_language(choose(settings_file.load()[0].language))
    return run(args.seconds)


if __name__ == "__main__":
    sys.exit(main())
