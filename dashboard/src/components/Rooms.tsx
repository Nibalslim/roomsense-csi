import { useEffect, useRef, useState, type FormEvent } from 'react';
import { type Device, type Sensor, type Site, validate } from '../sim/rooms';
import { STATUS_META } from './panels';
import { ConnectionPill, formatDuration, systemStatus, systemSummary } from './connection';
import { FPS } from '../sim/rooms';

export function RoomIcon({ room }: { room: string }) {
  const path = /kitchen/i.test(room)
    ? 'M4 3v5q0 3 3 3t3-3V3 M7 3v18 M19 3q-5 2-5 10h5 M19 3v18'
    : /hall|door|entry/i.test(room)
      ? 'M3 21h18 M5 21V3h14v18 M9 21V7h10 M12 14h.1'
      : /desk|office|study/i.test(room)
        ? 'M3 4h18v12H3z M12 16v4 M7 20h10'
        : /bed/i.test(room)
          ? 'M3 5v15 M21 20v-8H3 M3 17h18 M6 12V8h5v4 M12 9h6q3 0 3 3'
          : 'M5 12V8q0-3 3-3h8q3 0 3 3v4 M5 14h14v-2a2 2 0 0 1 4 0v4q0 2-2 2H3q-2 0-2-2v-4a2 2 0 0 1 4 0z M5 18v2 M19 18v2';
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={path}/></svg>;
}

function DeviceEditor({ site, previous, close }: { site: Site; previous?: Sensor; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState(false);
  const rooms = [...new Set(site.configs.map(d => d.room))];
  const [room, setRoom] = useState(previous?.config.room ?? '');
  const proposed = (n: number) => 'CSI-' + String(n).padStart(2,'0');
  let index = site.sensors.length + 1;
  while (site.sensors.some(s => s.config.id.toUpperCase() === proposed(index))) index++;
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const clean = (key: string) => String(data.get(key) ?? '').trim();
    const target = room.trim();
    const config = { id: clean('id'), name: clean('name'),
      room: rooms.find(r => r.toLowerCase() === target.toLowerCase()) ?? target };
    const invalid = validate(config, site.sensors.filter(s => s !== previous).map(s => s.config));
    if (invalid) return setError(invalid);
    site.configure(config, previous);
    close();
  }

  return <dialog ref={dialog} className="editor" aria-labelledby="edit-heading" onCancel={close}>
    <form onSubmit={submit}>
      <h2 id="edit-heading">{previous ? 'Edit device' : 'Add device'}</h2>
      <label>Room name<input name="room" autoFocus required maxLength={48} value={room}
        placeholder="Choose a room or type a new one" onChange={e => setRoom(e.target.value)} /></label>
      <div className="suggestions">{rooms.map(r => <button type="button" key={r}
        aria-pressed={room===r} onClick={() => setRoom(r)}>{r}</button>)}</div>
      <label>Device name<input name="name" required maxLength={48} placeholder="e.g. By the window"
        defaultValue={previous?.config.name}/></label>
      <label>Device ID<input name="id" maxLength={32} required readOnly={!!previous}
        defaultValue={previous?.config.id ?? proposed(index)} /></label>
      <p>{previous ? 'Changing rooms resets this device’s baseline and history.' :
        'Use a unique ID for each sensor. Assign more than one device to a room by choosing the same room name.'}</p>
      {error && <p role="alert">{error}</p>}
      {confirm ? <><p>Remove {previous!.config.name} from {previous!.config.room}?</p>
        <div className="tools"><button type="button" className="btn" onClick={() => setConfirm(false)}>Keep device</button>
        <button type="button" className="btn btn-danger" onClick={() => { site.remove(previous!); close(); }}>Confirm removal</button></div></> :
        <div className="tools">
          {previous && site.sensors.length > 1 && <button type="button" className="btn btn-danger" onClick={() => setConfirm(true)}>Remove</button>}
          <button type="button" className="btn" onClick={close}>Cancel</button>
          <button className="btn btn-primary" type="submit">Save device</button>
        </div>}
    </form>
  </dialog>;
}

export function exportRooms(devices: Device[]) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(devices, null, 2)], {type: 'application/json'}));
  link.download = 'rooms.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function Rooms({ site, redraw }: { site: Site; redraw: () => void }) {
  const [editor, setEditor] = useState<'add' | 'edit' | null>(null);
  const groups = new Map<string, Sensor[]>();
  for (const s of site.sensors) {
    const key = s.config.room;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(s);
  }
  const selected = site.current;
  const system = systemStatus(site.sensors.map(s => s.connection));
  return <>
    <div className="page-head" id="overview">
      <div><h1>Rooms &amp; devices</h1>
        <p className="page-sub">{groups.size} {groups.size === 1 ? 'room' : 'rooms'} · {systemSummary(site.sensors.map(s => s.connection))} · Simulated data</p>
      </div>
      <div className="tools">
        <ConnectionPill state={system.state} simulated />
        <button className="btn" onClick={() => exportRooms(site.configs)}>Export rooms</button>
        <button className="btn btn-primary" onClick={() => setEditor('add')}>+ Add device</button>
      </div>
    </div>
    {site.storageWarning && <p role="alert">Browser storage is unavailable. Export rooms to keep a copy of your assignments.</p>}
    <div className="rooms">{[...groups].map(([room, sensors]) =>
      <section className="room" key={room} aria-label={room}>
        <h2><RoomIcon room={room}/>{room}</h2>
        {sensors.map(s => {
          const meta = STATUS_META[s.snapshot.result.classification];
          return <button key={s.config.id} className="device" aria-pressed={s === selected}
            onClick={() => { site.activeId = s.config.id; redraw(); }}>
            <span className="device-name">{s.config.name} <small>{s.config.id}</small></span>
            <span className="reading" style={{ color: s.online ? meta.color : '#646f82' }}>
              <span><i/>{!s.online ? 'No readings' : meta.label}</span>
              <small>{s.online ? Math.round(s.snapshot.rssi) + ' dBm' : '—'}</small>
            </span>
            <span className="conn-row">
              <ConnectionPill state={s.connection} simulated />
              <small>{s.online ? `${FPS} frames/s` : `last frame ${formatDuration(s.lastFrameAgeS())} ago`}
                {' · '}{formatDuration(s.connectionAgeS())} in state</small>
            </span>
          </button>;
        })}
      </section>
    )}</div>
    {site.sensors.filter(s => s.online && s.snapshot.result.alertActive).map(s =>
      <div className="alert-banner" role="alert" key={s.config.id}>
        <span className="alert-title">INTRUSION ALERT</span>
        <p>{s.config.room} · {s.config.name} ({s.config.id}) · Simulated entry</p>
        <button className="btn btn-danger" onClick={() => { site.acknowledge(s); redraw(); }}>Acknowledge</button>
      </div>)}
    <div className="selection">
      <h2>{selected.config.room} <span>/</span> {selected.config.name} <small>{selected.config.id}</small></h2>
      <div className="tools">
        <button className="btn" onClick={() => setEditor('edit')}>Edit device</button>
        <button className="btn" onClick={() => {site.toggle(); redraw();}}>{selected.online ? 'Simulate disconnect' : 'Reconnect'}</button>
      </div>
    </div>
    {editor && <DeviceEditor site={site} previous={editor === 'edit' ? selected : undefined}
      close={() => { setEditor(null); redraw(); }} />}
  </>;
}
