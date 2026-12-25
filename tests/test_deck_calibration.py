import unittest
from unittest.mock import Mock

from rekordjog500.deck_calibration import build_profile
from rekordjog500.live_deck_ui import DeckProfile, DeckUi
from rekordjog500.pad_mapping import nearest_color


class DeckCalibrationTest(unittest.TestCase):
    def test_builds_profile_from_two_frames_and_accepts_new_observed_cue_color(self):
        size = 160, 95
        width, height = size
        off = bytearray(width * height * 4)
        on = bytearray(off)

        def square(image, center, rgb, radius=4):
            x, y = center
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    offset = ((y + dy) * width + x + dx) * 4
                    image[offset:offset + 4] = rgb.to_bytes(4, "little")

        buttons = [(20, 20), (52, 20), (98, 20), (130, 20)]
        for point in buttons:
            square(off, point, 0x242424)
            square(on, point, 0x00AADD)
        picks = list(buttons)
        for shift in (0, 80):
            label = (22 + shift, 45)
            pads = [(x + shift, y) for y in (60, 75) for x in (10, 23, 36, 49)]
            picks.extend([label, *pads])
            for image in (off, on):
                square(image, (35 + shift, 33), 0xA8A8A8)
                square(image, label, 0x335688)
                for point in pads:
                    square(image, point, 0x222222)

        data = build_profile((*size, off), (*size, on), picks)
        profile = DeckProfile(data)
        self.assertEqual(len(profile.buttons), 4)
        self.assertEqual(len(profile.hot_cues), 2)
        square(on, (10, 60), 0x22CC44)
        x, y, w, h = profile.region
        cropped = b"".join(on[4 * (row * width + x):4 * (row * width + x + w)] for row in range(y, y + h))
        capture, emit, observe = Mock(), Mock(), Mock()
        capture.foreground.return_value = 55
        capture.capture.return_value = w, h, cropped, 0, 0
        ui = DeckUi(profile, emit, observe, controls=True, colors=True, capture=capture)
        ui.poll()
        color = nearest_color(0x22CC44)
        self.assertNotIn(((0x96, 0, color),), [call.args for call in emit.call_args_list])
        ui.observe_cue((0x97, 0, 127))
        ui.poll()
        emit.assert_any_call((0x96, 0, color))
        ui.observe_cue((0x97, 0, 0))
        ui.poll()
        emit.assert_called_with((0x96, 0, 0))

