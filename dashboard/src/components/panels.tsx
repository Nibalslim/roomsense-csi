import type { Classification, ScenarioId } from '../sim/types';

export const STATUS_META: Record<
  Classification,
  { label: string; color: string; desc: string }
> = {
  empty: {
    label: 'Empty',
    color: '#177245',
    desc: 'The channel matches the calibrated empty-room baseline. Nobody is in the monitored space.',
  },
  presence: {
    label: 'Presence',
    color: '#1c64d8',
    desc: 'The channel profile is reshaped versus baseline but barely changing — someone is in the room, mostly still.',
  },
  movement: {
    label: 'Movement',
    color: '#a15c07',
    desc: 'Subcarrier amplitudes are churning over time — a person is moving through the space.',
  },
  intrusion: {
    label: 'Intrusion alert',
    color: '#b42318',
    desc: 'A large, abrupt departure from the empty-room baseline crossed the intrusion threshold. Alerts stay in this simulation. No notifications are sent.',
  },
  'device-anomaly': {
    label: 'Device anomaly',
    color: '#6941c6',
    desc: 'Whole subcarrier bands have flatlined and the noise floor jumped — this is a radio/hardware fault, not a person. It is reported separately so a sick device never looks like an intruder.',
  },
};

export interface LogEvent {
  id: number;
  time: Date;
  kind: 'info' | 'status' | 'alert' | 'calibration';
  color: string;
  message: string;
}

const KIND_LABEL: Record<LogEvent['kind'], string> = {
  info: 'Info',
  status: 'Status',
  alert: 'Alert',
  calibration: 'Calib.',
};

/* ------------------------------------------------------------------ */

const SCENARIOS: Array<{
  id: ScenarioId;
  name: string;
  desc: string;
  color: string;
}> = [
  { id: 'empty', name: 'Empty room', desc: 'Baseline multipath + noise only', color: '#177245' },
  { id: 'presence', name: 'Person present (still)', desc: 'Body shadow + breathing oscillation', color: '#1c64d8' },
  { id: 'walking', name: 'Walking', desc: 'Moving reflector sweeps the subcarriers', color: '#c98a12' },
  { id: 'intrusion', name: 'Intrusion event', desc: 'Abrupt, large channel disruption', color: '#b42318' },
  { id: 'device-anomaly', name: 'Device anomaly', desc: 'Subcarrier dropouts, noise floor spike', color: '#6941c6' },
];

export function ScenarioPicker({
  scenario,
  onChange,
}: {
  scenario: ScenarioId;
  onChange: (s: ScenarioId) => void;
}) {
  return (
    <div className="scenario-list" role="radiogroup" aria-label="Simulated scenario">
      {SCENARIOS.map((s) => (
        <button
          key={s.id}
          role="radio"
          aria-checked={scenario === s.id}
          className={`scenario-btn${scenario === s.id ? ' active' : ''}`}
          onClick={() => onChange(s.id)}
        >
          <span className="s-radio" aria-hidden />
          <span className="s-dot" style={{ background: s.color }} aria-hidden />
          <span>
            <span className="s-name">{s.name}</span>
            <br />
            <span className="s-desc">{s.desc}</span>
          </span>
          <svg
            className="s-check"
            width="15" height="15" viewBox="0 0 24 24" fill="none"
            stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"
            aria-hidden
          >
            <path d="M4 12.5 9.5 18 20 6.5" />
          </svg>
        </button>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */

export function EventLog({ events }: { events: LogEvent[] }) {
  if (events.length === 0) {
    return <div className="log-empty">No events yet. Status changes and alerts will appear here.</div>;
  }
  return (
    <div className="event-log">
      {events.map((e) => (
        <div key={e.id} className={`event${e.kind === 'alert' ? ' event-alert' : ''}`}>
          <time>{e.time.toLocaleTimeString([], { hour12: false })}</time>
          <span className="e-kind" style={{ color: e.color }}>{KIND_LABEL[e.kind]}</span>
          <span className="e-msg">{e.message}</span>
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */

export function Esp32Panel() {
  return <div className="esp32">
    <div className="hw-state"><span className="hw-dot" />
      <span>Browser simulation<small>Live simulation uses a separate 0–100 browser detector. Replay uses a single recorded Python run.</small></span>
    </div>
    <p>Each room name comes from your device assignments. A signal change can carry across rooms.</p>
    <p>To use the local Python receiver, choose <strong>Export rooms</strong> and save <code>rooms.json</code> in the project folder. Match each board’s ID to its device and follow the firmware guide.</p>
    <p>Run <code>python3 rooms.py</code> for a Python simulation or <code>python3 rooms.py --udp-port 5500</code> for configured boards. Open the local address it prints.</p>
    <p>The board build still needs physical testing. Only use sensors in spaces where everyone has agreed to monitoring.</p>
  </div>;
}
