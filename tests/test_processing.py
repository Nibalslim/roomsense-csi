"""Preprocessing tests: phase sanitisation, outliers, features."""

import unittest

import numpy as np

from csi.processing import (extract_features, normalize_amplitudes,
                            remove_outliers, sanitize_phase)
from csi.simulator import CSIFrame, CSISimulator, Scenario


class TestProcessing(unittest.TestCase):
    def test_constant_carrier_does_not_join_nonadjacent_channels(self):
        frames = [CSIFrame(i / 20, [10 + i, 5, 10 + i], np.zeros(3), -45)
                  for i in range(10)]
        self.assertEqual(extract_features(frames).adjacent_correlation, 0.0)

    def test_fft_frequency_on_regular_and_jittered_captures(self):
        t = np.arange(400) / 20.0
        for hz in (0.25, 1.1):
            for times in (t, t + 0.015 * np.sin(3 * t)):
                frames = [CSIFrame(float(s), [20 + np.sin(2*np.pi*hz*s)], [0], -45)
                          for s in times]
                features = extract_features(frames)
                self.assertAlmostEqual(features.dominant_frequency_hz, hz, places=2)
                power = (features.breathing_band_ratio if hz < 0.5
                         else features.motion_band_ratio)
                self.assertGreater(power, 0.99)

    def test_invalid_clock_does_not_produce_a_spectrum(self):
        frames = CSISimulator().generate(Scenario.PERSON_STILL)
        frames[10], frames[11] = frames[11], frames[10]
        features = extract_features(frames)
        self.assertEqual(features.dominant_frequency_hz, 0)
        self.assertEqual(features.breathing_band_ratio, 0)

    def test_sanitize_phase_removes_linear_slope(self):
        k = np.arange(64)
        slope = 0.3 * k  # wraps many times
        ripple = 0.2 * np.sin(2 * np.pi * 3 * k / 63)
        wrapped = (slope + ripple + np.pi) % (2 * np.pi) - np.pi
        cleaned = sanitize_phase(np.tile(wrapped, (5, 1)))
        # After sanitisation only the (detrended) ripple remains: small range.
        self.assertLess(np.ptp(cleaned), 1.0)
        np.testing.assert_allclose(cleaned[0], cleaned[1])

    def test_remove_outliers_clips_spikes_not_signal(self):
        rng = np.random.default_rng(0)
        amp = 20.0 + rng.normal(0, 0.3, size=(100, 64))
        amp[50, 10] = 500.0   # single-frame spike
        amp[51, 20] = -300.0
        cleaned = remove_outliers(amp)
        self.assertLess(cleaned[50, 10], 30.0)
        self.assertGreater(cleaned[51, 20], 10.0)
        # Ordinary samples pass through essentially untouched.
        np.testing.assert_allclose(cleaned[:40], amp[:40])

    def test_normalize_amplitudes(self):
        amp = np.array([[10.0, 20.0, 30.0], [5.0, 5.0, 5.0]])
        normed = normalize_amplitudes(amp)
        np.testing.assert_allclose(normed.mean(axis=1), [1.0, 1.0])

    def test_features_handle_noisy_outlier_frames(self):
        sim = CSISimulator(seed=42)
        frames = sim.generate(Scenario.EMPTY_ROOM, seed_offset=1)
        # Corrupt a few frames with huge spikes; features must stay sane.
        for i in (10, 55):
            bad_amp = frames[i].amplitudes.copy()
            bad_amp[::7] *= 50.0
            frames[i] = CSIFrame(frames[i].timestamp, bad_amp,
                                 frames[i].phases, frames[i].rssi,
                                 source="simulated")
        feats = extract_features(frames)
        self.assertTrue(np.isfinite(feats.relative_variance))
        self.assertLess(feats.relative_variance, 0.01)
        self.assertEqual(feats.n_frames, 100)
        self.assertAlmostEqual(feats.sample_rate_hz, 20.0, places=1)

    def test_extract_features_rejects_empty(self):
        with self.assertRaises(ValueError):
            extract_features([])


if __name__ == "__main__":
    unittest.main()
