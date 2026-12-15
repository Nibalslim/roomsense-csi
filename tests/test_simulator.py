"""Simulator tests. All data here is SIMULATED by construction."""

import unittest

import numpy as np

from csi.processing import extract_features
from csi.simulator import CSISimulator, Scenario, generate_scenario


class TestSimulator(unittest.TestCase):
    def test_frame_format(self):
        frames = generate_scenario(Scenario.EMPTY_ROOM, duration_s=2.0)
        self.assertEqual(len(frames), 40)  # 20 Hz * 2 s
        for frame in frames:
            self.assertEqual(frame.n_subcarriers, 64)
            self.assertEqual(frame.amplitudes.shape, (64,))
            self.assertEqual(frame.phases.shape, (64,))
            self.assertTrue(np.all(frame.amplitudes > 0))
            self.assertTrue(np.all(np.abs(frame.phases) <= np.pi))
            self.assertEqual(frame.source, "simulated")
        timestamps = [f.timestamp for f in frames]
        self.assertEqual(timestamps, sorted(timestamps))

    def test_deterministic_same_seed(self):
        a = CSISimulator(seed=42).generate(Scenario.WALKING, seed_offset=3)
        b = CSISimulator(seed=42).generate(Scenario.WALKING, seed_offset=3)
        for fa, fb in zip(a, b):
            np.testing.assert_array_equal(fa.amplitudes, fb.amplitudes)
            np.testing.assert_array_equal(fa.phases, fb.phases)
            self.assertEqual(fa.rssi, fb.rssi)

    def test_different_seed_or_offset_differs(self):
        base = CSISimulator(seed=42).generate(Scenario.EMPTY_ROOM)
        other_seed = CSISimulator(seed=43).generate(Scenario.EMPTY_ROOM)
        other_offset = CSISimulator(seed=42).generate(
            Scenario.EMPTY_ROOM, seed_offset=1)
        self.assertFalse(np.allclose(base[0].amplitudes, other_seed[0].amplitudes))
        self.assertFalse(np.allclose(base[0].amplitudes, other_offset[0].amplitudes))

    def test_scenario_statistics_differ(self):
        sim = CSISimulator(seed=42)
        feats = {sc: extract_features(sim.generate(sc, seed_offset=1))
                 for sc in Scenario}
        # Movement scenarios are far more variable than quiet ones.
        self.assertGreater(feats[Scenario.WALKING].relative_variance,
                           20 * feats[Scenario.EMPTY_ROOM].relative_variance)
        self.assertGreater(feats[Scenario.INTRUSION].relative_variance,
                           20 * feats[Scenario.PERSON_STILL].relative_variance)
        # Only intrusion contains a large within-window step.
        self.assertGreater(feats[Scenario.INTRUSION].step_change, 0.09)
        for sc in (Scenario.EMPTY_ROOM, Scenario.PERSON_STILL,
                   Scenario.WALKING, Scenario.DEVICE_ANOMALY):
            self.assertLess(feats[sc].step_change, 0.09, sc)
        # Device anomaly: stronger signal; people weaken it.
        self.assertGreater(feats[Scenario.DEVICE_ANOMALY].mean_rssi,
                           feats[Scenario.EMPTY_ROOM].mean_rssi + 3.5)
        self.assertLess(feats[Scenario.PERSON_STILL].mean_rssi,
                        feats[Scenario.EMPTY_ROOM].mean_rssi)
        # Still person: breathing band dominates the spectrum.
        self.assertGreater(feats[Scenario.PERSON_STILL].breathing_band_ratio, 0.5)
        self.assertGreater(feats[Scenario.WALKING].motion_band_ratio, 0.5)

    def test_unknown_scenario_rejected(self):
        with self.assertRaises(ValueError):
            generate_scenario("ghost")


if __name__ == "__main__":
    unittest.main()
