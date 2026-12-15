#!/usr/bin/env python3
"""End-to-end verification of the CSI pipeline on a simulated timeline.

Runs the REAL Python pipeline -- csi.simulator -> csi.processing ->
csi.detector -- through a scripted 10-minute timeline at 20 Hz
(12,000 frames, accelerated clock: frames are generated and classified
as fast as the CPU allows, but the frame sequence, timestamps, window
size and decision cadence are exactly what a live 20 Hz stream would
produce).  The detector only ever sees CSI frames; ground-truth labels
live in this script and are used afterwards to score it.

Timeline (ground truth):
    0:00-2:00  empty room   (0:00-0:30 = baseline calibration, as the
                              product would: calibrate, then monitor)
    2:00-2:10  person enters (walking in)
    2:10-4:00  person still
    4:00-5:30  walking
    5:30-5:40  person leaves (walking out)
    5:40-7:30  empty
    7:30-8:30  INTRUSION: sudden entry, then moving inside
    8:30-9:00  empty (intruder left)
    9:00-10:00 device anomaly (new strong reflector / AP change)

How segments are stitched: the simulator generates fixed scenarios, so
each segment is generated from the same simulator instance (same room
profile) with a different noise seed_offset and continuous timestamps.
The intrusion segment is sliced out of a longer intrusion generation so
its built-in 0.6 s smoothstep entry lands exactly at 7:30.  Other
boundaries are abrupt scenario switches (e.g. walking stops instantly
at 2:10); that is a simulator limitation, noted in the report.

Detector configuration (as a live deployment would run): calibrate on
the first 30 s, then classify a sliding 100-frame (5 s) window every
10 frames (0.5 s).  A decision is timestamped at its window end.

Outputs:
    verification-results.json   machine-readable metrics
    VERIFICATION.md             human report
    verification-trace.png      anomaly-score / classification trace
    dashboard/public/replay-run.json
                                recorded run for the dashboard REPLAY mode

HONESTY: this validates pipeline logic against the simulator's own
physics.  It is NOT evidence of real-world RF detection accuracy --
that needs ESP32 hardware in a real room.  Thresholds were tuned on
this simulator, so good numbers here are necessary, not sufficient.

Usage:
    python3 verify_simulation.py [--seed 42] [--no-sweep]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from csi import CSIDetector, CSISimulator, Scenario  # noqa: E402
from csi.detector import STEP_FRAMES, WINDOW_FRAMES, sliding_windows  # noqa: E402

SAMPLE_RATE_HZ = 20.0
DURATION_S = 600.0
CALIBRATION_S = 30.0
GRACE_S = 5.0                # accuracy grace after a ground-truth change
                             # (= window length: the window must flush
                             # the previous state before it can agree)

# (start_s, end_s, scenario, ground-truth label, acceptable classifications)
# "Acceptable" is what a correct detector may say: an authorised entry is
# indistinguishable from an intrusion to CSI alone, and an intrusion alert
# is transient by design (once the entry step leaves the window, the
# correct ongoing state is "movement").
SEGMENTS = [
    (0,   120, Scenario.EMPTY_ROOM,     "empty",            {"empty"}),
    (120, 130, Scenario.WALKING,        "person enters",    {"movement", "intrusion_alert"}),
    (130, 240, Scenario.PERSON_STILL,   "person still",     {"presence_still"}),
    (240, 330, Scenario.WALKING,        "walking",          {"movement"}),
    (330, 340, Scenario.WALKING,        "person leaves",    {"movement"}),
    (340, 450, Scenario.EMPTY_ROOM,     "empty",            {"empty"}),
    (450, 510, Scenario.INTRUSION,      "intrusion",        {"intrusion_alert", "movement"}),
    (510, 540, Scenario.EMPTY_ROOM,     "empty",            {"empty"}),
    (540, 600, Scenario.DEVICE_ANOMALY, "device anomaly",   {"device_anomaly"}),
]

# (onset_s, event name, target classifications, what counts as detected)
EVENTS = [
    (120, "person entry",        {"movement", "intrusion_alert"}, "first movement/alert"),
    (120, "person entry (alert)", {"intrusion_alert"},            "intrusion alert"),
    (130, "person settles still", {"presence_still"},            "presence_still"),
    (240, "walking starts",      {"movement"},                    "movement"),
    (340, "room empty again",    {"empty"},                       "empty"),
    (450, "INTRUSION entry",     {"intrusion_alert"},             "intrusion alert"),
    (510, "intruder left / empty", {"empty"},                     "empty"),
    (540, "device anomaly onset", {"device_anomaly"},             "device_anomaly"),
]


def build_timeline(seed: int):
    """Generate the 12,000-frame stitched timeline. Returns (frames, notes)."""
    sim = CSISimulator(seed=seed, sample_rate_hz=SAMPLE_RATE_HZ)
    frames = []
    for i, (start, end, scenario, _label, _ok) in enumerate(SEGMENTS):
        if scenario is Scenario.INTRUSION:
            # Simulator intrusion enters at 35% of its window with a 0.6 s
            # smoothstep.  Generate 120 s (entry at 42 s) and slice from
            # the entry instant so the sudden entry lands at `start`.
            raw = sim.generate(scenario, duration_s=120.0, seed_offset=100 + i)
            entry = 0.35 * 120.0
            frames.extend(
                dataclasses.replace(f, timestamp=start + (f.timestamp - entry))
                for f in raw if entry <= f.timestamp < entry + (end - start)
            )
        else:
            frames.extend(sim.generate(
                scenario, duration_s=end - start, start_time=float(start),
                seed_offset=100 + i))
    frames.sort(key=lambda f: f.timestamp)
    assert len(frames) == int(DURATION_S * SAMPLE_RATE_HZ), len(frames)
    assert all(b.timestamp > a.timestamp
               for a, b in zip(frames, frames[1:])), "timestamps not monotonic"
    return frames


def segment_at(t: float):
    for seg in SEGMENTS:
        if seg[0] <= t < seg[1] or (t == DURATION_S and seg[1] == DURATION_S):
            return seg
    return SEGMENTS[-1]


def run_pipeline(seed: int):
    """Calibrate + sliding-window classify. Detector sees frames only."""
    frames = build_timeline(seed)
    detector = CSIDetector()
    calib = [f for f in frames if f.timestamp < CALIBRATION_S]
    detector.calibrate(calib)

    decisions = []
    first = int(CALIBRATION_S * SAMPLE_RATE_HZ) - WINDOW_FRAMES + STEP_FRAMES
    for window in sliding_windows(frames[first:]):
        result = detector.classify_window(window)
        t = float(window[-1].timestamp)  # decision time = window end
        f = result.features
        decisions.append({
            "t": round(t, 2),
            "classification": result.classification.value,
            "anomaly_score": round(result.anomaly_score, 3),
            "mean_shift": round(result.mean_shift, 4),
            "start_shift": round(result.start_shift, 4),
            "end_shift": round(result.end_shift, 4),
            "rssi_shift_db": round(result.rssi_shift_db, 2),
            "confidence": result.confidence,
            "features": {
                "relative_variance": round(f.relative_variance, 6),
                "motion_energy": round(f.motion_energy, 6),
                "step_change": round(f.step_change, 4),
                "breathing_band_ratio": round(f.breathing_band_ratio, 3),
                "motion_band_ratio": round(f.motion_band_ratio, 3),
                "dominant_frequency_hz": round(f.dominant_frequency_hz, 2),
                "mean_rssi": round(f.mean_rssi, 1),
            },
            "ground_truth": segment_at(t)[3],
            # Heatmap frame aligned with the decision (amplitudes at t).
            "amplitudes": [round(float(x), 1) for x in window[-1].amplitudes],
        })
    return frames, detector, decisions


def score(decisions: list[dict]) -> dict:
    """All metrics. Ground truth is used here, never by the detector."""
    # --- per-segment accuracy (grace-excluded) + anomaly summary
    seg_rows = []
    total_ok = total_n = 0
    for start, end, _sc, label, ok in SEGMENTS:
        in_seg = [d for d in decisions if start <= d["t"] < end]
        scored = [d for d in in_seg if d["t"] >= start + GRACE_S]
        # Calibration period has no decisions; first segment scores from
        # the first decision (all-empty history, no grace needed).
        if start == 0:
            scored = in_seg
        n_ok = sum(d["classification"] in ok for d in scored)
        total_ok += n_ok
        total_n += len(scored)
        scores = [d["anomaly_score"] for d in in_seg]
        counts: dict[str, int] = {}
        for d in scored:
            counts[d["classification"]] = counts.get(d["classification"], 0) + 1
        seg_rows.append({
            "start_s": start, "end_s": end, "ground_truth": label,
            "acceptable": sorted(ok),
            "decisions": len(in_seg), "scored_decisions": len(scored),
            "correct": n_ok,
            "accuracy": round(n_ok / len(scored), 4) if scored else None,
            "classification_counts_scored": counts,
            "anomaly_mean": round(statistics.fmean(scores), 2) if scores else None,
            "anomaly_max": round(max(scores), 2) if scores else None,
        })

    # --- detection latencies
    latencies = []
    for onset, name, targets, what in EVENTS:
        end = segment_at(onset)[1]
        hit = next((d for d in decisions
                    if onset <= d["t"] < end
                    and d["classification"] in targets), None)
        latencies.append({
            "event": name, "onset_s": onset, "detected_as": what,
            "detected_at_s": hit["t"] if hit else None,
            "latency_s": round(hit["t"] - onset, 2) if hit else None,
        })

    # --- false positives during empty + still (post-grace)
    quiet = [d for d in decisions
             if (segment_at(d["t"])[3] in ("empty", "person still")
                 and d["t"] >= segment_at(d["t"])[0] + GRACE_S
                 and d["t"] >= CALIBRATION_S)]
    empty_q = [d for d in quiet if d["ground_truth"] == "empty"]
    still_q = [d for d in quiet if d["ground_truth"] == "person still"]
    fp_alerts = [d for d in quiet
                 if d["classification"] in ("intrusion_alert", "device_anomaly")]
    fp_empty = [d for d in empty_q if d["classification"] != "empty"]
    fp_still = [d for d in still_q if d["classification"] != "presence_still"]
    quiet_hours = len(quiet) * (STEP_FRAMES / SAMPLE_RATE_HZ) / 3600.0
    false_positives = {
        "quiet_decisions_scored": len(quiet),
        "empty_decisions_scored": len(empty_q),
        "still_decisions_scored": len(still_q),
        "false_alerts_intrusion_or_device": len(fp_alerts),
        "false_nonempty_during_empty": len(fp_empty),
        "false_nonstill_during_still": len(fp_still),
        "false_alert_rate_per_hour": (
            round(len(fp_alerts) / quiet_hours, 2) if quiet_hours else None),
        "examples": [{"t": d["t"], "ground_truth": d["ground_truth"],
                      "classification": d["classification"]}
                     for d in (fp_alerts + fp_empty + fp_still)[:10]],
    }

    # Intrusion alerts outside the two entry windows = false alerts anywhere.
    stray = [d for d in decisions
             if d["classification"] == "intrusion_alert"
             and not (120 <= d["t"] < 135 or 450 <= d["t"] < 465)]
    false_positives["stray_intrusion_alert_decisions_outside_entries"] = len(stray)

    # --- collapsed event log (classification transitions)
    event_log = []
    prev = None
    for d in decisions:
        if d["classification"] != prev:
            event_log.append({
                "t": d["t"], "classification": d["classification"],
                "anomaly_score": d["anomaly_score"],
                "ground_truth": d["ground_truth"],
            })
            prev = d["classification"]

    all_ok = sum(d["classification"] in segment_at(d["t"])[4] for d in decisions)
    return {
        "overall_accuracy_all": round(all_ok / len(decisions), 6),
        "correct_all": all_ok,
        "overall_accuracy_grace_excluded": round(total_ok / total_n, 4),
        "scored_decisions": total_n, "correct_decisions": total_ok,
        "segments": seg_rows, "latencies": latencies,
        "false_positives": false_positives, "event_log": event_log,
    }


def mmss(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def write_chart(decisions, path: Path, seed: int) -> str:
    """Anomaly trace + classification bands. Matplotlib, else PIL fallback."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return _chart_pil(decisions, path, seed)

    classes = ["empty", "presence_still", "movement",
               "intrusion_alert", "device_anomaly"]
    colors = {"empty": "#64748b", "presence_still": "#38bdf8",
              "movement": "#facc15", "intrusion_alert": "#ef4444",
              "device_anomaly": "#c084fc"}
    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(14, 7), sharex=True,
        gridspec_kw={"height_ratios": [3, 1.4], "hspace": 0.08})
    fig.suptitle("CSI pipeline verification — recorded Python run on "
                 f"SIMULATED CSI (10 min, 20 Hz, seed {seed})\n"
                 "Simulation validates pipeline logic, not real-world RF accuracy",
                 fontsize=11)
    ax1.set_ylim(-0.7, 17.5)
    ax1.set_xlim(0, DURATION_S)
    for start, end, _sc, label, _ok in SEGMENTS:
        for ax in (ax1, ax2):
            ax.axvspan(start, end, color="#e2e8f0", alpha=0.35, lw=0)
            ax.axvline(start, color="#94a3b8", lw=0.7, ls="--")
        ax1.text((start + end) / 2, 17.1, label,
                 ha="center", va="top", fontsize=7.5, rotation=0)
    t = [d["t"] for d in decisions]
    ax1.plot(t, [d["anomaly_score"] for d in decisions],
             color="#0f172a", lw=1.1)
    ax1.set_ylabel("anomaly score\n(Mahalanobis σ)")
    ax1.grid(alpha=0.25)
    for onset, name, _tg, _w in EVENTS:
        if "alert" in name or "INTRUSION" in name or "device" in name:
            ax1.axvline(onset, color="#ef4444", lw=1.0, alpha=0.6)
    y = [classes.index(d["classification"]) for d in decisions]
    ax2.step(t, y, where="post", color="#0f172a", lw=1.2)
    for i, c in enumerate(classes):
        pts = [d["t"] for d in decisions if d["classification"] == c]
        ax2.scatter(pts, [i] * len(pts), s=4, color=colors[c], zorder=3)
    ax2.set_yticks(range(len(classes)), classes, fontsize=8)
    ax2.set_ylim(-0.6, len(classes) - 0.4)
    ax2.grid(alpha=0.25)
    ax2.set_xlabel("time (s) — shaded bands = ground truth, "
                   "dashed = ground-truth change, red = alert-worthy onset")
    ax2.set_xticks(range(0, 601, 60), [mmss(s) for s in range(0, 601, 60)])
    fig.subplots_adjust(top=0.87, left=0.12, right=0.97, bottom=0.11)
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return "matplotlib"


