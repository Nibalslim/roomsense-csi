#!/usr/bin/env python3
"""CLI demo for the RoomSense CSI.

SIMULATED DATA: by default every frame comes from the simulator in
``csi/simulator.py`` -- no WiFi hardware is read and no real room is being
monitored.  Output is labeled [SIMULATED] throughout.  Use ``--udp-port``
to instead consume real frames from an ESP32 running
``firmware/esp32_csi.ino`` (untested without hardware; see firmware/README.md).

Examples:
    python3 demo.py                      # full simulated timeline
    python3 demo.py --scenario intrusion
    python3 demo.py --scenario walking --seed 7 --duration 10
    python3 demo.py --udp-port 5500      # real ESP32 frames over UDP
"""

from __future__ import annotations

import argparse
import sys
from itertools import chain, islice

from csi import CSIDetector, CSISimulator, Scenario
from csi.alerts import AlertNotifier
from csi.detector import STEP_FRAMES, WINDOW_FRAMES, sliding_windows
from csi.esp32_receiver import UDPReceiver

# Disabled unless configured via environment (see README "Alert notifications").
NOTIFIER = AlertNotifier.from_env()

TIMELINE = [
    Scenario.EMPTY_ROOM,
    Scenario.PERSON_STILL,
    Scenario.WALKING,
    Scenario.INTRUSION,
    Scenario.DEVICE_ANOMALY,
    Scenario.EMPTY_ROOM,
]


def print_result(label: str, result) -> None:
    f = result.features
    print(
        f"  [{result.source.upper()}] {label:<16s} -> {result.classification.value:<16s} "
        f"score={result.anomaly_score:6.2f} shift={result.mean_shift:.3f} "
        f"rel_var={f.relative_variance:.5f} step={f.step_change:.3f} "
        f"rssi_shift={result.rssi_shift_db:+.1f} dB"
    )
    if result.event is not None:
        print(f"      EVENT: {result.event.message}")
        NOTIFIER.notify(result.classification.value, source=result.source,
                        score=result.anomaly_score,
                        message=result.event.message)


def run_simulated(scenarios: list[Scenario], seed: int, duration: float) -> int:
    print("=" * 72)
    print("[SIMULATED] RoomSense CSI demo -- simulated data only.")
    print("[SIMULATED] No hardware, no real room, no real detection results.")
    print("=" * 72)
    sim = CSISimulator(seed=seed)
    detector = CSIDetector()
    detector.calibrate(sim.generate(Scenario.EMPTY_ROOM, duration_s=10.0))
    print(f"[SIMULATED] Baseline calibrated on 10 s of empty-room simulation "
          f"(seed={seed}, 64 subcarriers, 20 Hz).\n")
    clock = 0.0
    for i, scenario in enumerate(scenarios):
        frames = sim.generate(scenario, duration_s=duration,
                              start_time=clock, seed_offset=i + 1)
        clock += duration
        print_result(scenario.value, detector.classify_window(frames))
    print(f"\n[SIMULATED] {len(detector.events)} event(s) emitted. "
          "All figures above describe the simulator, not a real space.")
    return 0


def run_udp(port: int, window_frames: int = WINDOW_FRAMES) -> int:
    step = min(STEP_FRAMES, window_frames)
    print(f"Listening for ESP32 CSI frames on UDP port {port} ...")
    print(f"First {2 * window_frames} frames are used as the baseline. Keep the room "
          "empty until calibration completes. Ctrl-C to stop.")
    detector = CSIDetector()
    try:
        with UDPReceiver(port=port) as receiver:
            stream = receiver.monitoring_frames()
            baseline = list(islice(stream, window_frames * 2))
            detector.calibrate(baseline)
            print(f"[{baseline[0].source.upper()}] Baseline calibrated. Monitoring...")
            # Seed the first window with the tail of the empty-room capture.
            frames = chain(baseline[len(baseline) - window_frames + step:], stream)
            for window in sliding_windows(frames, window_frames, step):
                print_result("UDP", detector.classify_window(window))
                detector.events.clear()  # Events have already been printed.
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", choices=[s.value for s in Scenario],
                        help="run one simulated scenario (default: full timeline)")
    parser.add_argument("--seed", type=int, default=42,
                        help="simulator seed / room profile (default 42)")
    parser.add_argument("--duration", type=float, default=5.0,
                        help="seconds per simulated scenario window (default 5)")
    parser.add_argument("--udp-port", type=int, default=None,
                        help="consume real ESP32 frames on this UDP port instead")
    args = parser.parse_args(argv)

    if args.udp_port is not None:
        return run_udp(args.udp_port)
    scenarios = [Scenario(args.scenario)] if args.scenario else TIMELINE
    return run_simulated(scenarios, seed=args.seed, duration=args.duration)


if __name__ == "__main__":
    sys.exit(main())
