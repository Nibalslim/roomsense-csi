"""Compare four interleaved simulated sensors with independent detector runs."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import replace
import json
import socket

from csi import CSIDetector, UDPReceiver
from csi.detector import sliding_windows, STEP_FRAMES, WINDOW_FRAMES
from csi.rooms import CALIBRATION, Device, RoomMonitor
from csi.esp32_receiver import encode_frame, parse_frame
from verify_simulation import build_timeline

# All streams share an arrival clock. Stagger the activity and device clocks
# to catch accidental use of one sensor's samples or timestamps in another.
FIXTURES = [
    (Device("CSI-01", "Sofa", "Living room"), 42, 0),
    (Device("CSI-02", "Counter", "Kitchen"), 7, 20),
    (Device("CSI-03", "Front door", "Hallway"), 123, 40),
    (Device("CSI-04", "Desk", "Office"), 2026, 60),
]


def run(loopback=False):
    streams = []
    expected = {}
    summary = []
    for index, (device, seed, delay) in enumerate(FIXTURES):
        frames = build_timeline(seed)
        if delay:
            frames = frames[:delay*20] + frames[:-delay*20]
        stream = [replace(f, timestamp=index * 1000 + i / 20, device_id=device.id)
                  for i, f in enumerate(frames)]
        streams.append(stream)
        reference = CSIDetector()
        reference.calibrate(stream[:CALIBRATION])
        expected[device.id] = {}
        alerts = []
        start = CALIBRATION - WINDOW_FRAMES + STEP_FRAMES
        for window in sliding_windows(stream[start:]):
            result = reference.classify_window(window)
            t = round(window[-1].timestamp - index * 1000, 2)
            expected[device.id][t] = (result.classification.value, round(result.anomaly_score, 3))
            if result.classification == "intrusion_alert":
                alerts.append(t)
        onset = 450 + delay
        first = next((t for t in alerts if onset <= t < onset + 10), None)
        if first is None:
            raise AssertionError(f"Missing scripted entry for {device.id}")
        summary.append(dict(room=device.room, device_id=device.id, seed=seed,
                            scripted_entry_s=onset, alert_s=first,
                            latency_s=round(first - onset, 2)))
    monitor = RoomMonitor([d for d, _, _ in FIXTURES], source="simulated")
    comparisons = 0
    with ExitStack() as stack:
        if loopback:
            rx = stack.enter_context(UDPReceiver(host="127.0.0.1", port=0))
            address = rx.address
            senders = [stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                       for _ in streams]
        for i, batch in enumerate(zip(*streams)):
            now = i / 20
            for j, frame in enumerate(batch):
                payload = encode_frame(frame)
                if loopback:
                    senders[j].sendto(payload, address)
                    received, peer = rx.recv_with_peer(timeout_s=2)
                else:
                    received, peer = parse_frame(payload), f"test-{j}"
                if not monitor.feed(received, peer, now):
                    raise AssertionError(f"Rejected {frame.device_id} at {now}")
            if i + 1 > CALIBRATION and (i + 1 - CALIBRATION) % STEP_FRAMES == 0:
                snapshot = monitor.snapshot(now)
                for row, (device, _, _) in zip(snapshot["devices"], FIXTURES):
                    pair = (row["state"], row["score"])
                    if (row["room"] != device.room or row["id"] != device.id
                            or expected[device.id][now] != pair):
                        raise AssertionError(f"Routing mismatch for {device.id} at {now}")
                    comparisons += 1
    if comparisons != sum(len(v) for v in expected.values()):
        raise AssertionError("Missing decisions")
    return dict(source="simulated", transport="UDP loopback" if loopback else "in memory",
                duration_s=600, frames=sum(map(len, streams)), rejected=monitor.rejected,
                decisions_matching_isolated_runs=comparisons, sensors=summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loopback", action="store_true", help="use local UDP sockets")
    print(json.dumps(run(parser.parse_args().loopback), indent=2))

