"""Simulated WiFi Channel State Information (CSI) generator.

SIMULATED DATA ONLY
-------------------
No CSI hardware is involved here.  This module synthesises plausible CSI
frames (per-subcarrier amplitude + phase, plus RSSI) so the processing and
detection pipeline can be developed and tested before an ESP32 is available.
Nothing produced here is a measurement of a real room, and results obtained
from it must never be presented as real-world detection performance.

Model sketch
------------
* A static multipath profile: each subcarrier has a base amplitude shaped by
  a few sinusoidal "reflections" across frequency (frequency-selective
  fading) and a base phase with a linear slope (timing offset) plus ripple.
* A person is a moving reflector/absorber: a static per-subcarrier gain
  pattern, a small ~0.25 Hz breathing modulation when still, and stronger
  ~0.8-2 Hz time-varying gains when walking (Doppler-ish fading).
* An intrusion is an abrupt transition from the empty profile to a moving
  person part-way through the window.
* A device anomaly is a new strong, static reflector (or an AP change):
  a narrow band of subcarriers jumps up and stays up, RSSI rises, and there
  is no breathing/motion signature.

Everything is deterministic for a given ``seed``: the same seed and scenario
always produce bit-identical frames.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from enum import Enum

import numpy as np

N_SUBCARRIERS = 64
DEFAULT_SAMPLE_RATE_HZ = 20.0
DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")


class Scenario(str, Enum):
    EMPTY_ROOM = "empty_room"
    PERSON_STILL = "person_still"
    WALKING = "walking"
    INTRUSION = "intrusion"
    DEVICE_ANOMALY = "device_anomaly"


@dataclass(frozen=True)
class CSIFrame:
    """One CSI frame, simulated or received from hardware.

    Attributes:
        timestamp: Seconds (monotonic / epoch, source-defined).
        amplitudes: Per-subcarrier amplitudes, shape ``(n_subcarriers,)``.
        phases: Per-subcarrier phases in radians, wrapped to (-pi, pi].
        rssi: Received signal strength in dBm.
        source: ``"simulated"`` or ``"esp32"`` etc.  Kept explicit so
            simulated frames can never be silently passed off as real.
    """

    timestamp: float
    amplitudes: np.ndarray
    phases: np.ndarray
    rssi: float
    source: str = "simulated"
    device_id: str | None = None

    def __post_init__(self) -> None:
        if self.device_id is not None and (
            not isinstance(self.device_id, str) or not DEVICE_ID.fullmatch(self.device_id)
        ):
            raise ValueError("invalid device ID")
        object.__setattr__(self, "amplitudes", np.asarray(self.amplitudes, dtype=float))
        object.__setattr__(self, "phases", np.asarray(self.phases, dtype=float))
        if self.amplitudes.shape != self.phases.shape:
            raise ValueError("amplitudes and phases must have the same shape")
        if self.amplitudes.ndim != 1 or self.amplitudes.size == 0:
            raise ValueError("amplitudes/phases must be non-empty 1-D arrays")
        if not (np.isfinite(self.timestamp) and np.isfinite(self.rssi)
                and np.isfinite(self.amplitudes).all() and np.isfinite(self.phases).all()):
            raise ValueError("CSI measurements must be finite")
        if (self.amplitudes < 0).any():
            raise ValueError("amplitudes must be non-negative")

    @property
    def n_subcarriers(self) -> int:
        return int(self.amplitudes.size)

    def to_dict(self) -> dict:
        return {
            "timestamp": float(self.timestamp),
            "amplitudes": [float(x) for x in self.amplitudes],
            "phases": [float(x) for x in self.phases],
            "rssi": float(self.rssi),
            "source": self.source,
            **({"device_id": self.device_id} if self.device_id is not None else {}),
        }

    @classmethod
    def from_dict(cls, data: dict, source: str | None = None) -> "CSIFrame":
        return cls(
            timestamp=float(data["timestamp"]),
            amplitudes=np.asarray(data["amplitudes"], dtype=float),
            phases=np.asarray(data["phases"], dtype=float),
            rssi=float(data["rssi"]),
            source=source if source is not None else str(data.get("source", "unknown")),
            device_id=data.get("device_id"),
        )


def _wrap_phase(phases: np.ndarray) -> np.ndarray:
    return (phases + np.pi) % (2.0 * np.pi) - np.pi


@dataclass
class CSISimulator:
    """Deterministic simulated CSI source for one fixed "room".

    The room profile (multipath fading, person gain pattern, device band)
    is derived from ``seed`` once, so calibrating on ``empty_room`` and then
    generating other scenarios from the *same* simulator instance models
    the same physical room changing state -- which is how the detector is
    meant to be used.
    """

    seed: int = 42
    n_subcarriers: int = N_SUBCARRIERS
    sample_rate_hz: float = DEFAULT_SAMPLE_RATE_HZ
    noise_sigma: float = 0.30  # amplitude noise, empty room
    phase_noise_sigma: float = 0.05  # radians

    # Room profile, built in __post_init__.
    _base_amplitude: np.ndarray = field(init=False, repr=False)
    _base_phase: np.ndarray = field(init=False, repr=False)
    _person_gain: np.ndarray = field(init=False, repr=False)
    _person_phase_shift: np.ndarray = field(init=False, repr=False)
    _walk_phase: np.ndarray = field(init=False, repr=False)
    _device_gain: np.ndarray = field(init=False, repr=False)
    _device_phase_shift: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        rng = np.random.default_rng(self.seed)
        k = np.arange(self.n_subcarriers)
        x = k / max(self.n_subcarriers - 1, 1)  # 0..1 across the band

        # Frequency-selective fading: a few multipath "reflections".
        amp = np.full(self.n_subcarriers, 20.0)
        for _ in range(4):
            freq = rng.uniform(1.0, 6.0)
            depth = rng.uniform(2.0, 6.0)
            offset = rng.uniform(0.0, 2.0 * np.pi)
            amp = amp + depth * np.sin(2.0 * np.pi * freq * x + offset)
        self._base_amplitude = np.clip(amp, 4.0, None)

        # Linear phase slope (timing offset) + multipath ripple.
        slope = rng.uniform(2.0, 5.0) * np.pi
        self._base_phase = slope * x + 0.6 * np.sin(2.0 * np.pi * 3.0 * x + rng.uniform(0, 6.28))

        # A still person: static, frequency-selective gain/phase change.
        smooth = np.convolve(rng.normal(0.0, 1.0, self.n_subcarriers + 8),
                             np.ones(9) / 9.0, mode="valid")[: self.n_subcarriers]
        smooth = smooth / (np.std(smooth) + 1e-9)
        self._person_gain = np.clip(1.0 + 0.16 * smooth - 0.05, 0.55, 1.45)
        self._person_phase_shift = 0.35 * smooth

        # Per-subcarrier phase offsets for walking modulation.
        self._walk_phase = rng.uniform(0.0, 2.0 * np.pi, self.n_subcarriers)

        # Device anomaly: one narrow band jumps strongly, rest barely moves.
        self._device_gain = np.full(self.n_subcarriers, 1.04)
        start = int(rng.integers(8, max(9, self.n_subcarriers - 20)))
        width = int(rng.integers(10, 16))
        self._device_gain[start:start + width] = rng.uniform(1.7, 1.95)
        self._device_phase_shift = np.where(self._device_gain > 1.2, 0.9, 0.05)

    # -- scenario generation -------------------------------------------------

    def generate(
        self,
        scenario: Scenario | str,
        duration_s: float = 5.0,
        start_time: float = 0.0,
        seed_offset: int = 0,
    ) -> list[CSIFrame]:
        """Generate ``duration_s`` of simulated frames for ``scenario``.

        ``seed_offset`` varies only the noise/motion realisation, not the
        room, so repeated windows of the same scenario differ while the
        calibrated baseline stays valid.
        """
        scenario = Scenario(scenario)
        n = max(1, int(round(duration_s * self.sample_rate_hz)))
        # Stable per-scenario stream (never hash(): str hashing is salted).
        rng = np.random.default_rng(
            self.seed * 100003 + seed_offset * 9176 + list(Scenario).index(scenario) * 131
        )
        t = np.arange(n) / self.sample_rate_hz
        base = self._base_amplitude

        gain = np.ones((n, self.n_subcarriers))
        phase_shift = np.zeros((n, self.n_subcarriers))
        rssi = np.full(n, -45.0)
        noise = self.noise_sigma

        if scenario is Scenario.EMPTY_ROOM:
            pass

        elif scenario is Scenario.PERSON_STILL:
            breathing = 1.0 + 0.018 * np.sin(2.0 * np.pi * 0.25 * t + rng.uniform(0, 6.283))[:, None]
            gain = self._person_gain[None, :] * breathing
            phase_shift = np.broadcast_to(self._person_phase_shift, gain.shape).copy()
            rssi = np.full(n, -48.0)

        elif scenario is Scenario.WALKING:
            gain = self._person_gain[None, :] * self._walking_modulation(t, depth=0.28, phase0=rng.uniform(0, 6.283))
            phase_shift = (self._person_phase_shift[None, :]
                           + 0.25 * np.sin(2.0 * np.pi * 1.1 * t[:, None] + self._walk_phase[None, :]))
            rssi = -50.0 + 1.5 * np.sin(2.0 * np.pi * 0.9 * t)

        elif scenario is Scenario.INTRUSION:
            # Empty, then a sudden entry at 35% of the window, then movement.
            entry = 0.35 * duration_s
            # Smoothstep transition over ~0.6 s (a door opening / stepping in).
            u = np.clip((t - entry) / 0.6, 0.0, 1.0)
            presence = (u * u * (3.0 - 2.0 * u))[:, None]
            walk = self._walking_modulation(t, depth=0.34, phase0=rng.uniform(0, 6.283))
            person = self._person_gain[None, :] * walk
            gain = 1.0 + presence * (person - 1.0)
            phase_shift = presence * self._person_phase_shift[None, :]
            rssi = -45.0 - 9.0 * presence[:, 0] + 1.0 * np.sin(2.0 * np.pi * 1.3 * t) * presence[:, 0]

        elif scenario is Scenario.DEVICE_ANOMALY:
            gain = np.broadcast_to(self._device_gain, (n, self.n_subcarriers)).copy()
            phase_shift = np.broadcast_to(self._device_phase_shift, gain.shape).copy()
            rssi = np.full(n, -37.0)
            noise = self.noise_sigma * 0.7

        amplitudes = base[None, :] * gain + rng.normal(0.0, noise, size=(n, self.n_subcarriers))
        amplitudes = np.clip(amplitudes, 0.05, None)
        phases = _wrap_phase(
            self._base_phase[None, :] + phase_shift
            + rng.normal(0.0, self.phase_noise_sigma, size=(n, self.n_subcarriers))
        )
        rssi = rssi + rng.normal(0.0, 0.4, size=n)

        return [
            CSIFrame(
                timestamp=float(start_time + t[i]),
                amplitudes=amplitudes[i],
                phases=phases[i],
                rssi=float(rssi[i]),
                source="simulated",
            )
            for i in range(n)
        ]

    def _walking_modulation(self, t: np.ndarray, depth: float, phase0: float = 0.0) -> np.ndarray:
        """Time-varying per-subcarrier gain from a moving reflector."""
        tt = t[:, None]
        wp = self._walk_phase[None, :] + phase0
        return (
            1.0
            + depth * np.sin(2.0 * np.pi * 1.1 * tt + wp)
            + 0.45 * depth * np.sin(2.0 * np.pi * 2.3 * tt + 1.7 * wp)
        )


def generate_scenario(
    scenario: Scenario | str,
    duration_s: float = 5.0,
    seed: int = 42,
    seed_offset: int = 0,
) -> list[CSIFrame]:
    """Convenience one-shot: fresh simulator (fresh room) + one scenario."""
    return CSISimulator(seed=seed).generate(
        scenario, duration_s=duration_s, seed_offset=seed_offset
    )
