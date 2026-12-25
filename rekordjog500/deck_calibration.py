"""Guide the user through calibrating visible Rekordbox deck controls."""

import argparse
import json
import math
from pathlib import Path
from time import sleep

from .errors import describe
from .desktop_capture import RekordboxCapture
from .live_deck_ui import DeckProfile, color_distance, dominant_rgb, patch_rgb


def hex_color(rgb):
    return "#" + bytes(rgb).hex()


def nearby(frame, center, radius):
    width, height, image = frame
    cx, cy = center
    points = ((x, y) for x in range(max(1, cx - radius), min(width - 1, cx + radius + 1))
              for y in range(max(1, cy - radius), min(height - 1, cy + radius + 1)))
    for x, y in sorted(points, key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2):
        if (color := dominant_rgb(patch_rgb(image, width, x, y))) is not None:
            yield (x, y), color


def anchors(first, second, hints, excluded, min_radius, max_radius):
    stable = {}
    for hint in hints:
        for point, rgb in nearby(first, hint, max_radius):
            if not min_radius <= math.dist(point, hint) or any(math.dist(point, other) < 5 for other in excluded):
                continue
            other = dominant_rgb(patch_rgb(second[2], second[0], *point))
            if other is not None and color_distance(rgb, other) <= 6:
                stable[point] = rgb
    for point, first_rgb in stable.items():
        for other, second_rgb in stable.items():
            if math.dist(point, other) > 5 and color_distance(first_rgb, second_rgb) > 28:
                return [{"sample": list(p), "rgb": hex_color(rgb)} for p, rgb in
                        ((point, first_rgb), (other, second_rgb))]
    raise ValueError("No stable, distinguishable anchors found. Mark the label of the view.")


def build_profile(first, second, choices):
    if first[:2] != second[:2]:
        raise ValueError("The Rekordbox window size changed between the captures.")
    if len(choices) != 22 or len(set(choices)) != len(choices):
        raise ValueError("The calibration needs 22 different marks.")
    profile = {"layout": "Rekordbox Performance (calibrated automatically)", "client_size": list(first[:2]),
               "decks": [{}, {}]}
    selected = []
    for index, name in enumerate(("quantize", "master_tempo") * 2):
        hint = choices[index]
        for point, off in nearby(first, hint, 10):
            on = dominant_rgb(patch_rgb(second[2], second[0], *point))
            if on is not None and color_distance(off, on) > 32:
                profile["decks"][index // 2][name] = {
                    "sample": list(point), "click": list(hint), "off": hex_color(off), "on": hex_color(on)}
                selected.append(point)
                break
        else:
            raise ValueError(f"{name} Deck {index // 2 + 1}: No clear on/off difference.")
    pad_samples = []
    for deck, data in enumerate(profile["decks"]):
        start = 4 + 9 * deck
        samples, empty = [], []
        for hint in choices[start + 1:start + 9]:
            color = next(nearby(first, hint, 5), None)
            if color is None:
                raise ValueError(f"Deck {deck + 1}: No stable background at pad {len(samples) + 1}.")
            point, rgb = color
            samples.append(list(point))
            empty.append(hex_color(rgb))
        pad_samples.extend(map(tuple, samples))
        data["hot_cues"] = {
            "anchors": anchors(first, second, [choices[start]], tuple(map(tuple, samples)), 0, 20),
            "samples": samples, "empty": empty, "auto_colors": True}
    profile["anchors"] = anchors(first, second, choices[:4], selected + pad_samples, 12, 27)
    parsed = DeckProfile(profile)
    for frame, active in ((first, False), (second, True)):
        left, top, width, height = parsed.region
        cropped = b"".join(frame[2][4 * (y * frame[0] + left):4 * (y * frame[0] + left + width)]
                           for y in range(top, top + height))
        states, cues = parsed.states(cropped)
        if len(states) != 4 or any(value != active for value in states.values()) or len(cues) != 16 or any(
                color for color, _ in cues.values()):
            raise ValueError("The image profile does not yet distinguish both switch states and empty pads clearly.")
    return profile


def pick(first):
    import tkinter as tk

    width, height, pixels = first
    root = tk.Tk()
    root.title("RekordJog – deck calibration")
    hints = ["Q Deck 1", "MT Deck 1", "Q Deck 2", "MT Deck 2"]
    for deck in (1, 2):
        hints.append(f"Deck {deck}: label of the selected HOT CUE bank")
        hints.extend(f"Deck {deck}: color area of hot cue {letter}" for letter in "ABCDEFGH")
    picks = []
    label = tk.Label(root, text=f"1/{len(hints)} · {hints[0]}", font=("Segoe UI", 13))
    label.pack(pady=5)
    rgb = bytearray(width * height * 3)
    rgb[::3], rgb[1::3], rgb[2::3] = pixels[2::4], pixels[1::4], pixels[0::4]
    image = tk.PhotoImage(data=f"P6\n{width} {height}\n255\n".encode() + rgb, format="PPM")
    zoom = max(1, math.ceil(max(width / (root.winfo_screenwidth() - 70),
                                height / (root.winfo_screenheight() - 130))))
    if zoom > 1:
        image = image.subsample(zoom)
    panel = tk.Canvas(root, width=image.width(), height=image.height(), highlightthickness=0)
    panel.pack()
    panel.create_image(0, 0, anchor=tk.NW, image=image)

    def select(event):
        index = len(picks)
        if index < len(hints):
            picks.append((event.x * zoom, event.y * zoom))
            panel.create_oval(event.x - 4, event.y - 4, event.x + 4, event.y + 4,
                              outline="cyan", width=2, tags="marker")
        if len(picks) == len(hints):
            done.configure(state=tk.NORMAL)
            label.configure(text="All places marked. Save the profile or correct the last mark.")
        else:
            label.configure(text=f"{len(picks) + 1}/{len(hints)} · {hints[len(picks)]}")

    def undo():
        if picks:
            picks.pop()
            panel.delete(panel.find_withtag("marker")[-1])
            done.configure(state=tk.DISABLED)
            label.configure(text=f"{len(picks) + 1}/{len(hints)} · {hints[len(picks)]}")

    panel.bind("<Button-1>", select)
    tk.Button(root, text="Letzten Punkt korrigieren", command=undo).pack(side=tk.LEFT, padx=8, pady=5)
    done = tk.Button(root, text="Profil berechnen", command=root.quit, state=tk.DISABLED)
    done.pack(side=tk.RIGHT, padx=8, pady=5)
    root.protocol("WM_DELETE_WINDOW", root.quit)
    root.mainloop()
    root.destroy()
    if len(picks) != len(hints):
        raise ValueError("Calibration aborted.")
    return picks


def calibrate(path):
    if path.exists():
        raise ValueError("The profile exists already. Use a new name for a new calibration.")
    capture = RekordboxCapture()
    frames = []
    for state in ("AUS", "AN"):
        print(f"Pause both decks, show the hot cue panels with empty pads, Q and MT per deck {state}.")
        input("Enter starts the countdown. Then focus Rekordbox within 5 seconds. ")
        sleep(5)
        frames.append(capture.capture()[:3])
    profile = build_profile(*frames, pick(frames[0]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(profile, stream, indent=2)
    print(f"Deck profile saved: {path}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    args = parser.parse_args(argv)
    try:
        calibrate(args.profile)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Rekordbox calibration: {describe(error)}\n")


if __name__ == "__main__":
    main()
