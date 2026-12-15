/* Explicit per-device connection states, shared by the Connect page,
   the live receiver view and the simulation. Mirrors the Python state
   machine in csi/connection.py — keep labels/thresholds in sync. */

export type ConnectionState =
  | 'not_connected'
  | 'connecting'
  | 'calibrating'
  | 'connected_live'
  | 'degraded'
  | 'disconnected';

export const CONNECTION_META: Record<
  ConnectionState,
  { label: string; color: string; bg: string; border: string; desc: string }
> = {
  not_connected: {
    label: 'Not connected',
    color: '#475467',
    bg: '#eef1f5',
    border: '#cbd3de',
    desc: 'Receiver is listening; no frame from this board has ever arrived.',
  },
  connecting: {
    label: 'Connecting',
    color: '#175cd3',
    bg: '#eaf1fe',
    border: '#a9c6f5',
    desc: 'First frames are arriving; the stream is not stable yet.',
  },
  calibrating: {
    label: 'Calibrating',
    color: '#175cd3',
    bg: '#eaf1fe',
    border: '#a9c6f5',
    desc: 'Connected. Building the empty-room baseline — keep the room empty.',
  },
  connected_live: {
    label: 'Connected · live',
    color: '#0f5c36',
    bg: '#e9f6ef',
    border: '#a9d8bf',
    desc: 'Calibrated and streaming at a healthy frame rate.',
  },
  degraded: {
    label: 'Degraded',
    color: '#93370d',
    bg: '#fdf0e3',
    border: '#f0c48c',
    desc: 'Connected, but frames are slow or intermittent. Check WiFi signal and channel traffic.',
  },
  disconnected: {
    label: 'Disconnected',
    color: '#b42318',
    bg: '#fdecea',
    border: '#f3b3ad',
    desc: 'Was connected, then silent for 5 seconds. Check power and WiFi; the baseline is kept.',
  },
};

export const CONNECTION_ORDER: ConnectionState[] = [
  'not_connected',
  'connecting',
  'calibrating',
  'connected_live',
  'degraded',
  'disconnected',
];

export function isConnectionState(value: unknown): value is ConnectionState {
  return typeof value === 'string' && value in CONNECTION_META;
}

export function ConnectionPill({
  state,
  simulated = false,
}: {
  state: ConnectionState;
  simulated?: boolean;
}) {
  const meta = CONNECTION_META[state];
  return (
    <span
      className={`conn-pill conn-${state}`}
      style={{ color: meta.color, background: meta.bg, borderColor: meta.border }}
      title={meta.desc}
    >
      <span className="conn-dot" style={{ background: meta.color }} aria-hidden />
      {meta.label}
      {simulated && <span className="conn-sim">simulated</span>}
    </span>
  );
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '—';
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

/** One overall status derived from per-device states (mirrors Python). */
export function systemStatus(states: ConnectionState[]): {
  state: ConnectionState;
  counts: Record<ConnectionState, number>;
  live: number;
  total: number;
} {
  const counts = Object.fromEntries(
    CONNECTION_ORDER.map(s => [s, states.filter(x => x === s).length]),
  ) as Record<ConnectionState, number>;
  const total = states.length;
  const live = counts.connected_live;
  let state: ConnectionState;
  if (total === 0 || counts.not_connected === total) state = 'not_connected';
  else if (live === total) state = 'connected_live';
  else if (counts.disconnected === total) state = 'disconnected';
  else if (live > 0 || counts.degraded > 0) state = 'degraded';
  else if (counts.calibrating > 0) state = 'calibrating';
  else if (counts.connecting > 0) state = 'connecting';
  else if (counts.disconnected > 0) state = 'disconnected';
  else state = 'not_connected';
  return { state, counts, live, total };
}

export function systemSummary(states: ConnectionState[]): string {
  const { counts, live, total } = systemStatus(states);
  const parts = [`${live} of ${total} live`];
  for (const s of CONNECTION_ORDER) {
    if (s !== 'connected_live' && counts[s] > 0) {
      parts.push(`${counts[s]} ${CONNECTION_META[s].label.toLowerCase()}`);
    }
  }
  return parts.join(' · ');
}
