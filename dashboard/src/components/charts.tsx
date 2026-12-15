import { useEffect, useRef, type RefObject } from 'react';
import { SUBCARRIERS } from '../sim/types';
import { THRESHOLDS } from '../sim/detector';

/** History buffers owned by App, appended to on every simulated frame. */
export interface StreamHistory {
  /** Recent frames' amplitudes, oldest first. */
  frames: Float32Array[];
  /** Mean amplitude per frame, aligned with `frames`. */
  meanAmp: number[];
  /** Anomaly score per frame, aligned with `frames`. */
  scores: number[];
}

export const HISTORY_FRAMES = 240; // 16 s at 15 fps

/** Size a canvas to its CSS box (× devicePixelRatio) and return its ctx. */
function fitCanvas(canvas: HTMLCanvasElement, cssHeight: number) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvas.clientWidth;
  const h = cssHeight;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.height = `${h}px`;
  }
  const ctx = canvas.getContext('2d')!;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}

/* ------------------------------------------------------------------ */
/* Heatmap: subcarriers (y) × time (x), amplitude → sequential blue ramp */
/* ------------------------------------------------------------------ */

const RAMP: Array<[number, number, number]> = [
  [238, 242, 248],
  [201, 220, 242],
  [147, 184, 228],
  [91, 143, 212],
  [47, 102, 184],
  [23, 69, 127],
  [10, 44, 86],
];
const LUT = new Uint8ClampedArray(256 * 3);
for (let v = 0; v < 256; v++) {
  const pos = (v / 255) * (RAMP.length - 1);
  const lo = Math.floor(pos);
  const hi = Math.min(RAMP.length - 1, lo + 1);
  const f = pos - lo;
  for (let c = 0; c < 3; c++) {
    LUT[v * 3 + c] = RAMP[lo][c] + (RAMP[hi][c] - RAMP[lo][c]) * f;
  }
}

export function Heatmap({
  history,
  tick,
  selected,
  onSelect,
}: {
  history: RefObject<StreamHistory>;
  tick: number;
  selected: number;
  onSelect: (subcarrier: number) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const offRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const { ctx, w, h } = fitCanvas(canvas, 248);

    if (!offRef.current) {
      offRef.current = document.createElement('canvas');
      offRef.current.width = HISTORY_FRAMES;
      offRef.current.height = SUBCARRIERS;
    }
    const off = offRef.current;
    const octx = off.getContext('2d')!;
    const img = octx.createImageData(HISTORY_FRAMES, SUBCARRIERS);
    const frames = history.current.frames;
    const x0 = HISTORY_FRAMES - frames.length;

    for (let x = 0; x < HISTORY_FRAMES; x++) {
      const frame = x >= x0 ? frames[x - x0] : null;
      for (let i = 0; i < SUBCARRIERS; i++) {
        // Subcarrier 0 at the bottom, 63 at the top.
        const y = SUBCARRIERS - 1 - i;
        const p = (y * HISTORY_FRAMES + x) * 4;
        if (!frame) {
          img.data[p] = 238; img.data[p + 1] = 241; img.data[p + 2] = 246; img.data[p + 3] = 255;
          continue;
        }
        // Amplitude ~0..1.9 → ramp. Clamp so intrusion peaks saturate hot.
        const v = Math.max(0, Math.min(255, Math.round((frame[i] / 1.9) * 255)));
        img.data[p] = LUT[v * 3];
        img.data[p + 1] = LUT[v * 3 + 1];
        img.data[p + 2] = LUT[v * 3 + 2];
        img.data[p + 3] = 255;
      }
    }
    octx.putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(off, 0, 0, w, h);

    // Selected subcarrier marker line.
    const ySel = ((SUBCARRIERS - 1 - selected + 0.5) / SUBCARRIERS) * h;
    ctx.strokeStyle = 'rgba(201, 138, 18, 0.95)';
    ctx.lineWidth = 1.5;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(0, ySel);
    ctx.lineTo(w, ySel);
    ctx.stroke();
    ctx.setLineDash([]);
  }, [history, tick, selected]);

  return (
    <canvas
      ref={canvasRef}
      className="chart heatmap-canvas"
      title="Click a row to select that subcarrier"
      onClick={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        const frac = (e.clientY - rect.top) / rect.height;
        const i = Math.round((1 - frac) * SUBCARRIERS - 0.5);
        onSelect(Math.max(0, Math.min(SUBCARRIERS - 1, i)));
      }}
    />
  );
}

/* ------------------------------------------------------------------ */
/* Waveform: mean amplitude + selected subcarrier over time           */
/* ------------------------------------------------------------------ */

