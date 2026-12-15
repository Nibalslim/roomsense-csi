/**
 * REPLAY mode: plays back the recorded output of the real Python pipeline
 * (csi/simulator.py -> csi/processing.py -> csi/detector.py) from
 * public/replay-run.json, produced by ../../verify_simulation.py.
 *
 * This is deliberately NOT the client-side simulation: every
 * classification, anomaly score, feature and heatmap frame shown here was
 * computed by the Python core during the verification run and recorded.
 * The underlying CSI is still simulated -- replay validates pipeline
 * logic, not real-world RF accuracy.
 *
 * Self-contained (inline styles) so it survives dashboard restyles.
 * Deep link: ?mode=replay&t=453 opens paused at the intrusion alert.
 */
import { useEffect, useMemo, useRef, useState } from 'react';

interface Decision {
  t: number;
  classification: string;
  anomaly_score: number;
  mean_shift: number;
  rssi_shift_db: number;
  confidence: number;
  features: {
    relative_variance: number;
    motion_energy: number;
    step_change: number;
    breathing_band_ratio: number;
    motion_band_ratio: number;
    dominant_frequency_hz: number;
    mean_rssi: number;
  };
  ground_truth: string;
  amplitudes: number[];
}

interface ReplayData {
  label: string;
  honesty: string;
  seed: number;
  duration_s: number;
  calibration_s: number;
  baseline_mean_amplitude: number[];
  ground_truth_segments: {
    start_s: number; end_s: number; ground_truth: string;
  }[];
  ground_truth_events: { t: number; event: string }[];
  detection_events: {
    t: number; classification: string; anomaly_score: number;
    ground_truth: string;
  }[];
  metrics_summary: {
    overall_accuracy_all: number;
    quiet_decisions_scored: number;
    overall_accuracy_grace_excluded: number;
    false_alerts_quiet: number;
  };
  decisions: Decision[];
}

const CLASS_COLORS: Record<string, string> = {
  empty: '#64748b',
  presence_still: '#1c64d8',
  movement: '#a15c07',
  intrusion_alert: '#b42318',
  device_anomaly: '#6941c6',
};
const CLASS_LABELS: Record<string, string> = {
  empty: 'Empty',
  presence_still: 'Presence (still)',
  movement: 'Movement',
  intrusion_alert: 'INTRUSION ALERT',
  device_anomaly: 'Device anomaly',
};

