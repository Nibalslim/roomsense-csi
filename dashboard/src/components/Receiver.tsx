import { useEffect, useState } from 'react';
import type { Device } from '../sim/rooms';
import { RoomIcon } from './Rooms';
import {
  CONNECTION_META,
  ConnectionPill,
  formatDuration,
  isConnectionState,
  systemStatus,
  systemSummary,
  type ConnectionState,
} from './connection';

/* Live receiver view, served by rooms.py on loopback. Primary path is a
   real ESP32 streaming UDP frames; --simulate serves the same view with
   simulated data, labeled as such. Every device carries an explicit
   connection state (not connected / connecting / calibrating /
   connected · live / degraded / disconnected) from the Python state
   machine in csi/connection.py, plus frames/sec, last-frame time and
   time in state. Detection state is shown separately once live. */

interface Reading extends Device {
  state: string; age: number | null; score: number | null; rssi: number | null;
  frames: number; calibrated: boolean; buffered: number;
  connection_state?: string; time_in_state_s?: number;
  last_frame_age_s?: number | null; frames_per_second?: number | null;
  ever_connected?: boolean; reconnects?: number;
}
interface SnapshotEvent extends Device {
  state: string; age: number; kind?: string;
  connection_state?: string; previous_state?: string | null;
}
interface Snapshot {
  source: 'simulated' | 'esp32';
  devices: Reading[];
  rejected: number;
  calibration_frames: number;
  events: SnapshotEvent[];
  system?: { state: string; live: number; total: number };
}

const detectionStates: Record<string, [string, string]> = {
  waiting: ['Waiting for data', '#606c7e'], offline: ['No readings', '#606c7e'],
  calibrating: ['Calibrating', '#1c64d8'], warming_up: ['Collecting samples', '#1c64d8'],
  empty: ['Empty', '#177245'], presence_still: ['Still presence', '#1c64d8'],
  movement: ['Movement', '#a15c07'], intrusion_alert: ['Intrusion alert', '#b42318'],
  device_anomaly: ['Device anomaly', '#6941c6'],
};

/** Connection state from the snapshot, with a fallback for older receivers. */
function connectionOf(d: Reading): ConnectionState {
  if (isConnectionState(d.connection_state)) return d.connection_state;
  if (d.frames === 0) return 'not_connected';
  if (d.state === 'offline') return 'disconnected';
  if (!d.calibrated || d.state === 'calibrating') return 'calibrating';
  if (d.state === 'warming_up') return 'connecting';
  return 'connected_live';
}