export function Waveform({
  history,
  tick,
  selected,
}: {
  history: RefObject<StreamHistory>;
  tick: number;
  selected: number;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const { ctx, w, h } = fitCanvas(canvas, 150);
    ctx.clearRect(0, 0, w, h);

    const { frames, meanAmp } = history.current;
    const yMax = 2.0;
    const xFor = (idx: number) =>
      ((HISTORY_FRAMES - frames.length + idx) / (HISTORY_FRAMES - 1)) * w;
    const yFor = (v: number) => h - (Math.min(v, yMax) / yMax) * (h - 8) - 4;

    // Gridlines at 0.5 / 1.0 / 1.5
    ctx.strokeStyle = 'rgba(23,32,46,0.08)';
    ctx.lineWidth = 1;
    ctx.fillStyle = 'rgba(124,134,152,0.95)';
    ctx.font = '10.5px Inter, sans-serif';
    for (const g of [0.5, 1.0, 1.5]) {
      ctx.beginPath(); ctx.moveTo(0, yFor(g)); ctx.lineTo(w, yFor(g)); ctx.stroke();
      ctx.fillText(g.toFixed(1), 6, yFor(g) - 4);
    }

    const line = (values: number[], color: string, width: number) => {
      if (values.length < 2) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.lineJoin = 'round';
      ctx.beginPath();
      values.forEach((v, idx) => {
        const x = xFor(idx);
        const y = yFor(v);
        if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.stroke();
    };

    line(frames.map((f) => f[selected]), 'rgba(28, 100, 216, 0.95)', 1.5);
    line(meanAmp, 'rgba(75, 85, 104, 0.9)', 1.5);
  }, [history, tick, selected]);

  return <canvas ref={canvasRef} className="chart" />;
}

/* ------------------------------------------------------------------ */
/* Anomaly score timeline with intrusion threshold                    */
/* ------------------------------------------------------------------ */

export function AnomalyChart({
  history,
  tick,
}: {
  history: RefObject<StreamHistory>;
  tick: number;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const { ctx, w, h } = fitCanvas(canvas, 150);
    ctx.clearRect(0, 0, w, h);

    const { scores } = history.current;
    const xFor = (idx: number) =>
      ((HISTORY_FRAMES - scores.length + idx) / (HISTORY_FRAMES - 1)) * w;
    const yFor = (v: number) => h - (v / 100) * (h - 10) - 5;

    // Danger zone above threshold.
    ctx.fillStyle = 'rgba(180, 35, 24, 0.06)';
    ctx.fillRect(0, 0, w, yFor(THRESHOLDS.intrusionScore));

    ctx.strokeStyle = 'rgba(180, 35, 24, 0.7)';
    ctx.lineWidth = 1.2;
    ctx.setLineDash([6, 5]);
    ctx.beginPath();
    ctx.moveTo(0, yFor(THRESHOLDS.intrusionScore));
    ctx.lineTo(w, yFor(THRESHOLDS.intrusionScore));
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = 'rgba(180, 35, 24, 0.9)';
    ctx.font = '11px JetBrains Mono, monospace';
    ctx.fillText(`intrusion ≥ ${THRESHOLDS.intrusionScore}`, 8, yFor(THRESHOLDS.intrusionScore) - 6);

    if (scores.length >= 2) {
      // Fill under curve.
      ctx.beginPath();
      scores.forEach((v, idx) => {
        const x = xFor(idx);
        const y = yFor(v);
        if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      const lastX = xFor(scores.length - 1);
      ctx.lineTo(lastX, h);
      ctx.lineTo(xFor(0), h);
      ctx.closePath();
      ctx.fillStyle = 'rgba(28, 100, 216, 0.10)';
      ctx.fill();

      ctx.beginPath();
      scores.forEach((v, idx) => {
        const x = xFor(idx);
        const y = yFor(v);
        if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = '#1c64d8';
      ctx.lineWidth = 1.6;
      ctx.lineJoin = 'round';
      ctx.stroke();
    }
  }, [history, tick]);

  return <canvas ref={canvasRef} className="chart" />;
}

/* ------------------------------------------------------------------ */
/* Anomaly gauge (SVG arc)                                            */
/* ------------------------------------------------------------------ */

export function Gauge({ score }: { score: number }) {
  const R = 62;
  const C = 2 * Math.PI * R;
  const arc = 0.75; // 270° sweep
  const frac = Math.max(0, Math.min(1, score / 100));
  const color =
    score >= THRESHOLDS.intrusionScore ? '#b42318' : score >= 40 ? '#c98a12' : '#177245';

  return (
    <div className="gauge-wrap" aria-label={`Anomaly score ${Math.round(score)} of 100`}>
      <svg width="168" height="150" viewBox="0 0 168 150">
        <circle
          cx="84" cy="80" r={R} fill="none"
          stroke="#e4e8ef" strokeWidth="9" strokeLinecap="round"
          strokeDasharray={`${arc * C} ${C}`}
          transform="rotate(135 84 80)"
        />
        <circle
          cx="84" cy="80" r={R} fill="none"
          stroke={color} strokeWidth="9" strokeLinecap="round"
          strokeDasharray={`${arc * frac * C} ${C}`}
          transform="rotate(135 84 80)"
          style={{ transition: 'stroke-dasharray 0.15s linear, stroke 0.3s' }}
        />
        {/* Threshold tick at 70 */}
        {(() => {
          const ang = ((135 + arc * 360 * (THRESHOLDS.intrusionScore / 100)) * Math.PI) / 180;
          const x1 = 84 + (R - 10) * Math.cos(ang);
          const y1 = 80 + (R - 10) * Math.sin(ang);
          const x2 = 84 + (R + 10) * Math.cos(ang);
          const y2 = 80 + (R + 10) * Math.sin(ang);
          return <line x1={x1} y1={y1} x2={x2} y2={y2} stroke="#b42318" strokeWidth="2" />;
        })()}
      </svg>
      <div className="gauge-value">{Math.round(score)}</div>
      <div className="gauge-label">Anomaly score</div>
    </div>
  );
}
