"""Multi-room regression checks. All radio data here is synthetic."""
from dataclasses import replace
import unittest
from unittest.mock import Mock

from csi import CSISimulator, Scenario
from csi.esp32_receiver import FrameParseError, UDPReceiver, encode_frame, parse_frame
from csi.rooms import Device, RoomMonitor, devices_from_json
from rooms import simulation


class TestRooms(unittest.TestCase):
    def setUp(self):
        self.devices = [Device("A", "Desk", "Office"), Device("B", "Door", "Hall")]
        self.monitor = RoomMonitor(self.devices, "simulated")
        self.sim = CSISimulator(seed=42)
        self.frames = self.sim.generate(Scenario.EMPTY_ROOM, duration_s=20)

    def feed(self, index, key="A", peer="sender", now=None):
        f = replace(self.frames[index], device_id=key)
        return self.monitor.feed(f, peer, index / 20 if now is None else now)

    def test_config_grouping_and_validation(self):
        rows = [dict(id="A", name="Desk", room="Office"), dict(id="B", name="Shelf", room=" office ")]
        self.assertEqual([d.room for d in devices_from_json(rows)], ["Office", "Office"])
        for bad in [[], [None], [{**rows[0], "room": "  "}], [{**rows[0], "id": "!"}],
                    [rows[0], {**rows[1], "id": "a"}]]:
            with self.assertRaises(ValueError):
                devices_from_json(bad)

    def test_round_trip_id_and_reject_bad_ids(self):
        frame = replace(self.frames[0], device_id="CSI-01")
        self.assertEqual(parse_frame(encode_frame(frame)).device_id, "CSI-01")
        self.assertIsNone(parse_frame(encode_frame(self.frames[0])).device_id)
        for bad in ("", "id/1", "a" * 33, 123, ["A"]):
            with self.assertRaises(FrameParseError):
                parse_frame({**frame.to_dict(), "device_id": bad})

    def test_single_receiver_pins_device_and_sender(self):
        sock = Mock()
        sock.recvfrom.side_effect = [
            (encode_frame(replace(self.frames[i], device_id=key)), (peer, 5500))
            for i, (key, peer) in enumerate([("A", "one"), ("B", "one"), ("A", "two"), ("A", "one")])
        ]
        stream = UDPReceiver(sock=sock).monitoring_frames()
        self.assertEqual(next(stream).timestamp, 0)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(next(stream).timestamp, 0.15)

    def test_unknown_reordered_duplicate_and_wrong_source_do_not_update(self):
        self.assertTrue(self.feed(3))
        self.assertFalse(self.feed(2))
        self.assertFalse(self.feed(3))
        self.assertFalse(self.feed(4, peer="conflict"))
        self.assertFalse(self.feed(4, key="X"))
        self.assertFalse(self.monitor.feed(self.frames[0], "sender", 0.25))
        wrong = replace(self.frames[4], device_id="A", source="esp32")
        self.assertFalse(self.monitor.feed(wrong, "sender", 0.25))
        self.assertFalse(self.monitor.feed(replace(wrong, source="simulated",
            amplitudes=wrong.amplitudes[:32], phases=wrong.phases[:32]), "sender", 0.25))
        data = self.monitor.snapshot(6)
        self.assertEqual(data["rejected"], 7)
        self.assertEqual(data["devices"][0]["frames"], 1)
        self.assertEqual(data["devices"][0]["state"], "offline")
        self.assertEqual(data["devices"][1]["state"], "waiting")

    def test_gap_clears_partial_calibration_and_stale_readings(self):
        for i in range(199):
            self.feed(i)
        self.feed(0, now=16)
        self.assertEqual(self.monitor.snapshot(16)["devices"][0]["buffered"], 1)
        for i in range(1, 211):
            self.feed(i, now=16+i/20)
        self.assertEqual(self.monitor.snapshot(27)["devices"][0]["state"], "empty")
        offline = self.monitor.snapshot(32)["devices"][0]
        self.assertIsNone(offline["score"])
        self.assertIsNone(offline["rssi"])
        self.assertTrue(offline["calibrated"])
        self.assertEqual(offline["state"], "offline")
        for i in range(99):
            self.feed(i, now=33+i/20)
        self.assertEqual(self.monitor.snapshot(38)["devices"][0]["state"], "warming_up")
        self.feed(99, now=38)
        self.assertEqual(self.monitor.snapshot(38)["devices"][0]["state"], "empty")

    def test_same_room_different_widths_and_rates(self):
        devices = [self.devices[0], Device("B", "Shelf", "Office")]
        monitor = RoomMonitor(devices, "simulated")
        slower = CSISimulator(seed=7, n_subcarriers=62, sample_rate_hz=10)
        other = slower.generate(Scenario.EMPTY_ROOM, 20) + slower.generate(Scenario.WALKING, 10, 20)
        fast = self.sim.generate(Scenario.EMPTY_ROOM, 30)
        for i, f in enumerate(fast):
            self.assertTrue(monitor.feed(replace(f, device_id="A"), "one", i/20))
            if i % 2 == 0:
                self.assertTrue(monitor.feed(replace(other[i//2], device_id="B"), "two", i/20))
            # A 100-frame window covers ten seconds for B. At 25s it still
            # contains the entry. By 30s it contains only walking samples.
            if i == 499:
                middle = monitor.snapshot(25)
                self.assertEqual([s['state'] for s in middle['devices']], ['empty', 'intrusion_alert'])
        data = monitor.snapshot(30)
        self.assertEqual([s['state'] for s in data['devices']], ['empty', 'movement'])
        self.assertEqual([s['frames'] for s in data['devices']], [600, 300])
        self.assertTrue(all(e["id"] == "B" for e in data["events"] if e["state"] == "movement"))

    def test_simultaneous_four_rooms(self):
        devices = self.devices + [Device("C", "Window", "Kitchen"), Device("D", "Sofa", "Living room")]
        monitor = RoomMonitor(devices, "simulated")
        for i, batch in enumerate(simulation(devices)):
            for frame in reversed(batch):
                self.assertTrue(monitor.feed(parse_frame(encode_frame(frame)), 'demo', i / 20))
            if i == 320:
                break
        result = monitor.snapshot(16)
        self.assertEqual(result["rejected"], 0)
        self.assertEqual([s['state'] for s in result['devices'][:4]],
                         ['empty', 'presence_still', 'movement', 'intrusion_alert'])
        self.assertEqual(result['events'][0]['room'], devices[3].room)
        self.assertTrue(all(e["source"] == "simulated" for e in result["events"]))