function mmss(t: number): string {
  return `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;
}

export default function ReplayPanel() {
  const [data, setData] = useState<ReplayData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(10);
  const [time, setTime] = useState(() => {
    const t = Number(new URLSearchParams(window.location.search).get('t'));
    return Number.isFinite(t) && t > 0 ? t : 0;
  });
  const heatRef = useRef<HTMLCanvasElement>(null);
  const traceRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const embedded = document.getElementById('recorded-run')?.textContent;
    const recording = embedded ? Promise.resolve(new Response(embedded))
      : fetch(`${import.meta.env.BASE_URL}replay-run.json`);
    recording
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((run: ReplayData) => {
        setTime((t) => Math.min(t, run.duration_s));
        setData(run);
      })
      .catch((e) => setError(
        `Could not load replay-run.json (${e.message}). ` +
        'Run python3 verify_simulation.py in the project root to generate it.'));
  }, []);

  useEffect(() => {
    if (!playing || !data) return;
    const timer = window.setInterval(() => {
      setTime((prev) => {
        const next = prev + speed * 0.1;
        if (next >= data.duration_s) {
          setPlaying(false);
          return data.duration_s;
        }
        return next;
      });
    }, 100);
    return () => window.clearInterval(timer);
  }, [playing, speed, data]);

  const decision = useMemo<Decision | null>(() => {
    if (!data) return null;
    let current: Decision | null = null;
    for (const d of data.decisions) {
      if (d.t <= time) current = d;
      else break;
    }
    return current;
  }, [data, time]);

  const gtSegment = data?.ground_truth_segments.find(
    (s) => time >= s.start_s && (time < s.end_s || s.end_s === data.duration_s));

  // Heatmap: last 60 s of recorded amplitudes (64 subcarriers), normalised
  // against the recorded empty-room baseline.
  useEffect(() => {
    const canvas = heatRef.current;
    if (!canvas || !data) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const W = canvas.width;
    const H = canvas.height;
    ctx.fillStyle = '#eef1f6';
    ctx.fillRect(0, 0, W, H);
    const rows = data.decisions.filter((d) => d.t <= time && d.t > time - 60);
    if (!rows.length) return;
    const cw = W / 120; // 60 s at 2 decisions/s
    const ch = H / 64;
    rows.forEach((d, i) => {
      const x = W - (rows.length - i) * cw;
      d.amplitudes.forEach((amp, k) => {
        const ratio = amp / (data.baseline_mean_amplitude[k] || 1);
        const v = Math.max(0, Math.min(1, (ratio - 0.55) / 1.1));
        ctx.fillStyle = `hsl(214 72% ${92 - v * 62}%)`;
        ctx.fillRect(x, H - (k + 1) * ch, Math.ceil(cw), Math.ceil(ch));
      });
    });
  }, [data, time]);

  // Anomaly trace with ground-truth onsets (red) vs detections (ticks).
  useEffect(() => {
    const canvas = traceRef.current;
    if (!canvas || !data) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const W = canvas.width;
    const H = canvas.height;
    ctx.clearRect(0, 0, W, H);
    const peak = Math.max(...data.decisions.map((d) => d.anomaly_score)) * 1.1;
    const x = (t: number) => (t / data.duration_s) * W;
    const y = (s: number) => H - 14 - (s / peak) * (H - 28);
    for (const seg of data.ground_truth_segments) {
      ctx.fillStyle = 'rgba(100,116,139,0.12)';
      ctx.fillRect(x(seg.start_s), 0, x(seg.end_s) - x(seg.start_s), H - 14);
    }
    ctx.beginPath();
    data.decisions.forEach((d, i) => {
      if (i === 0) ctx.moveTo(x(d.t), y(d.anomaly_score));
      else ctx.lineTo(x(d.t), y(d.anomaly_score));
    });
    ctx.strokeStyle = '#17202e';
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.strokeStyle = '#b42318';
    ctx.lineWidth = 1;
    for (const ev of data.ground_truth_events) {
      ctx.beginPath();
      ctx.moveTo(x(ev.t), 0);
      ctx.lineTo(x(ev.t), H - 14);
      ctx.stroke();
    }
    for (const ev of data.detection_events) {
      ctx.fillStyle = CLASS_COLORS[ev.classification] ?? '#333';
      ctx.fillRect(x(ev.t) - 1, H - 12, 2, 10);
    }
    ctx.strokeStyle = '#1c64d8';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(x(time), 0);
    ctx.lineTo(x(time), H - 14);
    ctx.stroke();
  }, [data, time]);

  const box: React.CSSProperties = {
    border: '1px solid var(--border, #e1e4ea)',
    borderRadius: 'var(--radius, 6px)',
    background: 'var(--surface, #fff)',
    padding: 16,
    marginBottom: 16,
  };
  const btn: React.CSSProperties = {
    padding: '6px 14px', borderRadius: 4, cursor: 'pointer',
    border: '1px solid var(--border-strong, #cbd1dc)',
    background: 'var(--surface, #fff)', color: 'var(--text, #17202e)',
    font: 'inherit', fontSize: 13,
  };

  if (error) return <section style={box}><p>{error}</p></section>;
  if (!data) return <section style={box}><p>Loading recorded pipeline run…</p></section>;

  const cls = decision?.classification ?? 'empty';
  const calibrating = time < data.calibration_s || !decision;

  return (
    <section id="recording" style={box} aria-label="Replay of recorded Python pipeline run">
      <h2 style={{ margin: '0 0 4px', fontSize: 15, fontWeight: 600 }}>
        Replay of recorded Python pipeline run (simulated CSI)
      </h2>
      <p style={{ margin: '0 0 12px', fontSize: 13, color: 'var(--text-2, #4b5568)' }}>
        Seed {data.seed} · 10 min at 20 Hz · {data.decisions.length.toLocaleString()} decisions.
        {' '}Accuracy was {(data.metrics_summary.overall_accuracy_all * 100).toFixed(2)}% across all decisions
        and{' '}{(data.metrics_summary.overall_accuracy_grace_excluded * 100).toFixed(1)}% after
        excluding the first 5 seconds of each transition. The detector raised{' '}
        {data.metrics_summary.false_alerts_quiet} false alerts in {data.metrics_summary.quiet_decisions_scored} scored
        quiet windows. Movement counts as correct after an entry. The alert itself is timed separately.
      </p>

      <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', alignItems: 'baseline' }}>
        <div>
          <div style={{ fontSize: 12, textTransform: 'uppercase', letterSpacing: 1 }}>
            Detector says ({mmss(time)})
          </div>
          <div style={{ fontSize: 22, fontWeight: 600, color: CLASS_COLORS[cls] }}>
            {calibrating ? 'Calibrating baseline…' : CLASS_LABELS[cls]}
          </div>
        </div>
        <div>
          <div style={{ fontSize: 12, textTransform: 'uppercase', letterSpacing: 1 }}>
            Ground truth (hidden from detector)
          </div>
          <div style={{ fontSize: 16, fontWeight: 600 }}>
            {gtSegment?.ground_truth ?? '—'}
            {time < data.calibration_s ? ' (calibration)' : ''}
          </div>
        </div>
        {decision && !calibrating && (
          <div style={{ fontSize: 13, fontFamily: 'var(--mono, monospace)' }}>
            anomaly {decision.anomaly_score.toFixed(2)}σ · shift{' '}
            {decision.mean_shift.toFixed(3)} · step{' '}
            {decision.features.step_change.toFixed(3)} · RSSI shift{' '}
            {decision.rssi_shift_db >= 0 ? '+' : ''}
            {decision.rssi_shift_db.toFixed(1)} dB
          </div>
        )}
      </div>

      <canvas ref={heatRef} width={960} height={220}
        style={{ width: '100%', height: 220, marginTop: 12, borderRadius: 4 }}
        aria-label="Recorded subcarrier amplitude heatmap, last 60 seconds" />
      <div style={{ fontSize: 12, color: 'var(--text-3, #7c8698)' }}>
        Recorded amplitudes, 64 subcarriers, last 60 s (colour = ratio to
        empty-room baseline)
      </div>

      <canvas ref={traceRef} width={960} height={150}
        style={{ width: '100%', height: 150, marginTop: 12 }}
        aria-label="Recorded anomaly score trace with ground truth and detection markers" />
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--text-2)' }}>
        {[0, 120, 240, 360, 480, 600].map((s) => <span key={s}>{mmss(s)}</span>)}
      </div>
      <div style={{ fontSize: 12, color: 'var(--text-3, #7c8698)' }}>
        Anomaly score over the full 10 min · red lines = ground-truth onsets ·
        coloured ticks = detector classification changes · blue = playhead
      </div>

      <div id="playback" style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 12, flexWrap: 'wrap' }}>
        <button style={btn} onClick={() => {
          if (time >= data.duration_s) setTime(0);
          setPlaying((p) => !p);
        }}>
          {playing ? 'Pause' : 'Play'}
        </button>
        <label style={{ fontSize: 13 }}>
          Speed{' '}
          <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
            {[1, 4, 10, 30, 60].map((s) => (
              <option key={s} value={s}>{s}×</option>
            ))}
          </select>
        </label>
        <span style={{ fontFamily: 'var(--mono, monospace)', fontSize: 13 }}>
          {mmss(time)} / {mmss(data.duration_s)}
        </span>
      </div>
      <input
        type="range" min={0} max={data.duration_s} step={0.5} value={time}
        onChange={(e) => { setPlaying(false); setTime(Number(e.target.value)); }}
        style={{ width: '100%', marginTop: 8 }}
        aria-label="Scrub replay timeline"
      />
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 4 }}>
        {data.ground_truth_events.map((ev) => (
          <button key={`${ev.t}-${ev.event}`} style={{ ...btn, fontSize: 12, padding: '3px 8px' }}
            onClick={() => { setPlaying(false); setTime(ev.t); }}>
            {mmss(ev.t)} {ev.event}
          </button>
        ))}
      </div>

      <div id="recorded-events" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 260px), 1fr))', gap: 16, marginTop: 16 }}>
        <div>
          <h3 style={{ margin: '0 0 6px', fontSize: 14 }}>Ground-truth events</h3>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
            {data.ground_truth_events.map((ev) => (
              <li key={`${ev.t}-${ev.event}`}
                style={{ fontWeight: time >= ev.t ? 600 : 400 }}>
                {mmss(ev.t)} — {ev.event}
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h3 style={{ margin: '0 0 6px', fontSize: 14 }}>Detector events (recorded)</h3>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
            {data.detection_events.map((ev) => (
              <li key={`${ev.t}-${ev.classification}`}
                style={{
                  fontWeight: time >= ev.t ? 600 : 400,
                  color: CLASS_COLORS[ev.classification],
                }}>
                {mmss(ev.t)} — {ev.classification} (anomaly{' '}
                {ev.anomaly_score.toFixed(1)})
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
