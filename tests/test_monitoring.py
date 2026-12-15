"""Regression checks for streaming, verification, and the firmware wire format."""

import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from csi import CSIDetector, CSISimulator, Scenario
from csi.esp32_receiver import FrameParseError, SerialReceiver, UDPReceiver, encode_frame, parse_frame
from demo import run_udp
from verify_simulation import build_timeline, score


class TestMonitoring(unittest.TestCase):
    def test_demo_catches_both_entries_on_verification_timeline(self):
        # Use actual encoded UDP frames and the CLI's own calibration and cadence.
        frames = iter(build_timeline(42))
        def recv(_size):
            try:
                return encode_frame(next(frames)), ("127.0.0.1", 5500)
            except StopIteration:
                raise KeyboardInterrupt

        alerts = []
        def record(label, result):
            if result.classification == "intrusion_alert":
                alerts.append(result.event.timestamp)
            self.assertEqual(result.source, "simulated")
            self.assertEqual(result.to_dict()["source"], "simulated")

        with patch("csi.esp32_receiver.socket.socket") as sock, \
                patch("demo.print_result", side_effect=record) as output, \
                redirect_stdout(io.StringIO()):
            sock.return_value.recvfrom.side_effect = recv
            self.assertEqual(run_udp(5500), 0)
        self.assertEqual(output.call_count, (12000 - 200) // 10)
        self.assertAlmostEqual(alerts[0], 121.95)
        self.assertAlmostEqual(next(t for t in alerts if t >= 450), 452.45)
        self.assertTrue(all(120 <= t < 130 or 450 <= t < 455 for t in alerts))

    def test_nonfinite_or_unknown_source_rejected(self):
        sample = CSISimulator().generate(Scenario.EMPTY_ROOM)[0].to_dict()
        for key, value in [("rssi", float("inf")), ("timestamp", float("nan")),
                           ("phases", [None] * 64), ("amplitudes", [float("nan")] * 64),
                           ("source", "made-up")]:
            with self.subTest(field=key), self.assertRaises(FrameParseError):
                parse_frame(json.dumps({**sample, key: value}))

    def test_monitoring_skips_bad_frames_and_format_changes(self):
        first, last = CSISimulator().generate(Scenario.EMPTY_ROOM)[:2]
        other = CSISimulator(n_subcarriers=32).generate(Scenario.EMPTY_ROOM)[0]
        with patch("csi.esp32_receiver.socket.socket") as sock:
            payloads = [encode_frame(first), b"incomplete", encode_frame(other),
                        json.dumps({**first.to_dict(), "source": "esp32"}), encode_frame(last)]
            sock.return_value.recvfrom.side_effect = [(d, None) for d in payloads]
            with UDPReceiver() as rx, self.assertLogs(level="WARNING") as log:
                stream = rx.monitoring_frames()
                self.assertEqual(next(stream).timestamp, first.timestamp)
                self.assertEqual(next(stream).timestamp, last.timestamp)
            self.assertEqual(len(log.output), 3)

    def test_serial_recv_one_advances_iterable(self):
        a, b = CSISimulator().generate(Scenario.EMPTY_ROOM)[:2]
        rx = SerialReceiver(stream=[encode_frame(a), encode_frame(b)])
        self.assertEqual(rx.recv_one().timestamp, a.timestamp)
        self.assertEqual(rx.recv_one().timestamp, b.timestamp)

    def test_calibration_source_preserved(self):
        sim = CSISimulator()
        det = CSIDetector()
        det.calibrate(sim.generate(Scenario.EMPTY_ROOM))
        frames = [parse_frame({**f.to_dict(), "source": "esp32"})
                  for f in sim.generate(Scenario.WALKING)]
        result = det.classify_window(frames)
        self.assertEqual(result.event.source, "simulated")
        self.assertIn("[SIMULATED]", result.event.message)

    def test_score_reports_grace_and_all_decisions_separately(self):
        ds = [dict(t=t, classification=c, ground_truth=truth, anomaly_score=0.0)
              for t, c, truth in [(40, "empty", "empty"), (121, "empty", "person enters"),
                                  (126, "movement", "person enters"),
                                  (135, "intrusion_alert", "person still")]]
        metrics = score(ds)
        self.assertEqual(metrics["correct_all"], 2)
        self.assertEqual(metrics["overall_accuracy_all"], 0.5)
        self.assertEqual(metrics["scored_decisions"], 3)
        # An alert in a later segment must not count as the first entry.
        self.assertIsNone(metrics["latencies"][1]["latency_s"])

    @unittest.skipUnless(shutil.which("g++"), "host C++ compiler unavailable")
    def test_firmware_encoder_round_trip(self):
        firmware = Path(__file__).resolve().parents[1] / "firmware"
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "check_encoder"
            subprocess.run(["g++", "-std=c++11", "-I", str(firmware), "-x", "c++",
                            "-", "-o", str(binary)], check=True, text=True, input=r"""
#include "frame_json.h"
#include <cassert>
#include <initializer_list>
int main() {
    Capture c = {12345678, -47, {}};
    char out[UDP_PAYLOAD_LIMIT + 1];
    assert(!encodeFrame(c, out, 30, "CSI-03"));
    assert(!encodeFrame(c, out, sizeof out, "bad ID"));
    for (int value : {-128, 0, 127}) {
        for (auto& x : c.iq) x = value;
        size_t length = encodeFrame(c, out, sizeof out, "CSI-03");
        assert(length > 0 && length <= UDP_PAYLOAD_LIMIT);
        puts(out);
    }
}
""")
            lines = subprocess.check_output([str(binary)]).splitlines()
        self.assertEqual(len(lines), 3)
        for line, value in zip(lines, (-128, 0, 127)):
            self.assertLessEqual(len(line), 1460)
            frame = parse_frame(line)
            self.assertAlmostEqual(frame.amplitudes[0], abs(value) * 2**0.5, places=3)
            self.assertAlmostEqual(frame.phases[0], {-128: -2.3562, 0: 0, 127: 0.7854}[value], places=4)
            self.assertAlmostEqual(frame.timestamp, 12.345678)
            self.assertEqual(frame.n_subcarriers, 62)
            self.assertEqual(frame.device_id, "CSI-03")
            self.assertEqual(frame.rssi, -47)
            self.assertEqual(frame.source, "esp32")