export default function Receiver() {
  const [data, setData] = useState<Snapshot | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let closed = false;
    let timer = 0;
    const controller = new AbortController();
    async function read() {
      try {
        const response = await fetch('/snapshot.json', {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(3000)]),
          cache: 'no-store',
        });
        if (!response.ok) throw new Error();
        const state: Snapshot = await response.json();
        if (!closed) { setData(state); setFailed(false); }
      } catch {
        if (!closed) { setData(null); setFailed(true); }
      } finally {
        if (!closed) timer = window.setTimeout(read, 500);
      }
    }
    read();
    return () => { closed = true; clearTimeout(timer); controller.abort(); };
  }, []);

  if (!data) return <main className="receiver"><h1>RoomSense CSI · Local receiver</h1>
    <div className="conn-row" role="status">
      <ConnectionPill state="connecting" />
      <span>{failed
        ? 'Receiver unavailable — dashboard disconnected, retrying…'
        : 'Connecting to the local receiver…'}</span>
    </div></main>;

  const rooms = new Map<string, Reading[]>();
  for (const d of data.devices) {
    if (!rooms.has(d.room)) rooms.set(d.room, []);
    rooms.get(d.room)!.push(d);
  }
  const simulated = data.source === 'simulated';
  const connections = data.devices.map(connectionOf);
  const system = systemStatus(connections);
  const totalFps = data.devices.reduce(
    (sum, d) => sum + (d.frames_per_second ?? 0), 0);
  const anyCalibrating = connections.includes('calibrating');
  const anyDisconnected = connections.includes('disconnected');
  const anyDegraded = connections.includes('degraded');

  return <main className="receiver">
    <div className="page-head">
      <div><h1>RoomSense CSI · Room monitor</h1>
        <p className="page-sub">{rooms.size} rooms · {data.devices.length} devices · {data.rejected} rejected frames
          {' · '}{totalFps.toFixed(0)} frames/s · {systemSummary(connections)}</p>
      </div>
      <span className="conn-row">
        <span className="panel-meta">{simulated ? 'Simulated data · Python' : 'System status'}</span>
        <ConnectionPill state={system.state} simulated={simulated} />
      </span>
    </div>

    {!simulated && system.state === 'not_connected' && (
      <section className="panel connect-waiting" aria-label="Connect your ESP32">
        <div className="panel-head"><h2>Waiting for your ESP32</h2>
          <span className="panel-meta">Listening on UDP 5500</span></div>
        <div className="panel-body">
          <ol className="calib-steps connect-steps">
            <li>Flash the board (<code>pio run -d firmware -t upload</code>) with <code>firmware/csi_local_config.h</code> set: WiFi credentials, this computer’s LAN IP as <code>RECEIVER_IP</code>, port 5500.</li>
            <li>Give the board a <code>DEVICE_ID</code> that matches an entry in <code>rooms.json</code> ({data.devices.map(d => d.id).join(', ')}).</li>
            <li>Power it on, on the same WiFi network. Its pill switches to <strong>Connecting</strong>, then <strong>Calibrating</strong> — keep the room empty for the first {data.calibration_frames} frames.</li>
          </ol>
          <p className="card-sub">Nothing arriving? Check the receiver console — it names rejected frames and unknown device IDs. A firewall blocking inbound UDP 5500 is the usual culprit.</p>
        </div>
      </section>
    )}
    {!simulated && anyCalibrating && (
      <div className="sim-banner live-banner"><p>
        <strong>Calibrating.</strong> Keep each calibrating room empty until its
        baseline completes ({data.calibration_frames} frames).
      </p></div>
    )}
    {!simulated && anyDegraded && (
      <div className="sim-banner warn-banner"><p>
        <strong>Degraded connection.</strong> A device is connected but its
        frames are slow or intermittent. Detection continues; check WiFi
        signal strength and channel traffic if it persists.
      </p></div>
    )}
    {!simulated && anyDisconnected && (
      <div className="sim-banner alert-banner-inline"><p>
        <strong>Disconnected device.</strong> A board that was connected has
        been silent for over 5 seconds. Check its power and WiFi — it
        reconnects automatically and keeps its baseline.
      </p></div>
    )}
    {simulated && (
      <div className="sim-banner"><p>
        <strong>Simulated data.</strong> Connection pills show the simulated
        devices’ lifecycle (connecting → calibrating → live); activity
        changes every 10 seconds. Run <code>python3 rooms.py</code> without{' '}
        <code>--simulate</code> to connect a real ESP32.
      </p></div>
    )}

    <div className="rooms">{[...rooms].map(([room, sensors]) =>
      <section className="room" key={room} aria-label={room}>
        <h2><RoomIcon room={room}/>{room}</h2>
        {sensors.map(d => {
          const connection = connectionOf(d);
          const detection = detectionStates[d.state] ?? [d.state, '#606c7e'];
          const fps = d.frames_per_second;
          return <div className="device" key={d.id}>
            <div className="device-name">{d.name}<small>{d.id}</small></div>
            <div className="conn-row">
              <ConnectionPill state={connection} simulated={simulated} />
              {(connection === 'connected_live' || connection === 'degraded') && (
                <span className="reading" style={{ color: detection[1] }}>
                  <span><i/>{detection[0]}</span>
                </span>
              )}
              {d.rssi !== null && <small>{Math.round(d.rssi)} dBm</small>}
            </div>
            {connection === 'calibrating' && <>
              <p>{d.buffered} / {data.calibration_frames} calibration samples — keep the room empty</p>
              <div className="progress" aria-hidden>
                <div style={{ width: `${Math.min(100, d.buffered / data.calibration_frames * 100)}%` }} />
              </div>
            </>}
            {connection === 'not_connected' && <p>Not connected — no frames yet from this board</p>}
            {connection === 'connecting' && <p>Connecting — first frames arriving…</p>}
            {connection === 'disconnected' && <p>Disconnected — last frame {formatDuration(d.last_frame_age_s ?? d.age)} ago</p>}
            {connection === 'degraded' && <p>Degraded — frames slow or intermittent</p>}
            {d.score !== null && connection === 'connected_live' &&
              <p>Deviation {d.score.toFixed(2)} σ</p>}
            <p>{d.frames} frames
              {fps !== null && fps !== undefined && <> · {fps.toFixed(0)} frames/s</>}
              {d.last_frame_age_s !== null && d.last_frame_age_s !== undefined &&
                <> · last frame {formatDuration(d.last_frame_age_s)} ago</>}
              {d.time_in_state_s !== undefined &&
                <> · {formatDuration(d.time_in_state_s)} in state</>}
              {!!d.reconnects && <> · {d.reconnects} reconnect{d.reconnects === 1 ? '' : 's'}</>}
            </p>
          </div>;
        })}
      </section>)}</div>
    <section className="panel">
      <div className="panel-head"><h2>All rooms · Event log</h2><span className="panel-meta">Newest first</span></div>
      {data.events.length === 0 && <div className="log-empty">Waiting for the first device.</div>}
      {data.events
        .filter(e => e.kind === 'connection'
          || !['calibrating', 'warming_up', 'offline', 'waiting'].includes(e.state))
        .map((e, i) => {
        const isConnection = e.kind === 'connection' && isConnectionState(e.connection_state);
        const label = isConnection
          ? CONNECTION_META[e.connection_state as ConnectionState].label
          : (detectionStates[e.state]?.[0] ?? e.state);
        const color = isConnection
          ? CONNECTION_META[e.connection_state as ConnectionState].color
          : (detectionStates[e.state]?.[1] ?? '#606c7e');
        return <div className={'event' + (e.state === 'intrusion_alert' ? ' event-alert' : '')} key={i}>
          <time>{formatDuration(e.age)} ago</time>
          <span>{e.room} · {e.name} ({e.id}){isConnection ? ' · connection' : ''}</span>
          <strong style={{ color }}>{label}</strong>
        </div>;
      })}
    </section>
    <p className="card-sub">Room names identify assigned sensors. Radio changes can extend across rooms. This prototype cannot verify who entered.</p>
  </main>;
}
