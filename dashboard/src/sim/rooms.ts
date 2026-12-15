import { useEffect, useState } from 'react';
import { CsiSimulator } from './simulator';
import { BaselineCalibrator, Detector } from './detector';
import type { DetectionResult, ScenarioId } from './types';
import { HISTORY_FRAMES, type StreamHistory } from '../components/charts';
import { STATUS_META, type LogEvent } from '../components/panels';
import { CONNECTION_META, type ConnectionState } from '../components/connection';
import defaults from './defaults.json';

export const FPS = 15;
export const CALIBRATION_SECONDS = 3;
const STORAGE_KEY = 'csi.devices.v1';
export interface Device { id: string; room: string; name: string }
type Log = (d: Device, message: string, kind?: LogEvent['kind'], color?: string) => void;

export function validate(d: Device, others: Device[]) {
  if (!/^[a-zA-Z0-9_-]{1,32}$/.test(d.id)) return 'Use 1–32 letters, digits, dashes or underscores for the ID.';
  if (others.some(o => o.id.toLowerCase() === d.id.toLowerCase())) return 'That device ID is already in use.';
  if (![d.room, d.name].every(x => x.trim() && x.length <= 48 && !/[\p{C}]/u.test(x)))
    return 'Enter a room and device name of up to 48 characters each.';
  return '';
}

function savedDevices(): Device[] {
  try {
    const all = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? 'null');
    if (Array.isArray(all) && all.length && all.every((d, i) =>
      d && [d.name, d.room, d.id].every(x => typeof x === 'string') && !validate(d, all.slice(0, i))
    )) return all;
  } catch { /* Browser storage may be disabled for local files. */ }
  return defaults;
}

const scenarios: Record<ScenarioId, string> = {
  empty: 'Empty room', presence: 'Still presence', walking: 'Walking',
  intrusion: 'Intrusion event', 'device-anomaly': 'Device anomaly',
};

export class Sensor {
  config: Device;
  sim: CsiSimulator;
  detector: Detector;
  history: { current: StreamHistory } = { current: { frames: [], scores: [], meanAmp: [] } };
  snapshot!: { result: DetectionResult; rssi: number; noiseFloor: number; tick: number };
  selected = 32;
  online = true;
  /* Connection lifecycle, mirroring csi/connection.py. Simulated devices
     go connecting -> connected_live, calibrating during a baseline
     capture, degraded if frames stall, disconnected when taken offline. */
  connection: ConnectionState = 'connecting';
  connectionSince = performance.now();
  sessionFrames = 0;
  totalFrames = 0;
  lastFrameAt: number | null = null;
  private lastAdvanceAt: number | null = null;
  private healthyStreak = 0;
  baseline = 'Factory default (simulated empty room)';
  calibrator: BaselineCalibrator | null = null;

  constructor(config: Device, scenario: ScenarioId = 'empty') {
    this.config = config;
    this.sim = new CsiSimulator(config.id);
    this.detector = new Detector(this.sim.emptyProfile);
    this.sim.setScenario(scenario);
    for (let n = 0; n < HISTORY_FRAMES; n++) this.advance();
    // Pre-roll fills the charts; the connection itself starts now, so the
    // dashboard visibly goes connecting -> connected_live on load.
    this.connection = 'connecting';
    this.connectionSince = performance.now();
    this.sessionFrames = 0;
    this.lastAdvanceAt = null;
  }

  setConnection(state: ConnectionState, log?: Log) {
    if (this.connection === state) return;
    this.connection = state;
    this.connectionSince = performance.now();
    log?.(this.config, 'Connection: ' + CONNECTION_META[state].label + ' (simulated)',
          'info', CONNECTION_META[state].color);
  }

  /** Seconds in the current connection state / since the last frame. */
  connectionAgeS() { return (performance.now() - this.connectionSince) / 1000; }
  lastFrameAgeS() {
    return this.lastFrameAt === null ? null
      : (performance.now() - this.lastFrameAt) / 1000;
  }

