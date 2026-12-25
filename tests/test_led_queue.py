import threading
import time
import unittest

from rekordjog500.controller_mapping import BULK_GAP_S, LedQueue, led_sender
from rekordjog500.windows_timing import fine_sleep


class BurstTest(unittest.TestCase):
    def test_a_burst_of_pad_lights_never_fills_the_queue_and_keeps_the_newest_value(self):
        """Saving the settings relights hundreds of pads in one second: the bridge must not end."""
        sent, errors = [], []
        with led_sender(sent.append, errors.append) as put:
            for repeat in range(5):
                for deck in (0x96, 0x97):
                    for note in range(0x80):
                        put((deck, note, repeat + 1))          # 1280 packets on 256 lamps, nothing blocks
        self.assertEqual(errors, [])
        newest = {}
        for packet in sent:
            newest[packet[0], packet[1]] = packet[2]
        self.assertEqual(len(newest), 256)
        self.assertTrue(all(value == 5 for value in newest.values()))     # always the newest value ends up there
        self.assertLessEqual(len(sent), 1280)

    def test_the_caller_is_never_blocked_by_a_slow_device(self):
        release = threading.Event()
        sent = []

        def slow(packet):
            release.wait(2)
            sent.append(packet)

        queue = LedQueue(slow, print)
        queue.worker.start()
        started = time.perf_counter()
        for index in range(2000):
            queue.put((0x96, index % 64, index % 100))
        self.assertLess(time.perf_counter() - started, .5)
        release.set()
        queue.close()
        newest = {(p[0], p[1]): p[2] for p in sent}
        self.assertEqual(len(newest), 64)
        self.assertGreater(queue.merged, 1000)

    def test_beat_lights_go_before_pad_lights_and_are_not_paced(self):
        hold, sent = threading.Event(), []

        def send(packet):
            hold.wait(2)
            sent.append((time.perf_counter(), packet))

        queue = LedQueue(send, print)
        queue.worker.start()
        for note in range(100):
            queue.put((0x96, note, 5))
        queue.put((0x90, 0x04, 0x7F))                            # beat ring while 100 pad lights are waiting
        queue.put((0x91, 0x30, 0x7F))                            # deck number
        hold.set()
        queue.close()
        order = [packet for _, packet in sent]
        self.assertLessEqual(order.index((0x90, 0x04, 0x7F)), 1)    # at most the one already in flight is before
        self.assertLessEqual(order.index((0x91, 0x30, 0x7F)), 2)
        self.assertEqual(len(order), 102)

    def test_pad_lights_are_spread_out_during_a_burst_but_not_otherwise(self):
        clock = fine_sleep()                                     # as in the running bridge
        clock.__enter__()
        self.addCleanup(clock.__exit__, None, None, None)
        times, hold = [], threading.Event()

        def send(packet):
            hold.wait(2)
            times.append(time.perf_counter())

        queue = LedQueue(send, print, burst=8)
        queue.worker.start()
        for note in range(40):
            queue.put((0x97, note, 1))
        hold.set()
        time.sleep(.4)
        queue.close()
        self.assertEqual(len(times), 40)
        gaps = [b - a for a, b in zip(times[2:30], times[3:30])]
        self.assertTrue(min(gaps) >= BULK_GAP_S * .6, min(gaps))
        # a single pad light is not delayed
        times.clear()
        queue = LedQueue(send, print, burst=8)
        queue.worker.start()
        started = time.perf_counter()
        queue.put((0x97, 1, 1))
        queue.put((0x97, 2, 1))
        time.sleep(.05)
        queue.close()
        self.assertEqual(len(times), 2)
        self.assertLess(times[1] - started, BULK_GAP_S + .03)

    def test_everything_waiting_is_sent_when_the_bridge_ends(self):
        """The lights-off packets queued while closing must still go out."""
        sent = []
        with led_sender(sent.append, print) as put:
            for note in range(64):
                put((0x96, note, 0))
            put((0x91, 0x30, 0))
        self.assertEqual(len(sent), 65)

    def test_a_broken_output_is_reported_and_the_worker_goes_on(self):
        errors, sent = [], []

        def send(packet):
            if packet[1] == 1:
                raise OSError("weg")
            sent.append(packet)

        with led_sender(send, errors.append) as put:
            for note in range(4):
                put((0x90, note, 1))
        self.assertEqual(errors, ["weg"])
        self.assertEqual(len(sent), 3)


if __name__ == "__main__":
    unittest.main()
