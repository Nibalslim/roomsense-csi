/**
 * Presence / movement / intrusion detector.
 *
 * Independent browser demonstration. Replay uses the recorded Python
 * detector, which has different inputs, features and decision rules.
 *
 * Browser model:
 *
 *   1. Baseline profile — per-subcarrier mean amplitude of the empty room,
 *      captured during calibration (or the simulator's factory profile
 *      before the first calibration).
 *   2. Features per frame, relative to that baseline:
 *        staticOffset   RMS relative deviation — "the room's shape changed"
 *        motionEnergy   RMS frame-to-frame relative change — "something
 *                       is moving right now"
 *        dropoutFraction  share of subcarriers flatlined near zero —
 *                       "the radio itself is sick", checked first so a
 *                       hardware fault is never reported as an intruder.
 *   3. Anomaly score 0–100: a saturating combination of offset and motion.
 *   4. Classification by thresholds on those features, with a short
 *      persistence requirement so single noisy frames can't flip the
 *      status, and a latched intrusion alert that needs acknowledgement.
 *
 * Note the honest limitation, same as the Python core: CSI tells you the
 * channel changed, not *who* changed it. "Intrusion" here means "a large,
 * abrupt departure from the calibrated empty-room baseline" — the
 * thresholds are what separate that from ordinary presence/movement.
 */

import {
  SUBCARRIERS,
  type Classification,
  type CsiFrame,
  type DetectionResult,
} from './types';

export const THRESHOLDS = {
  /** Anomaly score at/above which we call it an intrusion. */
  intrusionScore: 70,
  /** Motion energy at/above which a person is considered moving. */
  movementMotion: 0.035,
  /** Static offset at/above which someone is present but still. */
  presenceOffset: 0.05,
  /** Dropout fraction at/above which the device itself is faulty. */
  deviceDropout: 0.12,
} as const;

/** Seconds a candidate classification must persist before it takes over. */
const PERSISTENCE: Record<Classification, number> = {
  empty: 1.0,
  presence: 0.7,
  movement: 0.4,
  intrusion: 0.2, // alerts should be fast
  'device-anomaly': 0.3,
};

export class Detector {
  private baseline: Float32Array;
  private prev: Float32Array | null = null;

  // Smoothed features (exponential moving averages).
  private staticOffset = 0;
  private motionEnergy = 0;
  private dropoutFraction = 0;
  private score = 0;

  private classification: Classification = 'empty';
  private candidate: Classification = 'empty';
  private candidateSince = 0;
  private alertActive = false;

  constructor(factoryBaseline: Float32Array) {
    this.baseline = Float32Array.from(factoryBaseline);
  }

  /** Replace the baseline with a freshly calibrated empty-room profile. */
  setBaseline(profile: Float32Array): void {
    this.baseline = Float32Array.from(profile);
    this.prev = null;
    // Reset smoothing so the new baseline is judged on its own terms.
    this.staticOffset = 0;
    this.motionEnergy = 0;
    this.dropoutFraction = 0;
    this.candidate = this.classification;
    this.score = 0;
  }

  acknowledgeAlert(): void {
    this.alertActive = false;
  }

  get current(): Classification {
    return this.classification;
  }

  /** Feed one frame; returns the current detection state. */
  update(frame: CsiFrame, dt: number): DetectionResult {
    const a = frame.amplitudes;
    let devSq = 0;
    let diffSq = 0;
    let dropouts = 0;

    for (let i = 0; i < SUBCARRIERS; i++) {
      const mu = Math.max(this.baseline[i], 0.05);
      const dev = (a[i] - mu) / mu;
      devSq += dev * dev;
      if (this.prev) {
        const diff = (a[i] - this.prev[i]) / mu;
        diffSq += diff * diff;
      }
      if (a[i] < 0.15 * mu) dropouts++;
    }
    this.prev = Float32Array.from(a);

    const rawOffset = Math.sqrt(devSq / SUBCARRIERS);
    const rawMotion = Math.sqrt(diffSq / SUBCARRIERS);
    const rawDropout = dropouts / SUBCARRIERS;

    // Frame-rate independent EMA smoothing.
    const ema = (prev: number, raw: number, tau: number) =>
      prev + (raw - prev) * (1 - Math.exp(-dt / tau));
    this.staticOffset = ema(this.staticOffset, rawOffset, 0.35);
    this.motionEnergy = ema(this.motionEnergy, rawMotion, 0.3);
    this.dropoutFraction = ema(this.dropoutFraction, rawDropout, 0.25);

    // Saturating score: small deviations stay near 0, large ones approach
    // 100 without needing an arbitrary cap.
    const rawScore =
      100 * (1 - Math.exp(-(2.2 * this.staticOffset + 3.0 * this.motionEnergy)));
    this.score = ema(this.score, rawScore, 0.25);

    const candidate = this.classify();
    if (candidate !== this.candidate) {
      this.candidate = candidate;
      this.candidateSince = frame.t;
    }
    if (
      candidate !== this.classification &&
      frame.t - this.candidateSince >= PERSISTENCE[candidate]
    ) {
      this.classification = candidate;
      if (candidate === 'intrusion') this.alertActive = true;
    }
    // Once the room is calm again the latch clears itself.
    if (this.classification === 'empty') this.alertActive = false;

    return {
      classification: this.classification,
      anomalyScore: this.score,
      staticOffset: this.staticOffset,
      motionEnergy: this.motionEnergy,
      dropoutFraction: this.dropoutFraction,
      alertActive: this.alertActive,
    };
  }

  private classify(): Classification {
    // Hardware fault first: a dead radio must never look like an intruder.
    if (this.dropoutFraction >= THRESHOLDS.deviceDropout) return 'device-anomaly';
    if (this.score >= THRESHOLDS.intrusionScore) return 'intrusion';
    if (this.motionEnergy >= THRESHOLDS.movementMotion) return 'movement';
    if (this.staticOffset >= THRESHOLDS.presenceOffset) return 'presence';
    return 'empty';
  }
}

/**
 * Accumulates frames during calibration and produces a baseline profile.
 * Calibrate with the room empty — whatever is in the room becomes "normal",
 * which is exactly how the real system behaves too.
 */
export class BaselineCalibrator {
  private sums = new Float64Array(SUBCARRIERS);
  private frames = 0;

  add(frame: CsiFrame): void {
    for (let i = 0; i < SUBCARRIERS; i++) this.sums[i] += frame.amplitudes[i];
    this.frames++;
  }

  get frameCount(): number {
    return this.frames;
  }

  finish(): Float32Array {
    const profile = new Float32Array(SUBCARRIERS);
    for (let i = 0; i < SUBCARRIERS; i++) {
      profile[i] = this.frames > 0 ? this.sums[i] / this.frames : 1;
    }
    return profile;
  }
}
