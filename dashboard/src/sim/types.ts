/**
 * Local types for the independent 64-subcarrier browser simulation.
 * Replay reads the Python output schema in ReplayPanel.tsx.
 */

export const SUBCARRIERS = 64;

export interface CsiFrame {
  /** Seconds since the stream started (monotonic). */
  t: number;
  /** Per-subcarrier amplitude, length SUBCARRIERS. Normalized units (~1.0). */
  amplitudes: Float32Array;
  /** Received signal strength, dBm. */
  rssi: number;
  /** Noise floor, dBm. */
  noiseFloor: number;
  /** Frame sequence number. */
  seq: number;
}

export type ScenarioId =
  | 'empty'
  | 'presence'
  | 'walking'
  | 'intrusion'
  | 'device-anomaly';

export type Classification =
  | 'empty'
  | 'presence'
  | 'movement'
  | 'intrusion'
  | 'device-anomaly';

export interface DetectionResult {
  classification: Classification;
  /** 0–100. How far the current channel sits from the calibrated baseline. */
  anomalyScore: number;
  /** RMS relative deviation from baseline profile (static offset). */
  staticOffset: number;
  /** RMS frame-to-frame relative change (motion energy). */
  motionEnergy: number;
  /** Fraction of subcarriers that have flatlined / dropped out. */
  dropoutFraction: number;
  /** True while an intrusion alert is latched and not yet acknowledged. */
  alertActive: boolean;
}