def _chart_pil(decisions, path: Path, seed: int) -> str:
    from PIL import Image, ImageDraw
    W, H = 1600, 700
    img = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(img)
    dr.text((20, 10), f"CSI verification anomaly trace (SIMULATED CSI, seed {seed})", fill="black")
    peak = max(d["anomaly_score"] for d in decisions) or 1.0
    pts = [(40 + d["t"] / DURATION_S * (W - 60),
            H - 60 - d["anomaly_score"] / peak * (H - 140)) for d in decisions]
    dr.line(pts, fill="black", width=2)
    for start, _e, _sc, label, _ok in SEGMENTS:
        x = 40 + start / DURATION_S * (W - 60)
        dr.line([(x, 50), (x, H - 50)], fill="#94a3b8")
        dr.text((x + 3, 55), label, fill="black")
    img.save(path)
    return "PIL fallback"


def write_report(results: dict, sweep: list[dict], path: Path) -> None:
    m = results["metrics"]
    fp = m["false_positives"]
    lines = [
        "# CSI WiFi — end-to-end simulation verification",
        "",
        "> **What this proves:** the real Python pipeline "
        "(`csi/simulator.py` → `csi/processing.py` → `csi/detector.py`) "
        "runs end to end on a continuous 10-minute, 20 Hz stream "
        "(12,000 frames), calibrates on an empty room, and scores "
        "scripted events with measured latencies and "
        "false-positive counts. The detector never sees ground truth.",
        ">",
        "> **What this does NOT prove:** real-world RF detection accuracy. "
        "The CSI is simulated, the simulator's physics are a sketch "
        "(multipath fading + breathing/walking modulation), and detector "
        "thresholds were tuned on this simulator. Real accuracy needs an "
        "ESP32 in a real room and re-tuning. Treat every number below as "
        "\"pipeline logic works on simulated data\", nothing more.",
        "",
        f"Reproduce with `python3 verify_simulation.py --seed {results['config']['seed']}` "
        f"(seed {results['config']['seed']}, deterministic). "
        "Machine-readable results: `verification-results.json`. "
        "Trace chart: `verification-trace.png`. Dashboard REPLAY mode "
        "plays back this exact recorded run "
        "(`dashboard/public/replay-run.json`).",
        "",
        "## Setup",
        "",
        f"- Timeline: 0:00–2:00 empty (0:00–0:30 baseline calibration), "
        "2:00 person enters, 2:10–4:00 still, 4:00–5:30 walking, "
        "5:30 leaves (empty from 5:40), 5:40–7:30 empty, "
        "7:30 sudden intrusion entry, 8:30 empty, 9:00–10:00 device anomaly.",
        f"- Frames: {results['config']['frames']} at "
        f"{results['config']['sample_rate_hz']:.0f} Hz, 64 subcarriers, "
        "accelerated clock (identical frame sequence/timestamps to a live "
        "stream; classified as fast as the CPU allows).",
        f"- Detector: calibrate on first {CALIBRATION_S:.0f} s, then sliding "
        f"{WINDOW_FRAMES}-frame (5 s) window, decision every "
        f"{STEP_FRAMES / SAMPLE_RATE_HZ:.1f} s, timestamped at window end. "
        f"{results['config']['decisions']} decisions.",
        f"- Accuracy grace: decisions within {GRACE_S:.0f} s after a "
        "ground-truth change are excluded from accuracy (the 5 s window "
        "must flush the previous state); latencies are measured separately "
        "with no grace.",
        "- Segment stitching: fixed simulator scenarios from one room "
        "profile, continuous timestamps, per-segment noise. The intrusion "
        "entry uses the simulator's built-in 0.6 s smoothstep; other "
        "boundaries switch abruptly (e.g. walking stops instantly) — a "
        "simulator limitation that makes transitions cleaner than reality.",
        "",
        "## Headline results (seed "
        f"{results['config']['seed']})",
        "",
        f"- **Classification accuracy including transitions "
        f"{m['overall_accuracy_all']:.2%}** "
        f"({m['correct_all']}/{results['config']['decisions']} decisions).",
        f"- **Overall classification accuracy (grace-excluded): "
        f"{m['overall_accuracy_grace_excluded'] * 100:.1f}%** "
        f"({m['correct_decisions']}/{m['scored_decisions']} decisions).",
        f"- **False alerts during empty+still: "
        f"{fp['false_alerts_intrusion_or_device']}** in "
        f"{fp['quiet_decisions_scored']} scored quiet decisions "
        f"({fp['false_alert_rate_per_hour']}/hour at this cadence). "
        f"False non-empty during empty: {fp['false_nonempty_during_empty']}; "
        f"false non-still during still: {fp['false_nonstill_during_still']}; "
        "stray intrusion alerts outside the two entries: "
        f"{fp['stray_intrusion_alert_decisions_outside_entries']}.",
        "",
        "### Detection latencies (ground-truth onset → first correct decision)",
        "",
        "| Event | Onset | Detected as | Latency |",
        "|---|---|---|---|",
    ]
    for lat in m["latencies"]:
        lines.append(
            f"| {lat['event']} | {mmss(lat['onset_s'])} | "
            f"{lat['detected_as']} | "
            f"{lat['latency_s']:.2f} s |" if lat["latency_s"] is not None
            else f"| {lat['event']} | {mmss(lat['onset_s'])} | "
                 f"{lat['detected_as']} | NOT DETECTED |")
    lines += [
        "",
        "Latency floor is structural: a 5 s sliding window stepped every "
        "0.5 s needs ~1–4 s of new-state frames before features cross "
        "thresholds. \"Settles still\" and \"room empty\" are slowest "
        "because the window must flush walking frames before variance "
        "drops. An authorised entry alerts as `intrusion_alert` — CSI "
        "alone cannot tell authorised from unauthorised; that is by design.",
        "",
        "### Per-segment accuracy and anomaly score",
        "",
        "| Ground truth | Window | Accuracy (grace-excl.) | "
        "Anomaly mean | Anomaly max | Classifications seen (scored) |",
        "|---|---|---|---|---|---|",
    ]
    for s in m["segments"]:
        counts = ", ".join(f"{k}×{v}" for k, v in
                           sorted(s["classification_counts_scored"].items()))
        lines.append(
            f"| {s['ground_truth']} | {mmss(s['start_s'])}–{mmss(s['end_s'])} "
            f"| {s['accuracy'] * 100:.1f}% ({s['correct']}/{s['scored_decisions']}) "
            f"| {s['anomaly_mean']} | {s['anomaly_max']} | {counts} |")
    lines += [
        "",
        "Acceptable classifications: entry = movement or intrusion_alert; "
        "intrusion segment = intrusion_alert (transient, while the entry "
        "step is inside the window) then movement (correct ongoing state). "
        "The intrusion alert itself falls inside the 5 s grace window, so "
        "scored intrusion decisions are all movement; the alert is in the "
        "event log below and its latency is measured above. Anomaly "
        "mean/max cover all decisions in the segment including the "
        "transition, which is why e.g. the 5:40 empty segment's max is "
        "high (window still flushing the departed person).",
        "",
        "### Event log (classification transitions emitted by the pipeline)",
        "",
        "| Time | Classification | Anomaly | Ground truth then |",
        "|---|---|---|---|",
    ]
    for e in m["event_log"]:
        lines.append(f"| {mmss(e['t'])} ({e['t']:.1f}s) | "
                     f"{e['classification']} | {e['anomaly_score']} | "
                     f"{e['ground_truth']} |")
    if sweep:
        lines += [
            "",
            "## Robustness sweep (same timeline, other room seeds)",
            "",
            "Guards against a cherry-picked seed. Each row is the full "
            "12,000-frame run with a different simulated room profile.",
            "",
            "| Seed | Accuracy | Intrusion alert latency | Device latency | "
            "False alerts (quiet) | Stray intrusion alerts |",
            "|---|---|---|---|---|---|",
        ]
        for row in sweep:
            lines.append(
                f"| {row['seed']} | {row['accuracy'] * 100:.1f}% | "
                f"{row['intrusion_latency_s']} s | {row['device_latency_s']} s | "
                f"{row['false_alerts']} | {row['stray_intrusion_alerts']} |")
    lines += [
        "",
        "## Bug found and fixed by this verification",
        "",
        "The first run exposed a real detector bug: `step_change` is "
        "unsigned, so a person *leaving* (walking → empty) and a device "
        "switching on both fired `intrusion_alert`, exactly like an entry. "
        "Fix in `csi/detector.py`: an intrusion step must start near the "
        "empty baseline and end away from it (`start_shift`/`end_shift`, "
        "from new first/last-quarter features in `csi/processing.py`), "
        "and must not coincide with a device-like RSSI rise. Regression "
        "tests: `test_exit_transition_is_not_intrusion`, "
        "`test_device_onset_is_not_intrusion`, "
        "`test_entry_transition_is_intrusion` in `tests/test_detector.py`. "
        "All numbers above are post-fix.",
        "",
        "## Honest limits",
        "",
        "- Simulated CSI only; no ESP32, no real room, no real RF. "
        "Multipath, furniture, other networks, body types, and through-wall "
        "effects are not modelled.",
        "- Thresholds were tuned on this simulator, so passing here is "
        "necessary, not sufficient. Expect re-tuning on hardware captures.",
        "- Segment boundaries (except intrusion entry) are abrupt scenario "
        "switches; real entries/exits have door, approach and settling "
        "dynamics the simulator lacks.",
        "- One room profile per seed, one person, no pets/fans/curtains, "
        "no second person, no adversarial behaviour.",
        "- Latencies are bounded below by the 5 s window; a shorter window "
        "would react faster and false-alarm more. That trade-off is "
        "untested on real data.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-sweep", action="store_true",
                        help="skip the multi-seed robustness sweep")
    args = parser.parse_args(argv)

    frames, detector, decisions = run_pipeline(args.seed)
    metrics = score(decisions)

    sweep = []
    if not args.no_sweep:
        for seed in (1, 7, 123, 2026):
            _f, _d, dec = run_pipeline(seed)
            m = score(dec)
            lat = {row["event"]: row["latency_s"] for row in m["latencies"]}
            sweep.append({
                "seed": seed,
                "accuracy": m["overall_accuracy_grace_excluded"],
                "intrusion_latency_s": lat.get("INTRUSION entry"),
                "device_latency_s": lat.get("device anomaly onset"),
                "false_alerts": m["false_positives"]["false_alerts_intrusion_or_device"],
                "stray_intrusion_alerts": m["false_positives"]["stray_intrusion_alert_decisions_outside_entries"],
            })

    results = {
        "label": "SIMULATED CSI — pipeline-logic verification, not "
                 "real-world RF accuracy",
        "config": {
            "seed": args.seed, "frames": len(frames),
            "sample_rate_hz": SAMPLE_RATE_HZ, "duration_s": DURATION_S,
            "calibration_s": CALIBRATION_S, "window_frames": WINDOW_FRAMES,
            "step_frames": STEP_FRAMES, "grace_s": GRACE_S,
            "decisions": len(decisions),
            "raw_detector_events": len(detector.events),
        },
        "timeline": [
            {"start_s": s, "end_s": e, "scenario": sc.value,
             "ground_truth": label, "acceptable": sorted(ok)}
            for s, e, sc, label, ok in SEGMENTS
        ],
        "metrics": metrics,
        "sweep": sweep,
    }
    (ROOT / "verification-results.json").write_text(
        json.dumps(results, indent=2), encoding="utf-8")
    chart_kind = write_chart(decisions, ROOT / "verification-trace.png", args.seed)
    write_report(results, sweep, ROOT / "VERIFICATION.md")

    # Dashboard replay asset: the actual recorded Python pipeline output.
    replay = {
        "label": "Replay of recorded Python pipeline run (simulated CSI)",
        "honesty": "Recorded output of csi/simulator.py -> csi/processing.py "
                   "-> csi/detector.py on simulated CSI. Validates pipeline "
                   "logic, not real-world RF accuracy.",
        "seed": args.seed, "duration_s": DURATION_S,
        "sample_rate_hz": SAMPLE_RATE_HZ,
        "calibration_s": CALIBRATION_S, "window_frames": WINDOW_FRAMES,
        "decision_step_s": STEP_FRAMES / SAMPLE_RATE_HZ,
        "baseline_mean_amplitude": [
            round(float(x), 2) for x in detector.baseline.mean_amplitude],
        "ground_truth_segments": results["timeline"],
        "ground_truth_events": [
            {"t": onset, "event": name} for onset, name, _t, _w in EVENTS],
        "detection_events": metrics["event_log"],
        "metrics_summary": {
            "overall_accuracy_all": metrics["overall_accuracy_all"],
            "quiet_decisions_scored": metrics["false_positives"]["quiet_decisions_scored"],
            "overall_accuracy_grace_excluded":
                metrics["overall_accuracy_grace_excluded"],
            "false_alerts_quiet":
                metrics["false_positives"]["false_alerts_intrusion_or_device"],
            "latencies": metrics["latencies"],
        },
        "decisions": decisions,
    }
    replay_path = ROOT / "dashboard" / "public" / "replay-run.json"
    replay_path.parent.mkdir(parents=True, exist_ok=True)
    replay_path.write_text(json.dumps(replay, separators=(",", ":")),
                           encoding="utf-8")

    fp = metrics["false_positives"]
    print(f"[SIMULATED] {len(frames)} frames, {len(decisions)} decisions, "
          f"seed {args.seed}")
    print(f"[SIMULATED] accuracy including transitions "
          f"{metrics['overall_accuracy_all']:.2%} ({metrics['correct_all']}/{len(decisions)})")
    print(f"[SIMULATED] accuracy (grace-excl.) "
          f"{metrics['overall_accuracy_grace_excluded'] * 100:.1f}%  "
          f"false alerts (quiet) {fp['false_alerts_intrusion_or_device']}  "
          f"stray intrusion {fp['stray_intrusion_alert_decisions_outside_entries']}")
    for lat in metrics["latencies"]:
        print(f"  {mmss(lat['onset_s'])} {lat['event']:<26s} "
              f"-> {lat['detected_as']:<18s} latency {lat['latency_s']} s")
    for row in sweep:
        print(f"  sweep seed {row['seed']}: accuracy "
              f"{row['accuracy'] * 100:.1f}% intrusion {row['intrusion_latency_s']}s "
              f"device {row['device_latency_s']}s false alerts {row['false_alerts']}")
    print(f"Wrote VERIFICATION.md, verification-results.json, "
          f"verification-trace.png ({chart_kind}), "
          f"dashboard/public/replay-run.json "
          f"({replay_path.stat().st_size // 1024} KiB)")
    if (any(row["latency_s"] is None for row in metrics["latencies"])
            or any(row["intrusion_latency_s"] is None or row["device_latency_s"] is None
                   for row in sweep)):
        print("Missing expected simulated event. Check the verification report.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
