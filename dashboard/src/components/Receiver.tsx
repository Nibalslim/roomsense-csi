import { useEffect, useState } from 'react';
import type { Device } from '../sim/rooms';
import { RoomIcon } from './Rooms';

interface Reading extends Device {
  state: string; age: number | null; score: number | null; rssi: number | null;
  frames: number; calibrated: boolean; buffered: number;
}
interface Snapshot {
  source: 'simulated' | 'esp32';
  devices: Reading[];
  rejected: number;
  calibration_frames: number;
  events: (Device & { state: string; age: number })[];
}

const states: Record<string, [string,string]> = {
  waiting: ['Waiting for data', '#606c7e'], offline: ['Offline', '#606c7e'],
  calibrating: ['Calibrating', '#1c64d8'], warming_up: ['Collecting samples', '#1c64d8'],
  empty: ['Empty', '#177245'], presence_still: ['Still presence', '#1c64d8'],
  movement: ['Movement', '#a15c07'], intrusion_alert: ['Intrusion alert', '#b42318'],
  device_anomaly: ['Device anomaly', '#6941c6'],
};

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

  if (!data) return <main className="receiver"><h1>CSI WiFi · Local receiver</h1>
    <p role="status">{failed ? 'Receiver unavailable. Readings hidden while reconnecting…' : 'Waiting for receiver…'}</p></main>;

  const rooms = new Map<string, Reading[]>();
  for (const d of data.devices) {
    if (!rooms.has(d.room)) rooms.set(d.room, []);
    rooms.get(d.room)!.push(d);
  }
  const simulated = data.source === 'simulated';
  return <main className="receiver">
    <div className="page-head">
      <div><h1>CSI WiFi · Room monitor</h1>
        <p className="page-sub">{rooms.size} rooms · {data.devices.length} devices · {data.rejected} rejected frames</p>
      </div>
      <strong className="page-meta sim-chip">{simulated ? 'Simulated data · Python' : 'UDP receiver · Unverified ESP32 input'}</strong>
    </div>
    <div className="sim-banner"><p>{simulated
      ? 'The Python simulation changes activity every 10 seconds. Each sensor has its own signal and baseline.'
      : 'Keep rooms empty during initial calibration. A sensor goes offline after five seconds without valid data. Device IDs and room assignments are configured locally.'}</p></div>
    <div className="rooms">{[...rooms].map(([room, sensors]) =>
      <section className="room" key={room} aria-label={room}>
        <h2><RoomIcon room={room}/>{room}</h2>
        {sensors.map(d => <div className="device" key={d.id}>
          <div className="device-name">{d.name}<small>{d.id}</small></div>
          <div className="reading" style={{color:states[d.state][1]}}>
            <span><i/>{states[d.state][0]}</span>
            {d.rssi !== null && <small>{Math.round(d.rssi)} dBm</small>}
          </div>
          {d.state === 'calibrating' && <p>{d.buffered} / {data.calibration_frames} samples</p>}
          {d.score !== null && <p>Deviation {d.score.toFixed(2)} σ</p>}
          <p>{d.age === null ? 'No samples yet' : d.frames + ' frames · ' + Math.floor(d.age) + 's ago'}</p>
        </div>)}
      </section>)}</div>
    <section className="panel">
      <div className="panel-head"><h2>All rooms · Event log</h2><span className="panel-meta">Newest first</span></div>
      {data.events.length === 0 && <div className="log-empty">Waiting for the first device.</div>}
      {data.events.map((e,i) => <div className={'event' + (e.state === 'intrusion_alert' ? ' event-alert' : '')} key={i}>
        <time>{Math.floor(e.age)}s ago</time><span>{e.room} · {e.name} ({e.id})</span>
        <strong style={{color:states[e.state][1]}}>{states[e.state][0]}</strong>
      </div>)}
    </section>
    <p className="card-sub">Room names identify assigned sensors. Radio changes can extend across rooms. This prototype cannot verify who entered.</p>
  </main>;
}
