import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from rekordjog500.controller_mapping import ControllerCommands
from rekordjog500.live_deck_ui import DeckProfile, DeckUi
from rekordjog500.pad_mapping import PadCommands, PadFeedback, nearest_color


class DeckUiTest(unittest.TestCase):
    def test_controller_requests_click_and_led_waits_for_observed_state(self):
        anchors = [{"sample": [3, 3], "rgb": "#667788"}, {"sample": [6, 3], "rgb": "#999999"}]
        pads = [[x, 20] for x in range(3, 27, 3)]

        def button(x, y):
            return {"sample": [x, y], "click": [x + 1, y], "off": "#222222", "on": "#00aaff"}

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "deck.json"
            path.write_text(json.dumps({
                "layout": "test", "client_size": [40, 30], "anchors": anchors,
                "decks": [
                    {"quantize": button(5, 6), "master_tempo": button(8, 6),
                     "hot_cues": {"anchors": [{"sample": [3, 15], "rgb": "#112233"},
                                              {"sample": [6, 15], "rgb": "#445566"}],
                                  "samples": pads, "empty": "#222222", "colors": ["#305aff", "#44dd55"]}},
                    {"quantize": button(23, 6), "master_tempo": button(26, 6)},
                ],
            }), encoding="utf-8")
            profile = DeckProfile(path)

        left, top, width, height = profile.region
        image = bytearray(width * height * 4)

        def patch_at(point, color):
            x, y = point[0] - left, point[1] - top
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    offset = ((y + dy) * width + x + dx) * 4
                    image[offset:offset + 4] = color.to_bytes(3, "little") + b"\0"

        for point, color in (([3, 3], 0x667788), ([6, 3], 0x999999), ([3, 15], 0x112233),
                             ([6, 15], 0x445566), ([5, 6], 0x222222), ([8, 6], 0x222222),
                             ([23, 6], 0x222222), ([26, 6], 0x222222)):
            patch_at(point, color)
        for pad in pads:
            patch_at(pad, 0x222222)
        patch_at(pads[0], 0x305AFF)
        capture, emit, observe = Mock(), Mock(), Mock()
        capture.foreground.return_value = 55
        capture.capture.return_value = width, height, image, 0., 0.
        ui = DeckUi(profile, emit, observe, controls=True, colors=True, capture=capture)
        ui.poll()
        emit.assert_any_call((0x96, 0, nearest_color(0x305AFF)))
        emit.reset_mock()
        commands = ControllerCommands(decks=True)
        self.assertEqual(commands.translate((0x94, 2, 127)), ((0x90, 0x1A, 127),))
        ui.request(0, "master_tempo")
        ui.poll()
        capture.click.assert_called_once_with(55, (9, 6), (40, 30))
        emit.assert_not_called()
        patch_at([8, 6], 0x00AAFF)
        patch_at([23, 6], 0x00AAFF)
        patch_at(pads[0], 0x44DD55)
        ui.poll()
        self.assertEqual(emit.call_args_list, [call((0x94, 2, 127)), call((0x92, 2, 127)),
                                               call((0x96, 0, nearest_color(0x44DD55)))])
        observe.assert_any_call("deck_ui_action", "1|master_tempo|confirmed|1")
        emit.reset_mock()
        ui.refresh_cues(0, load=True)
        ui.poll()
        emit.assert_called_once_with((0x96, 0, 0))
        emit.reset_mock()
        patch_at([3, 3], 0)
        ui.request(1, "quantize")
        ui.poll()
        self.assertEqual(capture.click.call_count, 1)
        observe.assert_any_call("deck_ui_action", "2|quantize|unavailable")
        self.assertEqual(emit.call_args_list, [call((0x94, 2, 0)), call((0x92, 2, 0))])

    def test_ui_color_authority_is_per_deck_and_leaves_other_banks_alone(self):
        feedback = PadFeedback(ui_hot_cues=(0,))
        self.assertIsNone(feedback.receive((0x97, 0, 127)))
        self.assertEqual(feedback.receive((0x98, 0, 127)), (0x97, 0, 0x60))
        self.assertEqual(feedback.receive((0x97, 0x20, 127)), (0x96, 0x20, 0x1C))

    def test_hot_cue_clear_on_unload_is_per_deck_and_resets_deduplication(self):
        feedback = PadFeedback()
        feedback.receive((0x97, 2, 127))
        feedback.receive((0x98, 2, 127))
        feedback.receive((0x97, 0x20, 127))
        self.assertEqual(feedback.clear_hot_cues(0), [(0x96, 2, 0)])
        self.assertEqual(feedback.clear_hot_cues(0), [])
        self.assertEqual(feedback.receive((0x97, 2, 127)), (0x96, 2, 0x60))
        self.assertIsNone(feedback.receive((0x98, 2, 127)))
        self.assertIsNone(feedback.receive((0x97, 0x20, 127)))

    def test_sampler_long_press_is_unmapped_and_short_modes_remain(self):
        pads = PadCommands()
        self.assertEqual(pads.translate((0x92, 0x12, 127)), ((0x91, 0x22, 127),))
        self.assertIsNone(pads.translate((0x92, 0x43, 127)))
        self.assertIsNone(pads.translate((0x92, 0x43, 0)))
        self.assertEqual(pads.translate((0x92, 0x12, 0)), ((0x91, 0x22, 0),))
        self.assertEqual(pads.translate((0x95, 0x16, 127)), ((0x91, 0x22, 127),))   # SHIFT+SAMPLER: Sampler
        self.assertEqual(pads.translate((0x95, 0x16, 0)), ((0x91, 0x22, 0),))
