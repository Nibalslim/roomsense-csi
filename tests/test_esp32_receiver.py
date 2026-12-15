"""ESP32 receiver tests with mock sockets/streams (no hardware)."""

import io
import json
import unittest

from csi.detector import Classification, CSIDetector
from csi.esp32_receiver import (FrameParseError, SerialReceiver, UDPReceiver,
                                encode_frame, parse_frame)
from csi.simulator import CSISimulator, Scenario


def sample_payload(**overrides):
    payload = {
        "timestamp": 1234.5,
        "amplitudes": [10.0 + i * 0.1 for i in range(64)],
        "phases": [0.01 * i for i in range(64)],
        "rssi": -47,
    }
    payload.update(overrides)
    return payload


class FakeSocket:
    """Minimal stand-in for a UDP socket: serves queued datagrams."""

    def __init__(self, datagrams):
        self._datagrams = list(datagrams)
        self.timeout = None
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def recvfrom(self, _bufsize):
        return self._datagrams.pop(0), ("192.168.1.50", 5500)

    def close(self):
        self.closed = True


class TestParseFrame(unittest.TestCase):
    def test_parses_bytes_str_and_dict(self):
        payload = sample_payload()
        for data in (json.dumps(payload).encode(), json.dumps(payload), payload):
            frame = parse_frame(data)
            self.assertEqual(frame.n_subcarriers, 64)
            self.assertEqual(frame.rssi, -47.0)
            self.assertEqual(frame.source, "esp32")  # default for hardware

    def test_extra_fields_ignored(self):
        frame = parse_frame(sample_payload(channel=6, seq=99, mac="aa:bb"))
        self.assertEqual(frame.timestamp, 1234.5)

    def test_rejects_garbage(self):
        for bad in (b"not json", b"", "[]", json.dumps({"timestamp": 1}),
                    json.dumps(sample_payload(amplitudes=[1.0], phases=[0.1, 0.2])),
                    json.dumps(sample_payload(amplitudes=[-1.0] * 64))):
            with self.assertRaises(FrameParseError, msg=repr(bad)[:60]):
                parse_frame(bad)

    def test_round_trip(self):
        original = CSISimulator(seed=1).generate(Scenario.EMPTY_ROOM)[0]
        parsed = parse_frame(encode_frame(original))
        self.assertEqual(parsed.source, "simulated")  # label survives the wire
        self.assertAlmostEqual(parsed.rssi, original.rssi)


class TestUDPReceiver(unittest.TestCase):
    def test_recv_one_with_mock_socket(self):
        sock = FakeSocket([json.dumps(sample_payload()).encode()])
        with UDPReceiver(sock=sock) as receiver:
            frame = receiver.recv_one(timeout_s=1.0)
        self.assertEqual(frame.source, "esp32")
        self.assertEqual(sock.timeout, 1.0)
        self.assertTrue(sock.closed)


class TestSerialReceiver(unittest.TestCase):
    def test_frames_from_mock_stream_skips_blanks(self):
        lines = b"\n" + json.dumps(sample_payload()).encode() + b"\n\n" \
            + json.dumps(sample_payload(timestamp=1235.0)).encode() + b"\n"
        receiver = SerialReceiver(stream=io.BytesIO(lines))
        frames = list(receiver.frames())
        self.assertEqual([f.timestamp for f in frames], [1234.5, 1235.0])

    def test_frames_from_iterable(self):
        receiver = SerialReceiver(stream=[json.dumps(sample_payload())])
        self.assertEqual(receiver.recv_one().rssi, -47.0)

    def test_requires_port_or_stream(self):
        with self.assertRaises(ValueError):
            SerialReceiver()


class TestReceiverFeedsPipeline(unittest.TestCase):
    def test_mock_udp_frames_classify_like_simulated(self):
        """Frames arriving via the receiver drive the same detector."""
        sim = CSISimulator(seed=42)
        detector = CSIDetector()
        detector.calibrate(sim.generate(Scenario.EMPTY_ROOM, duration_s=10.0))
        datagrams = [encode_frame(f)
                     for f in sim.generate(Scenario.INTRUSION, seed_offset=1)]
        receiver = UDPReceiver(sock=FakeSocket(datagrams))
        frames = [receiver.recv_one() for _ in datagrams]
        result = detector.classify_window(frames)
        self.assertEqual(result.classification, Classification.INTRUSION_ALERT)
        # Simulated origin is preserved through the wire format.
        self.assertEqual(result.event.source, "simulated")


if __name__ == "__main__":
    unittest.main()
