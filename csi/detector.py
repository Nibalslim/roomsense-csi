"""Baseline profiling and anomaly detection over CSI windows.

Approach (classical statistics, no ML model, no packet inspection):

1. **Calibrate** on an empty room: per-subcarrier mean/std of amplitude and
   mean RSSI become the baseline profile.
2. **Score** each new window with a diagonal-Mahalanobis-style distance:
   how many baseline sigmas the window's mean amplitude vector sits from
   the baseline, averaged over subcarriers.
3. **Classify** with interpretable rules over physical features
   (mean shift, relative variance / motion energy, within-window step
   change, RSSI shift):

   - ``empty``            -- near baseline, quiet.
   - ``presence_still``   -- mean shifted, quiet (a still person).
   - ``movement``         -- high variance/motion energy, no abrupt step.
   - ``intrusion_alert``  -- abrupt step change *plus* movement: something
     entered suddenly.  This is the security event.
   - ``device_anomaly``   -- large static shift with RSSI *rising* and no
     motion/breathing: a new strong reflector or an AP change, not a person.

Thresholds are tuned on the simulator and are expected to need re-tuning
against real ESP32 captures; they are named constants, not magic numbers
buried in code, for exactly that reason.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from .processing import WindowFeatures, extract_features, frames_to_arrays, remove_outliers
from .simulator import CSIFrame

# --- Classification thresholds (see module docstring; re-tune on hardware) --
EMPTY_MEAN_SHIFT_MAX = 0.045      # relative RMS distance from baseline mean
QUIET_RELATIVE_VARIANCE_MAX = 0.002
MOVEMENT_RELATIVE_VARIANCE_MIN = 0.004
MOVEMENT_MOTION_ENERGY_MIN = 0.0025
INTRUSION_STEP_CHANGE_MIN = 0.09
# An intrusion step must start near the empty baseline and end away from
# it.  Without this direction check, a person *leaving* (step down to the
# baseline) alerts exactly like a person entering -- found by the
# end-to-end verification run in verify_simulation.py.
INTRUSION_START_SHIFT_MAX = 0.06
INTRUSION_END_SHIFT_MIN = 0.08
DEVICE_RSSI_RISE_MIN_DB = 3.5
DEVICE_MEAN_SHIFT_MIN = 0.08

WINDOW_FRAMES = 100
STEP_FRAMES = 10


def sliding_windows(
    frames: Iterable[CSIFrame], window_frames: int = WINDOW_FRAMES,
    step_frames: int = STEP_FRAMES,
) -> Iterator[list[CSIFrame]]:
    """Yield full windows, retaining overlap so entry steps span decisions."""
    if not 1 <= step_frames <= window_frames or window_frames < 4:
        raise ValueError("require window >= 4 and 1 <= step <= window")
    window: deque[CSIFrame] = deque(maxlen=window_frames)
    for i, frame in enumerate(frames, 1):
        window.append(frame)
        if i >= window_frames and (i - window_frames) % step_frames == 0:
            yield list(window)


class Classification(str, Enum):
    EMPTY = "empty"
    PRESENCE_STILL = "presence_still"
    MOVEMENT = "movement"
    INTRUSION_ALERT = "intrusion_alert"
    DEVICE_ANOMALY = "device_anomaly"


@dataclass(frozen=True)
class DetectionEvent:
    """An emitted event: classification changed, or an alert fired."""

    timestamp: float
    classification: Classification
    anomaly_score: float
    message: str
    source: str  # "simulated" unless every frame came from hardware

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "classification": self.classification.value,
            "anomaly_score": self.anomaly_score,
            "message": self.message,
            "source": self.source,
        }


@dataclass(frozen=True)
class DetectionResult:
    classification: Classification
    anomaly_score: float
    mean_shift: float
    # Relative distance of the window's first/last quarter from baseline;
    # their ordering is what separates an entry from an exit.
    start_shift: float
    end_shift: float
    rssi_shift_db: float
    confidence: float  # heuristic 0..1, not a calibrated probability
    features: WindowFeatures
    event: DetectionEvent | None = None
    source: str = "simulated"

    def to_dict(self) -> dict:
        f = self.features
        return {
            "source": self.source,
            "classification": self.classification.value,
            "anomaly_score": self.anomaly_score,
            "mean_shift": self.mean_shift,
            "start_shift": self.start_shift,
            "end_shift": self.end_shift,
            "rssi_shift_db": self.rssi_shift_db,
            "confidence": self.confidence,
            "features": {
                "relative_variance": f.relative_variance,
                "motion_energy": f.motion_energy,
                "step_change": f.step_change,
                "adjacent_correlation": f.adjacent_correlation,
                "breathing_band_ratio": f.breathing_band_ratio,
                "motion_band_ratio": f.motion_band_ratio,
                "dominant_frequency_hz": f.dominant_frequency_hz,
                "phase_std": f.phase_std,
                "mean_rssi": f.mean_rssi,
            },
        }


@dataclass
class BaselineProfile:
    mean_amplitude: np.ndarray
    std_amplitude: np.ndarray
    mean_rssi: float
    n_frames: int
    source: str = "unknown"


@dataclass
class CSIDetector:
    """Stateful detector: calibrate once, then classify windows/streams."""

    baseline: BaselineProfile | None = None
    events: list[DetectionEvent] = field(default_factory=list)
    _last_classification: Classification | None = field(default=None, repr=False)

    # -- calibration ---------------------------------------------------------

    def calibrate(self, frames: list[CSIFrame]) -> BaselineProfile:
        """Profile the empty room from ``frames`` (use empty-room data)."""
        if len(frames) < 10:
            raise ValueError("need at least 10 frames to calibrate a baseline")
        _, amplitudes, _, rssi = frames_to_arrays(frames)
        amplitudes = remove_outliers(amplitudes)
        mean = amplitudes.mean(axis=0)
        std = amplitudes.std(axis=0)
        # Floor sigma: a subcarrier that happened to be silent during
        # calibration must not make every later frame infinitely anomalous.
        std = np.maximum(std, 0.02 * np.maximum(np.abs(mean), 1.0))
        self.baseline = BaselineProfile(
            mean_amplitude=mean,
            std_amplitude=std,
            mean_rssi=float(rssi.mean()),
            n_frames=len(frames),
            source="simulated" if any(f.source == "simulated" for f in frames)
                   else frames[0].source,
        )
        self._last_classification = None
        return self.baseline

    @property
    def is_calibrated(self) -> bool:
        return self.baseline is not None

    # -- scoring / classification ---------------------------------------------

    def anomaly_score(self, features: WindowFeatures) -> float:
        """Diagonal-Mahalanobis distance of the window mean from baseline."""
        base = self._require_baseline()
        z = (features.mean_amplitude - base.mean_amplitude) / base.std_amplitude
        return float(np.sqrt(np.mean(z ** 2)))

    def classify_window(self, frames: list[CSIFrame]) -> DetectionResult:
        base = self._require_baseline()
        features = extract_features(frames)
        if features.mean_amplitude.shape != base.mean_amplitude.shape:
            raise ValueError(
                "subcarrier count differs from calibration "
                f"({features.mean_amplitude.size} vs {base.mean_amplitude.size})"
            )
        score = self.anomaly_score(features)
        scale = float(np.sqrt(np.mean(base.mean_amplitude ** 2))) or 1.0
        mean_shift = float(
            np.sqrt(np.mean((features.mean_amplitude - base.mean_amplitude) ** 2)) / scale
        )
        rssi_shift = features.mean_rssi - base.mean_rssi
        start_shift = float(
            np.sqrt(np.mean((features.first_quarter_mean_amplitude
                             - base.mean_amplitude) ** 2)) / scale
        )
        end_shift = float(
            np.sqrt(np.mean((features.last_quarter_mean_amplitude
                             - base.mean_amplitude) ** 2)) / scale
        )
        classification, confidence = self._classify(
            features, mean_shift, rssi_shift, start_shift, end_shift)

        source = ("simulated" if base.source == "simulated"
                  or any(f.source == "simulated" for f in frames)
                  else frames[0].source)
        event = None
        is_alert = classification in (Classification.INTRUSION_ALERT,
                                      Classification.DEVICE_ANOMALY)
        if classification is not self._last_classification or is_alert:
            event = DetectionEvent(
                timestamp=float(frames[-1].timestamp),
                classification=classification,
                anomaly_score=score,
                message=self._message(classification, source),
                source=source,
            )
            self.events.append(event)
        self._last_classification = classification

        return DetectionResult(
            classification=classification,
            anomaly_score=score,
            mean_shift=mean_shift,
            start_shift=start_shift,
            end_shift=end_shift,
            rssi_shift_db=float(rssi_shift),
            confidence=confidence,
            features=features,
            event=event,
            source=source,
        )

    def process_stream(
        self, frames: list[CSIFrame], window_frames: int = 100
    ) -> list[DetectionResult]:
        """Classify a stream in consecutive non-overlapping windows."""
        if window_frames < 4:
            raise ValueError("window_frames must be at least 4")
        results = []
        for start in range(0, len(frames) - window_frames + 1, window_frames):
            results.append(self.classify_window(frames[start:start + window_frames]))
        return results

    # -- internals -------------------------------------------------------------

    def _require_baseline(self) -> BaselineProfile:
        if self.baseline is None:
            raise RuntimeError("detector is not calibrated; call calibrate() first")
        return self.baseline

    @staticmethod
    def _classify(
        f: WindowFeatures, mean_shift: float, rssi_shift: float,
        start_shift: float, end_shift: float,
    ) -> tuple[Classification, float]:
        quiet = f.relative_variance <= QUIET_RELATIVE_VARIANCE_MAX
        moving = (f.relative_variance >= MOVEMENT_RELATIVE_VARIANCE_MIN
                  or f.motion_energy >= MOVEMENT_MOTION_ENERGY_MIN)

        # Sudden entry: the window contains a step *away from* the empty
        # baseline (starts near it, ends far from it), plus movement.  The
        # direction check keeps exits -- a step back *to* the baseline --
        # from alerting, and the RSSI check keeps a device/AP change
        # (signal rising, handled below) from alerting as a person.
        if (f.step_change >= INTRUSION_STEP_CHANGE_MIN and moving
                and start_shift <= INTRUSION_START_SHIFT_MAX
                and end_shift >= INTRUSION_END_SHIFT_MIN
                and rssi_shift < DEVICE_RSSI_RISE_MIN_DB):
            return Classification.INTRUSION_ALERT, 0.9

        # Static jump with stronger signal and no motion: hardware, not human.
        if (rssi_shift >= DEVICE_RSSI_RISE_MIN_DB
                and mean_shift >= DEVICE_MEAN_SHIFT_MIN and quiet):
            return Classification.DEVICE_ANOMALY, 0.9

        if moving:
            return Classification.MOVEMENT, 0.85

        if mean_shift <= EMPTY_MEAN_SHIFT_MAX and quiet:
            return Classification.EMPTY, 0.9

        if mean_shift > EMPTY_MEAN_SHIFT_MAX:
            # Shifted but quiet: a still person (breathing band supports it).
            confidence = 0.8 if f.breathing_band_ratio > 0.15 else 0.65
            return Classification.PRESENCE_STILL, confidence

        return Classification.EMPTY, 0.55

    @staticmethod
    def _message(classification: Classification, source: str) -> str:
        label = "[SIMULATED] " if source == "simulated" else ""
        text = {
            Classification.EMPTY: "Room empty (matches baseline).",
            Classification.PRESENCE_STILL: "Presence detected: still occupant.",
            Classification.MOVEMENT: "Movement detected in monitored space.",
            Classification.INTRUSION_ALERT:
                "INTRUSION ALERT: sudden entry + movement vs empty baseline.",
            Classification.DEVICE_ANOMALY:
                "Device anomaly: new strong reflector / AP change signature.",
        }[classification]
        return label + text
