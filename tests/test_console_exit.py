import threading
import unittest

from rekordjog500.console_exit import (CLOSING_EVENTS, CTRL_CLOSE_EVENT, CloseRequest, console_close_guard,
                                       lights_off_packets)


class ConsoleExitTest(unittest.TestCase):
    def test_every_led_channel_and_the_meters_are_switched_off(self):
        packets = lights_off_packets()
        self.assertEqual(len(packets), 8 * 128 - 1 + 2)
        self.assertEqual([packet for packet in packets if packet[2]], [])
        self.assertFalse([packet for packet in packets if packet[:2] == (0x90, 0x01)])   # the Guide button is the device's
        for status, note in ((0x90, 0x04), (0x91, 0x30), (0x92, 0x1E), (0x94, 0x07),
                             (0x96, 0x7F), (0x97, 0x00)):
            self.assertIn((status, note, 0), packets)
        self.assertIn((0xB1, 0x40, 0), packets)
        self.assertNotIn((0x98, 0, 0), packets)

    def test_closing_the_window_switches_lights_off_before_stopping(self):
        order = []
        request = CloseRequest(lambda: order.append("lights"), lambda: order.append("stop"), wait_s=0)
        self.assertTrue(request.handle(CTRL_CLOSE_EVENT))
        self.assertEqual(order, ["lights", "stop"])
        self.assertTrue(request.handle(CTRL_CLOSE_EVENT))  # a second event does nothing twice
        self.assertEqual(order, ["lights", "stop"])

    def test_ctrl_c_is_left_to_python(self):
        order = []
        request = CloseRequest(lambda: order.append("lights"), lambda: order.append("stop"), wait_s=0)
        self.assertFalse(request.handle(0))  # CTRL_C_EVENT
        self.assertEqual(order, [])
        self.assertTrue(set(CLOSING_EVENTS) == {1, 2, 5, 6})

    def test_stop_still_happens_when_the_lights_fail(self):
        order = []

        def broken():
            raise OSError("midi")

        request = CloseRequest(broken, lambda: order.append("stop"), wait_s=0)
        with self.assertRaises(OSError):
            request.handle(CTRL_CLOSE_EVENT)
        self.assertEqual(order, ["stop"])

    def test_handler_waits_for_the_cleanup_of_the_main_thread(self):
        installed = {}
        events = []

        def install(handler):
            installed["handler"] = handler
            return lambda: events.append("removed")

        result = []
        with console_close_guard(lambda: events.append("lights"), lambda: events.append("stop"),
                                 install=install) as request:
            request.wait_s = 5
            worker = threading.Thread(target=lambda: result.append(installed["handler"](CTRL_CLOSE_EVENT)))
            worker.start()
            self.assertTrue(request.closing.wait(2))
            self.assertFalse(request.finished.is_set())
            events.append("cleanup")
        worker.join(2)
        self.assertEqual(result, [True])
        self.assertEqual(events, ["lights", "stop", "cleanup", "removed"])
