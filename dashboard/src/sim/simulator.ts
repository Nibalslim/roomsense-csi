/**
 * Client-side CSI simulator.
 *
 * IMPORTANT — honesty note: there is no ESP32 hardware connected yet, so
 * this module fabricates a *plausible* CSI stream in the browser so the
 * dashboard, detector and UI can be developed and demonstrated. It is a
 * statistical model, not measured data:
 *
 *   - 64 OFDM subcarriers with a fixed multipath baseline profile
 *     (frequency-selective fading: some subcarriers sit in fades, others
 *     on peaks — exactly what a real static room looks like).
 *   - Gaussian measurement noise plus slow environmental drift.
 *   - Each scenario perturbs the channel the way the physical effect would:
 *       presence  — a body absorbs/reflects energy: a static reshaping of
 *                   the profile plus a small ~0.25 Hz breathing oscillation.
 *       walking   — a moving reflector sweeps interference fringes across
 *                   the subcarriers, so amplitudes churn over time.
 *       intrusion — same physics as walking but stronger, faster, and with
 *                   an abrupt onset (someone forcing entry, not strolling).
 *       device    — a sick radio: whole subcarrier bands flatline, the
 *                   noise floor jumps and RSSI collapses.
 *
 * The Python receiver has its own view and never uses this simulator.
 */

import { SUBCARRIERS, type CsiFrame, type ScenarioId } from './types';

/** How fast each scenario's effect ramps in when selected (seconds, tau). */
const ATTACK_TAU: Record<ScenarioId, number> = {
  empty: 0.6,
  presence: 1.1, // person settles into the room
  walking: 0.7,
  intrusion: 0.08, // abrupt — this is what makes it an intrusion
  'device-anomaly': 0.05, // radios fail instantly
};

function gauss(x: number, center: number, width: number): number {
  const d = (x - center) / width;
  return Math.exp(-0.5 * d * d);
}

/** Standard normal sample (Box–Muller). */
function randn(): number {
  let u = 0;
  let v = 0;
  while (u === 0) u = Math.random();
  while (v === 0) v = Math.random();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
}

export class CsiSimulator {
  private scenario: ScenarioId = 'empty';
  /** 0..1 envelope of the current scenario's effect. */
  private strength = 0;
  private t = 0;
  private seq = 0;
  /** Fixed multipath profile of the (simulated) empty room. */
  readonly emptyProfile: Float32Array;

  constructor(id = '') {
    // Stable, device-specific channel shape. Independent noise is added per frame.
    const seed = Array.from(id).reduce((h,c) => Math.imul(h ^ c.charCodeAt(0), 16777619), 0);
    const offset = (seed >>> 0) % 997 / 997 * Math.PI * 2;
    this.emptyProfile = new Float32Array(SUBCARRIERS);
    for (let i = 0; i < SUBCARRIERS; i++) {
      // Sum of a few sinusoids across frequency = multipath interference.
      const v =
        1.0 +
        0.34 * Math.sin(i * 0.35 + 1.2 + offset) +
        0.22 * Math.sin(i * 0.11 + 0.4 - offset) +
        0.15 * Math.cos(i * 0.83);
      this.emptyProfile[i] = Math.max(0.28, v);
    }
  }

  setScenario(s: ScenarioId): void {
    if (s === this.scenario) return;
    this.scenario = s;
    // Restart the envelope so the onset shape (gradual vs abrupt) is
    // visible to the detector, as it would be in a real room.
    this.strength = 0;
  }

  get currentScenario(): ScenarioId {
    return this.scenario;
  }

  /** Advance the simulation by dt seconds and return the next frame. */
  next(dt: number): CsiFrame {
    this.t += dt;
    const t = this.t;
    const tau = ATTACK_TAU[this.scenario];
    this.strength += (1 - this.strength) * (1 - Math.exp(-dt / tau));
    const s = this.strength;

    const amps = new Float32Array(SUBCARRIERS);
    let rssi = -52;
    let noiseFloor = -95;

    for (let i = 0; i < SUBCARRIERS; i++) {
      const base = this.emptyProfile[i];
      // Empty-room signal: slow drift + measurement noise.
      let a = base * (1 + 0.008 * Math.sin(t * 0.1 + i * 0.7)) + randn() * 0.012;

      switch (this.scenario) {
        case 'empty':
          break;

        case 'presence': {
          // Body shadow: attenuation around subcarrier 32, a reflected
          // bump near 48, and breathing modulation on the shadowed band.
          const shadow = -0.3 * gauss(i, 32, 13) + 0.13 * gauss(i, 48, 8);
          const breathing =
            0.022 * Math.sin(2 * Math.PI * 0.25 * t) * gauss(i, 32, 16);
          a += s * base * (shadow + breathing);
          break;
        }

        case 'walking': {
          // Moving reflector: interference fringes sweep across frequency.
          const fringe = Math.sin(i * 0.55 - t * 7.0);
          const env = gauss(i, 32 + 14 * Math.sin(t * 0.9), 26);
          a += s * base * 0.27 * fringe * env;
          a += s * randn() * 0.008;
          break;
        }

        case 'intrusion': {
          // Stronger, faster fringe sweep plus a hard static reshaping
          // (door forced, furniture moved) — a much bigger departure
          // from baseline than ordinary walking.
          const fringe = Math.sin(i * 0.7 - t * 13.0) + 0.5 * Math.sin(i * 0.23 + t * 5.0);
          const env = gauss(i, 30 + 18 * Math.sin(t * 1.7), 30);
          const reshaping = -0.26 * gauss(i, 20, 18) + 0.22 * gauss(i, 46, 14);
          a += s * base * (0.52 * fringe * env + reshaping);
          a += s * randn() * 0.015;
          break;
        }

        case 'device-anomaly': {
          // Two subcarrier bands flatline near zero; the rest get noisy.
          const dead = (i >= 10 && i <= 18) || (i >= 44 && i <= 50);
          if (dead) {
            a = a * (1 - s) + s * (0.015 + Math.abs(randn()) * 0.004);
          } else {
            a += s * randn() * 0.055;
          }
          break;
        }
      }

      amps[i] = Math.max(0.004, a);
    }

    if (this.scenario === 'device-anomaly') {
      rssi = -52 - 26 * s + randn() * 1.5;
      noiseFloor = -95 + 14 * s;
    } else if (this.scenario === 'intrusion') {
      rssi = -52 - 4 * s + randn() * 0.8;
    } else {
      rssi = -52 + randn() * 0.6;
    }

    return { t, amplitudes: amps, rssi, noiseFloor, seq: this.seq++ };
  }
}