  advance(log?: Log) {
    if (!this.online) return;
    const now = performance.now();
    const gap = this.lastAdvanceAt === null ? 0 : now - this.lastAdvanceAt;
    this.lastAdvanceAt = now;
    this.lastFrameAt = now;
    this.sessionFrames += 1;
    this.totalFrames += 1;
    if (this.connection === 'connecting' && this.sessionFrames >= FPS) {
      this.setConnection(this.calibrator ? 'calibrating' : 'connected_live', log);
    } else if (this.connection === 'connected_live' && gap > 600) {
      // Frames stalled (e.g. background tab): degraded until steady again.
      this.healthyStreak = 0;
      this.setConnection('degraded', log);
    } else if (this.connection === 'degraded') {
      this.healthyStreak = gap <= 150 ? this.healthyStreak + 1 : 0;
      if (this.healthyStreak >= FPS) this.setConnection('connected_live', log);
    }
    const frame = this.sim.next(1 / FPS);
    const result = this.detector.update(frame, 1 / FPS);
    const hist = this.history.current;
    hist.frames.push(frame.amplitudes);
    hist.meanAmp.push(frame.amplitudes.reduce((a, b) => a + b, 0) / frame.amplitudes.length);
    hist.scores.push(result.anomalyScore);
    if (hist.frames.length > HISTORY_FRAMES) {
      hist.frames.shift(); hist.meanAmp.shift(); hist.scores.shift();
    }
    if (log && result.classification !== this.snapshot.result.classification) {
      const meta = STATUS_META[result.classification];
      log(this.config, meta.label + ' · score ' + Math.round(result.anomalyScore),
          result.classification === 'intrusion' ? 'alert' : 'status', meta.color);
    }
    if (this.calibrator) {
      this.calibrator.add(frame);
      if (this.calibrator.frameCount >= FPS * CALIBRATION_SECONDS) {
        this.detector.setBaseline(this.calibrator.finish());
        this.calibrator = null;
        this.setConnection('connected_live', log);
        this.baseline = 'Calibrated ' + new Date().toLocaleTimeString();
        log?.(this.config, 'Baseline calibration complete.', 'calibration', '#1c64d8');
      }
    }
    this.snapshot = { result, rssi: frame.rssi, noiseFloor: frame.noiseFloor, tick: frame.seq };
  }
}

// Mutate simulations only on ticks and user actions. One timer advances all
// sensors, including those whose detailed charts are currently hidden.
class Site {
  sensors: Sensor[];
  events: LogEvent[] = [];
  activeId: string;
  storageWarning = false;
  nextEvent = 0;

  constructor() {
    const q = new URLSearchParams(location.search).get('scenario');
    const scenario = q && Object.hasOwn(scenarios, q) ? q as ScenarioId : 'empty';
    this.sensors = savedDevices().map((d, i) => {
      const initial = i === 0 ? scenario : d.id === 'CSI-02' ? 'presence' : d.id === 'CSI-03' ? 'walking' : 'empty';
      const sensor = new Sensor(d, initial);
      const status = STATUS_META[sensor.snapshot.result.classification];
      this.log(d, 'Simulation started · ' + status.label, initial === 'intrusion' ? 'alert' : 'info', status.color);
      return sensor;
    });
    this.activeId = this.sensors[0].config.id;
  }
  get current() { return this.sensors.find(s => s.config.id === this.activeId)!; }
  get configs() { return this.sensors.map(s => s.config); }

  log: Log = (d, message, kind = 'info', color = '#586478') => {
    this.events.unshift({ id: this.nextEvent++, time: new Date(), kind, color,
      message: d.room + ' · ' + d.name + ' (' + d.id + ') — ' + message });
    if (this.events.length > 100) this.events.pop();
  };

  save() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(this.configs));
      this.storageWarning = false;
    } catch { this.storageWarning = true; }
  }

  configure(d: Device, previous?: Sensor) {
    if (!previous) {
      this.sensors.push(new Sensor(d));
      this.log(d, 'Device added.');
    } else if (previous.config.room !== d.room) {
      this.sensors[this.sensors.indexOf(previous)] = new Sensor(d);
      this.log(d, 'Moved from ' + previous.config.room + '. Reset signal history and baseline.');
    } else {
      previous.config = d;
      this.log(d, 'Device renamed.');
    }
    this.activeId = d.id;
    this.save();
  }

  remove(sensor: Sensor) {
    if (this.sensors.length === 1) return;
    this.sensors = this.sensors.filter(s => s !== sensor);
    this.log(sensor.config, 'Device removed.');
    this.activeId = this.sensors[0].config.id;
    this.save();
  }

  toggle() {
    const s = this.current;
    s.online = !s.online;
    s.calibrator = null;
    if (s.online) {
      s.sessionFrames = 0;
      s.setConnection('connecting', this.log);
      this.log(s.config, 'Reconnecting (simulated)…');
    } else {
      s.setConnection('disconnected', this.log);
      this.log(s.config, 'Disconnected · simulation paused.');
    }
  }

  changeScenario(scenario: ScenarioId) {
    const s = this.current;
    s.sim.setScenario(scenario);
    if (s.calibrator) {
      s.calibrator = null;
      if (s.online) s.setConnection('connected_live', this.log);
      this.log(s.config, 'Calibration canceled after scenario change.');
    }
    this.log(s.config, 'Simulating ' + scenarios[scenario] + '.');
  }

  calibrate() {
    const s = this.current;
    s.calibrator = new BaselineCalibrator();
    s.setConnection('calibrating', this.log);
    this.log(s.config, 'Capturing empty-room baseline.', 'calibration', '#1c64d8');
  }

  acknowledge(sensor: Sensor) {
    sensor.detector.acknowledgeAlert();
    sensor.snapshot.result.alertActive = false;
    this.log(sensor.config, 'Alert acknowledged.');
  }
}

export function useSite(running: boolean) {
  const [site] = useState(() => new Site());
  const [, update] = useState(0);
  function redraw() { update(n => n + 1); }
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      for (const sensor of site.sensors) sensor.advance(site.log);
      redraw();
    }, 1000 / FPS);
    return () => clearInterval(timer);
  }, [running, site]);
  return { site, redraw };
}
export type { Site };
