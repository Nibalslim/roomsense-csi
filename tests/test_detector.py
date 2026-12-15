"""Detector tests: calibrate on simulated empty room, classify scenarios.

These verify the pipeline against the simulator's own ground truth. They
say nothing about real-world accuracy, which needs ESP32 hardware.
"""

import unittest

from csi.detector import Classification, CSIDetector
from csi.simulator import CSISimulator, Scenario

EXPECTED = {
    Scenario.EMPTY_ROOM: Classification.EMPTY,
    Scenario.PERSON_STILL: Classification.PRESENCE_STILL,
    Scenario.WALKING: Classification.MOVEMENT,
    Scenario.INTRUSION: Classification.INTRUSION_ALERT,
    Scenario.DEVICE_ANOMALY: Classification.DEVICE_ANOMALY,
}


def calibrated_detector(seed=42):
    sim = CSISimulator(seed=seed)
    detector = CSIDetector()
    detector.calibrate(sim.generate(Scenario.EMPTY_ROOM, duration_s=10.0))
    return sim, detector


class TestDetector(unittest.TestCase):
    def test_classifies_each_scenario(self):
        sim, detector = calibrated_detector()
        for scenario, expected in EXPECTED.items():
            with self.subTest(scenario=scenario.value):
                result = detector.classify_window(
                    sim.generate(scenario, seed_offset=1))
                self.assertEqual(result.classification, expected)

    def test_classifies_across_seeds_and_offsets(self):
        for seed in (1, 7, 123, 2026):
            sim, detector = calibrated_detector(seed=seed)
            for scenario, expected in EXPECTED.items():
                for offset in (1, 2, 3):
                    with self.subTest(seed=seed, scenario=scenario.value,
                                      offset=offset):
                        result = detector.classify_window(
                            sim.generate(scenario, seed_offset=offset))
                        self.assertEqual(result.classification, expected)

    def test_anomaly_score_low_for_empty_high_for_intrusion(self):
        sim, detector = calibrated_detector()
        empty = detector.classify_window(
            sim.generate(Scenario.EMPTY_ROOM, seed_offset=5))
        intrusion = detector.classify_window(
            sim.generate(Scenario.INTRUSION, seed_offset=5))
        self.assertLess(empty.anomaly_score, 1.0)
        self.assertGreater(intrusion.anomaly_score, 3.0)

    def test_events_emitted_and_labeled_simulated(self):
        sim, detector = calibrated_detector()
        detector.classify_window(sim.generate(Scenario.EMPTY_ROOM, seed_offset=1))
        result = detector.classify_window(
            sim.generate(Scenario.INTRUSION, seed_offset=1))
        self.assertIsNotNone(result.event)
        self.assertEqual(result.event.classification,
                         Classification.INTRUSION_ALERT)
        self.assertEqual(result.event.source, "simulated")
        self.assertIn("[SIMULATED]", result.event.message)
        self.assertGreaterEqual(len(detector.events), 2)

    def test_process_stream_windows(self):
        sim, detector = calibrated_detector()
        frames = (sim.generate(Scenario.EMPTY_ROOM, seed_offset=1)
                  + sim.generate(Scenario.WALKING, seed_offset=1,
                                 start_time=5.0))
        results = detector.process_stream(frames, window_frames=100)
        self.assertEqual([r.classification for r in results],
                         [Classification.EMPTY, Classification.MOVEMENT])

    def test_exit_transition_is_not_intrusion(self):
        # Regression (found by verify_simulation.py): step_change is
        # unsigned, so a person leaving used to alert like an entry.
        sim, detector = calibrated_detector()
        frames = (sim.generate(Scenario.WALKING, duration_s=2.5, seed_offset=1)
                  + sim.generate(Scenario.EMPTY_ROOM, duration_s=2.5,
                                 start_time=2.5, seed_offset=2))
        result = detector.classify_window(frames)
        self.assertNotEqual(result.classification,
                            Classification.INTRUSION_ALERT)
        self.assertGreater(result.start_shift, result.end_shift)

    def test_device_onset_is_not_intrusion(self):
        sim, detector = calibrated_detector()
        frames = (sim.generate(Scenario.EMPTY_ROOM, duration_s=2.5, seed_offset=1)
                  + sim.generate(Scenario.DEVICE_ANOMALY, duration_s=2.5,
                                 start_time=2.5, seed_offset=2))
        result = detector.classify_window(frames)
        self.assertNotEqual(result.classification,
                            Classification.INTRUSION_ALERT)

    def test_entry_transition_is_intrusion(self):
        sim, detector = calibrated_detector()
        frames = (sim.generate(Scenario.EMPTY_ROOM, duration_s=2.5, seed_offset=1)
                  + sim.generate(Scenario.WALKING, duration_s=2.5,
                                 start_time=2.5, seed_offset=2))
        result = detector.classify_window(frames)
        self.assertEqual(result.classification,
                         Classification.INTRUSION_ALERT)
        self.assertLess(result.start_shift, result.end_shift)

    def test_uncalibrated_detector_refuses(self):
        sim = CSISimulator(seed=42)
        with self.assertRaises(RuntimeError):
            CSIDetector().classify_window(sim.generate(Scenario.EMPTY_ROOM))

    def test_calibration_needs_enough_frames(self):
        sim = CSISimulator(seed=42)
        with self.assertRaises(ValueError):
            CSIDetector().calibrate(
                sim.generate(Scenario.EMPTY_ROOM, duration_s=0.2))


if __name__ == "__main__":
    unittest.main()
