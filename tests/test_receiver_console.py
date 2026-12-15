"""First-run console narration: waiting -> connected -> live, fps status.

Loopback UDP is blocked in some sandboxes, so the live loop is exercised
with a fake receiver feeding real simulator frames (relabeled esp32, the
way firmware frames arrive) through the real RoomMonitor.
"""
from dataclasses import replace
import socket
import unittest
from unittest.mock import patch

from csi import CSISimulator, Scenario
from csi.esp32_receiver import FrameParseError
from csi.rooms import Device, RoomMonitor
import rooms
from rooms import ConsoleReporter


class TestConsoleReporter(unittest.TestCase):
    def setUp(self):
        self.devices = [Device("CSI-01", "Sofa", "Living room"),
                        Device("CSI-02", "Counter", "Kitchen")]
        self.lines: list[str] = []
        self.reporter = ConsoleReporter(self.devices, live=True,
                                        emit=self.lines.append)

    def event(self, device_id="CSI-01", state="calibrating"):
        d = next(d for d in self.devices if d.id == device_id)
        return {"id": d.id, "name": d.name, "room": d.room, "state": state,
                "source": "esp32", "score": None}

    def test_live_banner_says_waiting_and_where_to_point_the_board(self):
        self.reporter.banner(5500, "http://127.0.0.1:8765/")
        text = "\n".join(self.lines)
        self.assertIn("LIVE mode", text)
        self.assertIn("UDP port 5500", text)
        self.assertIn("Waiting for ESP32", text)
        self.assertIn("CSI-01", text)

    def test_simulation_banner_is_labeled(self):
        reporter = ConsoleReporter(self.devices, live=False,
                                   emit=self.lines.append)
        reporter.banner(None, "http://127.0.0.1:8765/")
        text = "\n".join(self.lines)
        self.assertIn("SIMULATION", text)
        self.assertIn("--simulate", text)

    def test_first_frame_announces_connection_once(self):
        self.reporter.on_event(self.event(state="calibrating"))
        self.reporter.on_event(self.event(state="calibrating"))
        connected = [l for l in self.lines if "device connected" in l]
        self.assertEqual(len(connected), 1)
        self.assertIn("keep the room empty", connected[0])

    def test_state_changes_are_plain_language(self):
        self.reporter.on_event(self.event(state="empty"))
        self.reporter.on_event(self.event(state="intrusion_alert"))
        self.reporter.on_event(self.event(state="offline"))
        text = "\n".join(self.lines)
        self.assertIn("live — room empty", text)
        self.assertIn("INTRUSION ALERT", text)
        self.assertIn("offline", text)

    def test_rejected_hint_is_throttled(self):
        self.reporter.rejected("frames from 'CSI-99'", now=100.0)
        self.reporter.rejected("frames from 'CSI-99'", now=101.0)
        self.reporter.rejected("frames from 'CSI-99'", now=200.0)
        hints = [l for l in self.lines if "Ignoring" in l]
        self.assertEqual(len(hints), 2)
        self.assertIn("DEVICE_ID", hints[0])

    def test_status_line_reports_states_and_fps(self):
        snap = {"devices": [
                    {"id": "CSI-01", "state": "empty", "frames": 1000,
                     "buffered": 100},
                    {"id": "CSI-02", "state": "waiting", "frames": 0,
                     "buffered": 0}],
                "calibration_frames": 200, "rejected": 3}
        self.assertIsNone(self.reporter.status_line(snap, now=0.0))
        snap["devices"][0]["frames"] = 1200  # +200 frames in 10 s
        line = self.reporter.status_line(snap, now=10.0)
        self.assertIn("CSI-01: live — room empty", line)
        self.assertIn("CSI-02: waiting", line)
        self.assertIn("20 frames/s", line)
        self.assertIn("3 rejected", line)
        # Too soon for another line.
        self.assertIsNone(self.reporter.status_line(snap, now=12.0))


class FakeReceiver:
    """Stands in for UDPReceiver: scripted frames, then Ctrl+C."""

    script: list = []

    def __init__(self, port=None):
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def recv_with_peer(self, timeout_s=None):
        if not self.script:
            raise KeyboardInterrupt
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, "192.168.1.50"


class TestRunLive(unittest.TestCase):
    def test_live_loop_connects_calibrates_and_goes_live(self):
        devices = [Device("CSI-01", "Sofa", "Living room")]
        lines: list[str] = []
        reporter = ConsoleReporter(devices, live=True, emit=lines.append)
        monitor = RoomMonitor(devices, "esp32", on_event=reporter.on_event)
        frames = CSISimulator(seed=7).generate(Scenario.EMPTY_ROOM,
                                               duration_s=20)
        script = [socket.timeout()]  # idle tick while waiting
        script += [replace(f, source="esp32", device_id="CSI-01")
                   for f in frames[:260]]
        script.append(FrameParseError("junk"))
        script.append(replace(frames[300], source="esp32",
                              device_id="CSI-99"))  # unknown board
        FakeReceiver.script = list(script)
        with patch.object(rooms, "UDPReceiver", FakeReceiver):
            with self.assertRaises(KeyboardInterrupt):
                rooms.run_live(monitor, reporter, 5500)
        text = "\n".join(lines)
        self.assertIn("device connected", text)
        self.assertIn("calibrated — collecting samples", text)
        self.assertIn("live — room empty", text)
        self.assertIn("Ignoring a datagram", text)
        self.assertIn("CSI-99", text)
        snap = monitor.snapshot(10_000.0)
        self.assertEqual(snap["devices"][0]["frames"], 260)
        self.assertGreaterEqual(snap["rejected"], 2)


if __name__ == "__main__":
    unittest.main()
