"""Optional, calibrated readback of visible Rekordbox deck controls."""

import argparse
import json
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import perf_counter, sleep

from .errors import describe
from .desktop_capture import RekordboxCapture
from .pad_mapping import nearest_color


POLL_SECONDS = 0.125
INTENT_TTL = 0.5
CLICK_TIMEOUT = 0.75


def _rgb(value):
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        raise ValueError("RGB colors in the deck profile must be #RRGGBB.")
    return tuple(bytes.fromhex(value[1:]))


def _point(value, size, margin=0):
    if (not isinstance(value, list) or len(value) != 2 or any(type(v) is not int for v in value)
            or any(not margin <= value[i] < size[i] - margin for i in range(2))):
        raise ValueError("The point lies outside the deck profile.")
    return tuple(value)


def patch_rgb(pixels, width, x, y):
    indices = [((y + dy) * width + x + dx) * 4 for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    return [tuple(pixels[index:index + 3][::-1]) for index in indices]


def color_distance(a, b):
    return max(abs(first - second) for first, second in zip(a, b))


def dominant_rgb(samples):
    color, _ = Counter(samples).most_common(1)[0]
    return color if sum(color_distance(pixel, color) <= 8 for pixel in samples) >= 7 else None


class DeckProfile:
    def __init__(self, path):
        data = path if isinstance(path, dict) else json.loads(path.read_text(encoding="utf-8-sig"))
        size = data["client_size"]
        if (not isinstance(size, list) or len(size) != 2 or any(type(v) is not int or v < 16 for v in size)
                or not isinstance(data["layout"], str) or not data["layout"].strip()
                or not isinstance(data["decks"], list) or len(data["decks"]) != 2):
            raise ValueError("The deck profile needs client size, layout and two decks.")
        self.size = tuple(size)
        self.layout = data["layout"]
        self.points = set()

        def point(value):
            result = _point(value, size, margin=1)
            self.points.add(result)
            return result

        def anchors(entries):
            result = {point(entry["sample"]): _rgb(entry["rgb"]) for entry in entries}
            if len(result) < 2:
                raise ValueError("Measure at least two different image anchors per view.")
            return result

        self.anchors = anchors(data["anchors"])
        self.buttons = {}
        self.hot_cues = {}
        for deck, config in enumerate(data["decks"]):
            for name in ("quantize", "master_tempo"):
                if name in config:
                    button = config[name]
                    off, on = _rgb(button["off"]), _rgb(button["on"])
                    if max(abs(a - b) for a, b in zip(off, on)) <= 24:
                        raise ValueError("On and off colors in the deck profile are too similar.")
                    self.buttons[deck, name] = (point(button["sample"]), off, on,
                                                _point(button["click"], size))
            if "hot_cues" in config:
                cues = config["hot_cues"]
                samples = tuple(point(sample) for sample in cues["samples"])
                colors = tuple(_rgb(color) for color in cues.get("colors", ()))
                empty = cues["empty"]
                empty = tuple(map(_rgb, empty)) if isinstance(empty, list) else (_rgb(empty),) * 8
                auto = cues.get("auto_colors") is True
                if len(set(samples)) != 8 or len(empty) != 8 or not (colors or auto) or any(
                        color in colors for color in empty):
                    raise ValueError("Hot cue needs eight measurement points and its own empty and occupied colors.")
                self.hot_cues[deck] = (anchors(cues["anchors"]), samples, empty, colors, auto)
        if not self.buttons and not self.hot_cues:
            raise ValueError("The deck profile has no configured functions.")
        left, top = (min(point[i] for point in self.points) - 1 for i in range(2))
        right, bottom = (max(point[i] for point in self.points) + 2 for i in range(2))
        self.region = left, top, right - left, bottom - top

    def states(self, pixels):
        left, top, width, _ = self.region

        def match(point, candidates):
            x, y = point[0] - left, point[1] - top
            samples = patch_rgb(pixels, width, x, y)
            hits = [color for color in candidates
                    if sum(color_distance(pixel, color) <= 12 for pixel in samples) >= 7]
            return hits[0] if len(hits) == 1 else None

        def matches(anchors):
            return all(match(point, (rgb,)) is not None for point, rgb in anchors.items())

        if not matches(self.anchors):
            return {}, {}
        buttons = {}
        for key, (point, off, on, _) in self.buttons.items():
            color = match(point, (off, on))
            if color is not None:
                buttons[key] = color == on
        hot_cues = {}
        for deck, (anchors, points, empty_colors, colors, auto) in self.hot_cues.items():
            if not matches(anchors):
                continue
            for pad, (point, empty) in enumerate(zip(points, empty_colors)):
                if auto:
                    color = dominant_rgb(patch_rgb(pixels, width, point[0] - left, point[1] - top))
                    if color is not None and color_distance(color, empty) <= 16:
                        color = empty
                else:
                    color = match(point, (empty, *colors))
                if color is not None:
                    rgb = int.from_bytes(bytes(color), "big")
                    hot_cues[deck, pad] = (0 if color == empty else nearest_color(rgb), auto)
        return buttons, hot_cues


class DeckUi:
    def __init__(self, profile, emit, observe, *, controls, colors, capture=None):
        self.profile = profile
        self.emit = emit
        self.observe = observe
        self.controls = controls
        self.colors = colors
        self.capture = capture if capture is not None else RekordboxCapture()
        self.intents = Queue(maxsize=8)
        self.last = {}
        self.stop = Event()
        self.status = None
        self.cue_refresh = [Event(), Event()]
        self.cue_ready = [0., 0.]
        self.cue_occupied = {}
        self.waiting = {}

    def request(self, deck, name):
        try:
            self.intents.put_nowait((deck, name, perf_counter()))
        except Full:
            self.observe("deck_ui_action", f"{deck + 1}|{name}|queue-full")

    def refresh_cues(self, deck, *, load=False):
        if self.colors and deck in self.profile.hot_cues:
            if load:
                self.cue_ready[deck] = perf_counter() + 2 * POLL_SECONDS
            self.cue_refresh[deck].set()

    def observe_cue(self, packet):
        status, code, value = packet
        if status in (0x87, 0x88, 0x97, 0x98) and code < 8 and value in (0, 127):
            self.cue_occupied[(status & 15) - 7, code] = status >= 0x97 and value != 0

    def publish(self, states):
        for address, previous in self.last.items():
            if address not in states and previous:
                self.emit((*address, 0))
        for address, value in states.items():
            if self.last.get(address) != value:
                self.emit((*address, value))
        self.last = states

    def poll(self):
        window = self.capture.foreground()
        try:
            _, _, image, _, _ = self.capture.capture(self.profile.region, client_size=self.profile.size)
            if window != self.capture.foreground():
                raise OSError("The Rekordbox window changed.")
            buttons, cues = self.profile.states(image)
            status = "visible" if buttons or cues else "no-matching-controls"
        except (OSError, ValueError):
            buttons, cues = {}, {}
            status = "capture-unavailable"
        if status != self.status:
            self.observe("deck_ui_state", status)
            self.status = status
        now = perf_counter()
        for key, (before, until) in tuple(self.waiting.items()):
            actual = buttons.get(key)
            if actual is not None and actual != before:
                self.observe("deck_ui_action", f"{key[0] + 1}|{key[1]}|confirmed|{int(actual)}")
                del self.waiting[key]
            elif now >= until:
                self.observe("deck_ui_action", f"{key[0] + 1}|{key[1]}|unconfirmed")
                del self.waiting[key]
        states = {}
        if self.controls:
            for (deck, name), on in buttons.items():
                states[(0x91 + deck + (3 if name == "master_tempo" else 0), 0x02)] = 127 if on else 0
        if self.colors:
            refresh = set()
            for deck, event in enumerate(self.cue_refresh):
                if event.is_set() and now >= self.cue_ready[deck]:
                    event.clear()
                    refresh.add(deck)
            for (deck, pad), (color, auto) in cues.items():
                if now >= self.cue_ready[deck]:
                    address = 0x96 + deck, pad
                    if deck in refresh:
                        self.last.pop(address, None)
                    if not auto or not color or self.cue_occupied.get((deck, pad)):
                        states[address] = color
        self.publish(states)
        try:
            deck, name, requested = self.intents.get_nowait()
        except Empty:
            return
        key = deck, name
        if perf_counter() - requested > INTENT_TTL or key not in buttons or not self.controls:
            self.observe("deck_ui_action", f"{deck + 1}|{name}|unavailable")
            return
        if key in self.waiting:
            self.observe("deck_ui_action", f"{deck + 1}|{name}|awaiting-confirmation")
            return
        try:
            self.capture.click(window, self.profile.buttons[key][3], self.profile.size)
            self.waiting[key] = buttons[key], perf_counter() + CLICK_TIMEOUT
            result = "posted"
        except OSError:
            result = "click-failed"
        self.observe("deck_ui_action", f"{deck + 1}|{name}|{result}")

    def run(self):
        while not self.stop.is_set():
            self.poll()
            self.stop.wait(POLL_SECONDS)

    @contextmanager
    def active(self):
        worker = Thread(target=self.run, name="Rekordbox deck readback", daemon=True)
        worker.start()
        try:
            yield self
        finally:
            self.stop.set()
            worker.join()
            self.publish({})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    args = parser.parse_args(argv)
    try:
        profile = DeckProfile(args.profile)
        print("Bring Rekordbox to the foreground. Read test in 5 seconds.", flush=True)
        sleep(5)
        _, _, pixels, _, _ = RekordboxCapture().capture(profile.region, client_size=profile.size)
        buttons, cues = profile.states(pixels)
        print(json.dumps({
            "layout": profile.layout,
            "buttons": {f"{deck + 1}:{name}": buttons.get((deck, name)) for deck, name in profile.buttons},
            "hot_cues": {f"{deck + 1}:{pad + 1}": cues.get((deck, pad), (None,))[0]
                         for deck in profile.hot_cues for pad in range(8)},
        }, indent=2))
        if not buttons and not cues:
            parser.exit(1, "No matching Rekordbox controls recognized.\n")
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Rekordbox deck profile: {describe(error)}\n")


if __name__ == "__main__":
    main()
