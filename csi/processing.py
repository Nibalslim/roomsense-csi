"""CSI preprocessing and feature extraction.

Works identically on simulated frames and on real ESP32 frames: both arrive
as :class:`~csi.simulator.CSIFrame`.  No packet payloads are ever inspected;
only physical-layer channel measurements (amplitude/phase per subcarrier).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .simulator import CSIFrame


def frames_to_arrays(frames: list[CSIFrame]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Stack frames into (timestamps, amplitudes, phases, rssi) arrays."""
    if not frames:
        raise ValueError("no frames")
    widths = {f.n_subcarriers for f in frames}
    if len(widths) != 1:
        raise ValueError(f"inconsistent subcarrier counts: {sorted(widths)}")
    return (
        np.array([f.timestamp for f in frames], dtype=float),
        np.stack([f.amplitudes for f in frames]),
        np.stack([f.phases for f in frames]),
        np.array([f.rssi for f in frames], dtype=float),
    )


def sanitize_phase(phases: np.ndarray) -> np.ndarray:
    """Remove phase wrapping and the linear slope across subcarriers.

    Raw CSI phase is wrapped to (-pi, pi] and dominated by a linear ramp
    (sampling/timing offset) that carries no environmental information.
    Standard sanitisation: unwrap along subcarriers, fit and subtract a
    line per frame.  Input/output shape ``(n_frames, n_subcarriers)``.
    """
    phases = np.asarray(phases, dtype=float)
    if phases.ndim == 1:
        phases = phases[None, :]
        squeeze = True
    else:
        squeeze = False
    unwrapped = np.unwrap(phases, axis=1)
    k = np.arange(phases.shape[1], dtype=float)
    k_centred = k - k.mean()
    denom = float(k_centred @ k_centred) or 1.0
    # Least-squares slope/intercept per frame, vectorised.
    slope = (unwrapped @ k_centred) / denom
    intercept = unwrapped.mean(axis=1)
    cleaned = unwrapped - (intercept[:, None] + slope[:, None] * k_centred[None, :])
    return cleaned[0] if squeeze else cleaned


def remove_outliers(amplitudes: np.ndarray, n_mad: float = 6.0) -> np.ndarray:
    """Clip per-subcarrier outliers using a median/MAD (Hampel-style) rule.

    Each subcarrier's time series is clipped to median +/- ``n_mad`` robust
    sigmas.  Genuine sustained changes (a person entering) move the median
    itself and survive; single-frame spikes do not.
    """
    amp = np.asarray(amplitudes, dtype=float)
    if amp.shape[0] < 4:
        return amp.copy()
    median = np.median(amp, axis=0)
    mad = np.median(np.abs(amp - median), axis=0)
    robust_sigma = 1.4826 * mad
    # Floor the sigma so a near-constant subcarrier does not clip real signal.
    floor = 0.02 * np.maximum(np.abs(median), 1.0)
    sigma = np.maximum(robust_sigma, floor)
    lo = median - n_mad * sigma
    hi = median + n_mad * sigma
    return np.clip(amp, lo, hi)


def normalize_amplitudes(amplitudes: np.ndarray) -> np.ndarray:
    """Scale each frame by its mean amplitude (removes overall gain drift)."""
    amp = np.asarray(amplitudes, dtype=float)
    mean = amp.mean(axis=1, keepdims=True)
    mean = np.where(mean == 0.0, 1.0, mean)
    return amp / mean


@dataclass(frozen=True)
class WindowFeatures:
    """Features of one analysis window, all scale-free where practical."""

    n_frames: int
    duration_s: float
    sample_rate_hz: float
    mean_amplitude: np.ndarray        # per-subcarrier mean (raw scale)
    mean_rssi: float
    # Mean per-subcarrier variance, normalised by squared mean amplitude.
    relative_variance: float
    # Mean squared frame-to-frame change, normalised likewise ("motion").
    motion_energy: float
    # Mean |correlation| between adjacent subcarriers' time series.
    adjacent_correlation: float
    # Fraction of spectral power of the mean-amplitude series in bands.
    breathing_band_ratio: float       # 0.1-0.5 Hz
    motion_band_ratio: float          # 0.5-5 Hz
    dominant_frequency_hz: float
    # Within-window step: relative distance between first/last quarter means.
    step_change: float
    # First/last quarter mean amplitude vectors.  step_change alone is
    # unsigned -- an exit steps just as hard as an entry -- so the detector
    # compares these against the baseline to tell which way the step went.
    first_quarter_mean_amplitude: np.ndarray
    last_quarter_mean_amplitude: np.ndarray
    # Spread of sanitised phase (radians), averaged over subcarriers.
    phase_std: float


