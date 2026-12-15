import { useState } from 'react';
import { useSite, FPS, CALIBRATION_SECONDS } from './sim/rooms';
import { Rooms } from './components/Rooms';
import {
  AnomalyChart,
  Gauge,
  Heatmap,
  Waveform,
} from './components/charts';
import ReplayPanel from './components/ReplayPanel';
import Connect from './components/Connect';
import { ConnectionPill, formatDuration, systemSummary } from './components/connection';
import {
  Esp32Panel,
  EventLog,
  ScenarioPicker,
  STATUS_META,
} from './components/panels';

export default function App() {
  // Live hardware is the primary path (Connect onboarding); the browser
  // simulation and recorded replay are secondary, labeled simulated.
  const [mode, setMode] = useState<'connect' | 'simulation' | 'replay'>(() => {
    const m = new URLSearchParams(window.location.search).get('mode');
    return m === 'replay' || m === 'simulation' ? m : 'connect';
  });
  const { site, redraw } = useSite(mode === 'simulation');
  const sensor = site.current;
  const { history: historyRef, selected, baseline: baselineSource, snapshot } = sensor;
  const { events } = site;
  const scenario = sensor.sim.currentScenario;
  const calibrating = !!sensor.calibrator;
  const calibProgress = (sensor.calibrator?.frameCount ?? 0) / (FPS * CALIBRATION_SECONDS);
  const { result, tick } = snapshot;
  const classification = result.classification;
  const meta = STATUS_META[classification];

  const navIcon = (d: string) => (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d={d} />
    </svg>
  );

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <span className="brand-mark" aria-hidden>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
              <path d="M4.5 10.5a11 11 0 0 1 15 0" />
              <path d="M7.5 14a6.5 6.5 0 0 1 9 0" />
              <circle cx="12" cy="17.6" r="1.4" fill="currentColor" stroke="none" />
            </svg>
          </span>
          <span>
            <span className="brand-name">RoomSense CSI</span>
            <br />
            <span className="brand-sub">Presence &amp; intrusion sensing</span>
          </span>
        </div>

        {mode === 'simulation' ? (
        <nav className="side-nav" aria-label="Dashboard sections">
          <a href="#overview" className="active">{navIcon('M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z')}Overview</a>
          {sensor.online && <>
          <a href="#signal">{navIcon('M3 12h4l2.5-6 4 12 2.5-6H21')}Signal</a>
          <a href="#detection">{navIcon('M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6l7-3z')}Detection</a>
          </>}
          <a href="#events">{navIcon('M5 4h14v16H5zM9 9h6M9 13h6M9 17h4')}Event log</a>
          <a href="#hardware">{navIcon('M7 7h10v10H7zM10 2v3M14 2v3M10 19v3M14 19v3M2 10h3M2 14h3M19 10h3M19 14h3')}Hardware</a>
        </nav>
        ) : mode === 'connect' ? (
          <nav className="side-nav" aria-label="Connect sections">
            <a href="#receiver-states" className="active">{navIcon('M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z')}What you will see</a>
            <a href="#setup">{navIcon('M7 7h10v10H7zM10 2v3M14 2v3M10 19v3M14 19v3M2 10h3M2 14h3M19 10h3M19 14h3')}Setup steps</a>
            <a href="#troubleshooting">{navIcon('M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z')}Troubleshooting</a>
          </nav>
        ) : (
          <nav className="side-nav" aria-label="Replay sections">
            <a href="#recording">Recorded run</a>
            <a href="#playback">Playback</a>
            <a href="#recorded-events">Recorded events</a>
          </nav>
        )}

        <div className="sidebar-foot">
          <div className="sf-row">
            <span className="sf-label">Data source</span>
            <span className="sf-value sf-sim">{mode === 'connect' ? 'ESP32 (live)' : mode === 'replay' ? 'Simulated replay' : 'Simulated'}</span>
          </div>
          <div className="sf-row">
            <span className="sf-label">ESP32</span>
            <span className="sf-value">{mode === 'connect' ? 'Connect via receiver' : mode === 'simulation' ? systemSummary(site.sensors.map(x => x.connection)) : 'Not connected'}</span>
          </div>
          <div className="sf-row">
            <span className="sf-label">Stream</span>
            <span className="sf-value">{mode === 'connect' ? 'UDP 5500 · local receiver' : mode === 'replay' ? '20 Hz · 2 decisions/s' : `64 subcarriers · ${FPS} fps`}</span>
          </div>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <div className="topbar-inner">
            <div className="breadcrumb">
              <span className="crumb-site">{mode === 'simulation' ? sensor.config.room : mode === 'connect' ? 'Live hardware' : 'Single room'}</span>
              <span className="crumb-sep">/</span>
              <span className="crumb-room">{mode === 'simulation' ? sensor.config.name + ' · ' + sensor.config.id : mode === 'connect' ? 'Connect your ESP32' : 'Recorded run'}</span>
            </div>
            <div className="topbar-spacer" />
            {/* Primary path first: connect real hardware. Simulation and
                replay are secondary and labeled simulated. */}
            <div className="mode-toggle" role="group" aria-label="Data mode">
              <button type="button" className={mode === 'connect' ? 'active' : ''} aria-pressed={mode === 'connect'} onClick={() => setMode('connect')}>Connect ESP32</button>
              <button type="button" className={mode === 'simulation' ? 'active' : ''} aria-pressed={mode === 'simulation'} onClick={() => setMode('simulation')}>Try without hardware</button>
              <button type="button" className={mode === 'replay' ? 'active' : ''} aria-pressed={mode === 'replay'} onClick={() => setMode('replay')}>Replay</button>
            </div>
            {mode === 'connect' ? (
              <span className="live-chip"><span className="live-dot" />Live hardware</span>
            ) : (
              <span className="sim-chip"><span className="sim-dot" />Simulated data</span>
            )}
          </div>
        </header>

        <main className="page">
          {mode === 'connect' ? (
            <Connect onTrySimulation={() => setMode('simulation')} onReplay={() => setMode('replay')} />
          ) : mode === 'replay' ? (
            <>
              <div className="page-head"><div><h1>Single-room replay</h1>
              <p className="page-sub">Recorded Python simulation · 10 min · 20 Hz. The multi-room simulation is paused.</p></div></div>
              <ReplayPanel />
            </>
          ) : (
          <>
          <Rooms site={site} redraw={redraw} />
          <div className="grid">
            {!sensor.online ? (
              <section className="panel span-12"><div className="panel-body">
                <div className="conn-row">
                  <ConnectionPill state={sensor.connection} simulated />
                  <span>Disconnected {formatDuration(sensor.connectionAgeS())} ago ·
                    last frame {formatDuration(sensor.lastFrameAgeS())} ago.
                    Readings are unavailable; other devices continue running.
                    Use Reconnect to bring it back.</span>
                </div>
              </div></section>
            ) : <>
            {/* Room status + anomaly gauge */}
            <section className="panel span-8" aria-label="Selected sensor">
              <div className="panel-head">
                <h2>Device status</h2>
                <span className="conn-row">
                  <ConnectionPill state={sensor.connection} simulated />
                  <span className="panel-meta">{FPS} frames/s · last frame {formatDuration(sensor.lastFrameAgeS())} ago · {formatDuration(sensor.connectionAgeS())} in state</span>
                </span>
              </div>
              <div className="panel-body">
                <div className="status-layout">
                  <div className={`status-main status-${classification}`}>
                    <div className="status-line">
                      <span className="status-dot" />
                      <span className="status-value">{meta.label}</span>
                    </div>
                    <p className="status-desc">{meta.desc}</p>
                    <div className="rule-rows" aria-label="Classification rules">
                      {(
                        [
                          ['device-anomaly', 'Device anomaly', 'dropout ≥ 12%'],
                          ['intrusion', 'Intrusion', 'score ≥ 70'],
                          ['movement', 'Movement', 'motion energy ≥ 0.035'],
                          ['presence', 'Presence', 'static offset ≥ 0.050'],
                          ['empty', 'Empty', 'none of the above'],
                        ] as const
                      ).map(([id, name, cond]) => (
                        <div key={id} className={`rule-row${classification === id ? ' active' : ''}`}>
                          <span className="r-dot" style={{ background: STATUS_META[id].color }} />
                          <span className="r-name">{name}</span>
                          <span className="r-cond">{cond}</span>
                        </div>
                      ))}
                    </div>
                    <div className="metric-table">
                      <div className="metric-grid">
                        <div className="metric">
                          <div className="m-label">Static offset</div>
                          <div className="m-value">{(result?.staticOffset ?? 0).toFixed(3)}</div>
                          <div className="m-note">profile vs. baseline</div>
                        </div>
                        <div className="metric">
                          <div className="m-label">Motion energy</div>
                          <div className="m-value">{(result?.motionEnergy ?? 0).toFixed(3)}</div>
                          <div className="m-note">frame Δ energy</div>
                        </div>
                        <div className="metric">
                          <div className="m-label">Dropout</div>
                          <div className="m-value">
                            {Math.round((result?.dropoutFraction ?? 0) * 100)}
                            <span className="m-unit">%</span>
                          </div>
                          <div className="m-note">of 64 subcarriers</div>
                        </div>
                        <div className="metric">
                          <div className="m-label">RSSI / noise</div>
                          <div className="m-value">
                            {snapshot ? `${Math.round(snapshot.rssi)} / ${Math.round(snapshot.noiseFloor)}` : '—'}
                            <span className="m-unit">dBm</span>
                          </div>
                          <div className="m-note">simulated radio</div>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div className="gauge-cell">
                    <Gauge score={result?.anomalyScore ?? 0} />
                    <div className="gauge-note">Intrusion threshold ≥ 70</div>
                  </div>
                </div>
              </div>
            </section>

            {/* Scenario picker */}
            <section className="panel span-4">
              <div className="panel-head">
                <h2>Simulated scenario</h2>
                <span className="panel-meta">Input</span>
              </div>
              <div className="panel-body" style={{ flex: 'none' }}>
                <p className="card-sub" style={{ marginBottom: 0 }}>
                  Choose an activity for this sensor. Other sensors keep running independently.
                </p>
              </div>
              <div className="panel-body flush" style={{ borderTop: '1px solid var(--border)' }}>
                <ScenarioPicker scenario={scenario} onChange={s => {site.changeScenario(s); redraw();}} />
              </div>
            </section>

            {/* Heatmap */}
            <section className="panel span-8" id="signal">
              <div className="panel-head">
                <h2>Subcarrier heatmap</h2>
                <span className="panel-meta">64 subcarriers × 16 s · amplitude</span>
              </div>
              <div className="panel-body">
                <p className="card-sub">
                  Amplitude of every subcarrier over time (newest at right). Click a
                  row to inspect that subcarrier in the waveform below.
                </p>
                <Heatmap history={historyRef} tick={tick} selected={selected} onSelect={n => {sensor.selected = n; redraw();}} />
                <div className="color-scale" aria-hidden />
                <div className="chart-axis">
                  <span>−16 s</span>
                  <span>amplitude low → high · selected subcarrier #{selected}</span>
                  <span>now</span>
                </div>
              </div>
            </section>

            {/* Calibration */}
            <section className="panel span-4">
              <div className="panel-head">
                <h2>Baseline calibration</h2>
                <span className="panel-meta">{CALIBRATION_SECONDS} s capture</span>
              </div>
              <div className="panel-body">
                <p className="card-sub">
                  Capture the empty room's channel profile. Detection then measures
                  every frame against it. Calibrate with nobody in the room —
                  whatever is present becomes “normal”.
                </p>
                <button
                  className="btn btn-primary btn-block"
                  onClick={() => { site.calibrate(); redraw(); }}
                  disabled={calibrating || scenario !== 'empty'}
                >
                  {calibrating
                    ? `Calibrating… ${Math.round(calibProgress * 100)}%`
                    : baselineSource.startsWith('Calibrated')
                      ? 'Recalibrate baseline'
                      : 'Calibrate baseline'}
                </button>
                {calibrating && (
                  <div className="progress" aria-hidden>
                    <div style={{ width: `${calibProgress * 100}%` }} />
                  </div>
                )}
                <ol className="calib-steps">
                  <li>Make sure the monitored room is empty.</li>
                  <li>Capture the channel profile for {CALIBRATION_SECONDS} seconds.</li>
                  <li>Every later frame is scored against that profile.</li>
                </ol>
                <div className="kv-rows">
                  <div className="kv-row">
                    <span className="kv-label">Current baseline</span>
                    <span className="kv-value">{baselineSource}</span>
                  </div>
                  <div className="kv-row">
                    <span className="kv-label">Stream</span>
                    <span className="kv-value">64 subcarriers · {FPS} fps · simulated</span>
                  </div>
                  <div className="kv-row">
                    <span className="kv-label">Intrusion threshold</span>
                    <span className="kv-value">anomaly score ≥ 70</span>
                  </div>
                  <div className="kv-row">
                    <span className="kv-label">History window</span>
                    <span className="kv-value">16 s · 240 frames</span>
                  </div>
                </div>
              </div>
            </section>

            {/* Waveform */}
            <section className="panel span-6">
              <div className="panel-head">
                <h2>Amplitude waveform</h2>
                <span className="panel-meta">Normalized · 16 s</span>
              </div>
              <div className="panel-body">
                <p className="card-sub">
                  Mean amplitude across all subcarriers against the subcarrier
                  selected in the heatmap.
                </p>
                <div className="chart-frame">
                  <Waveform history={historyRef} tick={tick} selected={selected} />
                </div>
                <div className="legend">
                  <span><span className="swatch" style={{ background: '#4b5568' }} />Mean of 64 subcarriers</span>
                  <span><span className="swatch" style={{ background: '#1c64d8' }} />Subcarrier #{selected}</span>
                </div>
              </div>
            </section>

            {/* Anomaly timeline */}
            <section className="panel span-6" id="detection">
              <div className="panel-head">
                <h2>Anomaly score</h2>
                <span className="panel-meta">0–100 · 16 s</span>
              </div>
              <div className="panel-body">
                <p className="card-sub">
                  The score combines changes in the channel profile and motion.
                  A score of 70 or more for 0.2 seconds triggers an alert unless
                  the detector identifies a device fault.
                </p>
                <div className="chart-frame">
                  <AnomalyChart history={historyRef} tick={tick} />
                </div>
                <div className="chart-axis">
                  <span>−16 s</span>
                  <span>now</span>
                </div>
              </div>
            </section>

            </>}
            {/* Event log */}
            <section className="panel span-5" id="events">
              <div className="panel-head">
                <h2>All rooms · Event log</h2>
                <span className="panel-meta">{events.length} events · newest first</span>
              </div>
              <div className="panel-body flush">
                <EventLog events={events} />
                <div className="log-foot">
                  Status transitions, alerts and operator actions are recorded here
                  for the current session.
                </div>
              </div>
            </section>

            {/* ESP32 */}
            <section className="panel span-7" id="hardware">
              <div className="panel-head">
                <h2>ESP32 hardware</h2>
                <span className="panel-meta">Setup</span>
              </div>
              <div className="panel-body">
                <Esp32Panel />
              </div>
            </section>
          </div>
          </>
          )}

          <footer className="footer">
            <span>RoomSense CSI — detection from WiFi Channel State Information. No cameras, no packet inspection.</span>
            <span>{mode === 'connect' ? 'Live dashboard runs on your receiver · python3 rooms.py' : 'Simulated data · no ESP32 connected'}</span>
          </footer>
        </main>
      </div>
    </div>
  );
}
