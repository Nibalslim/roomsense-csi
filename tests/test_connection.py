"""Connection state machine: not_connected -> connecting -> calibrating
-> connected_live -> degraded -> disconnected -> reconnect.

All radio data is synthetic; arrival times are a fake clock, exactly the
way the receiver feeds local monotonic time into RoomMonitor.
"""
from dataclasses import replace
import unittest

from csi import CSISimulator, Scenario
from csi.connection import system_status
from csi.rooms import Device, RoomMonitor
from rooms import ConsoleReporter


class TestConnectionLifecycle(unittest.TestCase):
    def setUp(self):
        self.devices = [Device("A", "Desk", "Office"),
                        Device("B", "Door", "Hall")]
        self.events = []
        self.monitor = RoomMonitor(self.devices, "simulated",
                                   on_event=self.events.append,
                                   started_at=0.0)
        self.frames = CSISimulator(seed=42).generate(
            Scenario.EMPTY_ROOM, duration_s=60)
        self.index = 0

    def feed(self, count=1, at=None, step=0.05, key="A"):
        """Feed `count` frames for a device starting at fake time `at`."""
        now = at
        for _ in range(count):
            frame = replace(self.frames[self.index], device_id=key)
            self.index += 1
            self.assertTrue(self.monitor.feed(frame, "sender", now))
            now += step
        return now - step  # arrival time of the last frame

    def device(self, now, key="A"):
        snap = self.monitor.snapshot(now)
        return next(d for d in snap["devices"] if d["id"] == key), snap

    def connection_events(self, key="A"):
        return [(e["previous_state"], e["connection_state"])
                for e in self.events
                if e["kind"] == "connection" and e["id"] == key]

    def test_full_lifecycle_and_reconnect(self):
        # Never seen: explicitly not connected, time-in-state ticking.
        row, snap = self.device(2.0)
        self.assertEqual(row["connection_state"], "not_connected")
        self.assertEqual(row["time_in_state_s"], 2.0)
        self.assertIsNone(row["last_frame_age_s"])
        self.assertFalse(row["ever_connected"])
        self.assertEqual(snap["system"]["state"], "not_connected")

        # First frames: connecting until the stream is stable.
        self.feed(3, at=2.0)
        row, _ = self.device(2.1)
        self.assertEqual(row["connection_state"], "connecting")
        self.assertTrue(row["ever_connected"])

        # Stable stream, baseline still building: calibrating.
        self.feed(50, at=2.15)
        row, snap = self.device(4.6)
        self.assertEqual(row["connection_state"], "calibrating")
        self.assertEqual(snap["system"]["state"], "calibrating")
        self.assertGreater(row["frames_per_second"], 15)

        # Calibration completes (200 frames): connected and live.
        last = self.feed(160, at=4.65)
        row, snap = self.device(last)
        self.assertEqual(row["connection_state"], "connected_live")
        self.assertEqual(row["state"], "empty")
        # B never connected, so the system is not fully live.
        self.assertEqual(snap["system"]["state"], "degraded")
        self.assertEqual(snap["system"]["live"], 1)
        self.assertEqual(snap["system"]["counts"]["not_connected"], 1)

        # Frames slow to a trickle: degraded, not yet disconnected.
        slow_at = last + 3.0  # 3 s gap: past degraded, under heartbeat
        row, _ = self.device(slow_at)
        self.assertEqual(row["connection_state"], "degraded")
        self.assertEqual(row["last_frame_age_s"], 3.0)
        last = self.feed(3, at=slow_at, step=1.0)  # 1 fps keeps it degraded
        row, _ = self.device(last)
        self.assertEqual(row["connection_state"], "degraded")

        # Healthy rate again: recovers to live (hysteresis).
        last = self.feed(60, at=last + 0.05)
        row, _ = self.device(last)
        self.assertEqual(row["connection_state"], "connected_live")

        # Silence past the heartbeat: disconnected, baseline kept.
        row, snap = self.device(last + 5.0)
        self.assertEqual(row["connection_state"], "disconnected")
        self.assertEqual(row["state"], "offline")
        self.assertTrue(row["calibrated"])
        self.assertEqual(row["last_frame_age_s"], 5.0)

        # Board returns: connecting again, then live once the window
        # refills — no recalibration needed.
        back = last + 30.0
        self.feed(3, at=back)
        row, _ = self.device(back + 0.1)
        self.assertEqual(row["connection_state"], "connecting")
        self.assertEqual(row["reconnects"], 1)
        last = self.feed(120, at=back + 0.15)
        row, _ = self.device(last)
        self.assertEqual(row["connection_state"], "connected_live")
        self.assertEqual(row["state"], "empty")

        self.assertEqual(self.connection_events(), [
            ("not_connected", "connecting"),
            ("connecting", "calibrating"),
            ("calibrating", "connected_live"),
            ("connected_live", "degraded"),
            ("degraded", "connected_live"),
            ("connected_live", "disconnected"),
            ("disconnected", "connecting"),
            ("connecting", "connected_live"),
        ])

    def test_disconnect_during_calibration_and_partial_system(self):
        self.feed(30, at=0.0)                      # A calibrating
        self.feed(260, at=0.0, key="B")            # B live
        row, snap = self.device(12.9, key="B")
        self.assertEqual(row["connection_state"], "connected_live")
        # A silent since 1.45 s: disconnected before ever going live.
        row, snap = self.device(12.9, key="A")
        self.assertEqual(row["connection_state"], "disconnected")
        self.assertEqual(snap["system"]["state"], "degraded")
        self.assertEqual(snap["system"]["counts"]["disconnected"], 1)

    def test_system_status_derivation(self):
        self.assertEqual(system_status([])["state"], "not_connected")
        self.assertEqual(system_status(["not_connected"] * 2)["state"],
                         "not_connected")
        self.assertEqual(system_status(["connected_live"] * 2)["state"],
                         "connected_live")
        self.assertEqual(system_status(["disconnected"] * 2)["state"],
                         "disconnected")
        self.assertEqual(system_status(["connecting", "not_connected"])["state"],
                         "connecting")
        self.assertEqual(system_status(["calibrating", "connecting"])["state"],
                         "calibrating")
        self.assertEqual(system_status(["connected_live", "disconnected"])["state"],
                         "degraded")
        self.assertEqual(system_status(["degraded", "disconnected"])["state"],
                         "degraded")


class TestConsoleConnectionLogs(unittest.TestCase):
    def test_transitions_are_logged_in_plain_language(self):
        devices = [Device("CSI-01", "Sofa", "Living room")]
        lines = []
        reporter = ConsoleReporter(devices, live=True, emit=lines.append)
        monitor = RoomMonitor(devices, "esp32", on_event=reporter.on_event,
                              started_at=0.0)
        frames = CSISimulator(seed=7).generate(Scenario.EMPTY_ROOM,
                                               duration_s=30)
        for i, frame in enumerate(frames[:260]):
            monitor.feed(replace(frame, source="esp32", device_id="CSI-01"),
                         "192.168.1.50", i / 20)
        monitor.snapshot(13.0 + 3.0)   # degraded (3 s silence)
        monitor.snapshot(13.0 + 6.0)   # disconnected (heartbeat passed)
        text = "\n".join(lines)
        self.assertIn("connecting — first frames arriving", text)
        self.assertIn("connected · calibrating", text)
        self.assertIn("connected · live", text)
        self.assertIn("connection degraded", text)
        self.assertIn("disconnected — no frames", text)


if __name__ == "__main__":
    unittest.main()