def _band_ratio(power: np.ndarray, freqs: np.ndarray, lo: float, hi: float) -> float:
    total = float(power.sum())
    if total <= 0.0:
        return 0.0
    mask = (freqs >= lo) & (freqs < hi)
    return float(power[mask].sum() / total)


def extract_features(frames: list[CSIFrame]) -> WindowFeatures:
    """Preprocess a window of frames and extract detection features."""
    timestamps, amplitudes, phases, rssi = frames_to_arrays(frames)
    amplitudes = remove_outliers(amplitudes)

    n = len(frames)
    duration = float(timestamps[-1] - timestamps[0]) if n > 1 else 0.0
    sample_rate = (n - 1) / duration if duration > 0 else 0.0

    mean_amp = amplitudes.mean(axis=0)
    scale = float(np.mean(mean_amp ** 2)) or 1.0

    variance = amplitudes.var(axis=0)
    relative_variance = float(variance.mean() / scale)

    if n > 1:
        diffs = np.diff(amplitudes, axis=0)
        motion_energy = float(np.mean(diffs ** 2) / scale)
    else:
        motion_energy = 0.0

    # Adjacent-subcarrier correlation (needs variation to be meaningful).
    adjacent_correlation = 0.0
    if n > 2 and amplitudes.shape[1] > 1:
        # Mask pairs in their original positions. Dropping a silent column
        # first would count its two neighbors as adjacent to each other.
        std = np.sqrt(variance)
        pairs = (std[:-1] > 1e-9) & (std[1:] > 1e-9)
        if pairs.any():
            centered = amplitudes - mean_amp
            cov = (centered[:, :-1] * centered[:, 1:]).mean(axis=0)
            corr = cov[pairs] / (std[:-1] * std[1:])[pairs]
            adjacent_correlation = float(np.mean(np.abs(corr)))

    # Spectral features of the band-averaged amplitude (Doppler-ish).
    series = amplitudes.mean(axis=1)
    if n > 4 and sample_rate > 0:
        # UDP captures are traffic-driven. A regular time grid is required
        # for FFT bins to represent Hz. Suppress spectra for unordered data.
        intervals = np.diff(timestamps)
        if np.any(intervals <= 0):
            sample_rate = 0.0
        elif not np.allclose(intervals, 1.0 / sample_rate):
            grid = np.linspace(timestamps[0], timestamps[-1], n)
            series = np.interp(grid, timestamps, series)
    varying = np.ptp(series) > 0
    series = series - series.mean()
    if n > 4 and sample_rate > 0 and varying:
        windowed = series * np.hanning(n)
        spectrum = np.abs(np.fft.rfft(windowed)) ** 2
        freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
        # Ignore DC bin.
        spectrum[0] = 0.0
        breathing = _band_ratio(spectrum, freqs, 0.1, 0.5)
        motion_band = _band_ratio(spectrum, freqs, 0.5, 5.0)
        dominant = float(freqs[int(np.argmax(spectrum))]) if spectrum.sum() > 0 else 0.0
    else:
        breathing = motion_band = dominant = 0.0

    # Step change: first vs last quarter of the window.
    quarter = max(1, n // 4)
    first_mean = amplitudes[:quarter].mean(axis=0)
    last_mean = amplitudes[-quarter:].mean(axis=0)
    step_change = float(np.sqrt(np.mean((last_mean - first_mean) ** 2))
                        / (np.sqrt(scale) or 1.0))

    phase_std = float(sanitize_phase(phases).std(axis=0).mean())

    return WindowFeatures(
        n_frames=n,
        duration_s=duration,
        sample_rate_hz=float(sample_rate),
        mean_amplitude=mean_amp,
        mean_rssi=float(rssi.mean()),
        relative_variance=relative_variance,
        motion_energy=motion_energy,
        adjacent_correlation=adjacent_correlation,
        breathing_band_ratio=breathing,
        motion_band_ratio=motion_band,
        dominant_frequency_hz=dominant,
        step_change=step_change,
        first_quarter_mean_amplitude=first_mean,
        last_quarter_mean_amplitude=last_mean,
        phase_std=phase_std,
    )
