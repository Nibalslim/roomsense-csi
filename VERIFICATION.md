# CSI WiFi — end-to-end simulation verification

> **What this proves:** the real Python pipeline (`csi/simulator.py` → `csi/processing.py` → `csi/detector.py`) runs end to end on a continuous 10-minute, 20 Hz stream (12,000 frames), calibrates on an empty room, and scores scripted events with measured latencies and false-positive counts. The detector never sees ground truth.
>
> **What this does NOT prove:** real-world RF detection accuracy. The CSI is simulated, the simulator's physics are a sketch (multipath fading + breathing/walking modulation), and detector thresholds were tuned on this simulator. Real accuracy needs an ESP32 in a real room and re-tuning. Treat every number below as "pipeline logic works on simulated data", nothing more.

Reproduce with `python3 verify_simulation.py --seed 42` (seed 42, deterministic). Machine-readable results: `verification-results.json`. Trace chart: `verification-trace.png`. Dashboard REPLAY mode plays back this exact recorded run (`dashboard/public/replay-run.json`).

## Setup

- Timeline: 0:00–2:00 empty (0:00–0:30 baseline calibration), 2:00 person enters, 2:10–4:00 still, 4:00–5:30 walking, 5:30 leaves (empty from 5:40), 5:40–7:30 empty, 7:30 sudden intrusion entry, 8:30 empty, 9:00–10:00 device anomaly.
- Frames: 12000 at 20 Hz, 64 subcarriers, accelerated clock (identical frame sequence/timestamps to a live stream; classified as fast as the CPU allows).
- Detector: calibrate on first 30 s, then sliding 100-frame (5 s) window, decision every 0.5 s, timestamped at window end. 1140 decisions.
- Accuracy grace: decisions within 5 s after a ground-truth change are excluded from accuracy (the 5 s window must flush the previous state); latencies are measured separately with no grace.
- Segment stitching: fixed simulator scenarios from one room profile, continuous timestamps, per-segment noise. The intrusion entry uses the simulator's built-in 0.6 s smoothstep; other boundaries switch abruptly (e.g. walking stops instantly) — a simulator limitation that makes transitions cleaner than reality.

## Headline results (seed 42)

- **Classification accuracy including transitions 97.02%** (1106/1140 decisions).
- **Overall classification accuracy (grace-excluded): 100.0%** (1060/1060 decisions).
- **False alerts during empty+still: 0** in 650 scored quiet decisions (0.0/hour at this cadence). False non-empty during empty: 0; false non-still during still: 0; stray intrusion alerts outside the two entries: 0.

### Detection latencies (ground-truth onset → first correct decision)

| Event | Onset | Detected as | Latency |
|---|---|---|---|
| person entry | 2:00 | first movement/alert | 1.45 s |
| person entry (alert) | 2:00 | intrusion alert | 1.95 s |
| person settles still | 2:10 | presence_still | 3.95 s |
| walking starts | 4:00 | movement | 1.45 s |
| room empty again | 5:40 | empty | 3.95 s |
| INTRUSION entry | 7:30 | intrusion alert | 2.45 s |
| intruder left / empty | 8:30 | empty | 3.95 s |
| device anomaly onset | 9:00 | device_anomaly | 3.45 s |

Latency floor is structural: a 5 s sliding window stepped every 0.5 s needs ~1–4 s of new-state frames before features cross thresholds. "Settles still" and "room empty" are slowest because the window must flush walking frames before variance drops. An authorised entry alerts as `intrusion_alert` — CSI alone cannot tell authorised from unauthorised; that is by design.

### Per-segment accuracy and anomaly score

| Ground truth | Window | Accuracy (grace-excl.) | Anomaly mean | Anomaly max | Classifications seen (scored) |
|---|---|---|---|---|---|
| empty | 0:00–2:00 | 100.0% (180/180) | 0.08 | 0.1 | empty×180 |
| person enters | 2:00–2:10 | 100.0% (10/10) | 5.8 | 7.86 | movement×10 |
| person still | 2:10–4:00 | 100.0% (210/210) | 7.79 | 7.84 | presence_still×210 |
| walking | 4:00–5:30 | 100.0% (170/170) | 7.81 | 7.9 | movement×170 |
| person leaves | 5:30–5:40 | 100.0% (10/10) | 7.8 | 7.87 | movement×10 |
| empty | 5:40–7:30 | 100.0% (210/210) | 0.22 | 7.04 | empty×210 |
| intrusion | 7:30–8:30 | 100.0% (110/110) | 7.44 | 7.93 | movement×110 |
| empty | 8:30–9:00 | 100.0% (50/50) | 0.56 | 7.0 | empty×50 |
| device anomaly | 9:00–10:00 | 100.0% (110/110) | 15.02 | 15.62 | device_anomaly×110 |

Acceptable classifications: entry = movement or intrusion_alert; intrusion segment = intrusion_alert (transient, while the entry step is inside the window) then movement (correct ongoing state). The intrusion alert itself falls inside the 5 s grace window, so scored intrusion decisions are all movement; the alert is in the event log below and its latency is measured above. Anomaly mean/max cover all decisions in the segment including the transition, which is why e.g. the 5:40 empty segment's max is high (window still flushing the departed person).

### Event log (classification transitions emitted by the pipeline)

| Time | Classification | Anomaly | Ground truth then |
|---|---|---|---|
| 0:30 (30.4s) | empty | 0.073 | empty |
| 2:01 (121.5s) | movement | 1.146 | person enters |
| 2:01 (122.0s) | intrusion_alert | 1.969 | person enters |
| 2:04 (124.5s) | movement | 7.019 | person enters |
| 2:13 (133.9s) | presence_still | 7.774 | person still |
| 4:01 (241.4s) | movement | 7.792 | walking |
| 5:43 (343.9s) | empty | 0.67 | empty |
| 7:31 (451.9s) | movement | 1.381 | intrusion |
| 7:32 (452.4s) | intrusion_alert | 2.358 | intrusion |
| 7:34 (454.4s) | movement | 6.535 | intrusion |
| 8:33 (514.0s) | empty | 0.54 | empty |
| 9:01 (542.0s) | presence_still | 2.445 | device anomaly |
| 9:02 (542.5s) | movement | 7.812 | device anomaly |
| 9:02 (543.0s) | presence_still | 13.672 | device anomaly |
| 9:03 (543.5s) | device_anomaly | 14.299 | device anomaly |

## Robustness sweep (same timeline, other room seeds)

Guards against a cherry-picked seed. Each row is the full 12,000-frame run with a different simulated room profile.

| Seed | Accuracy | Intrusion alert latency | Device latency | False alerts (quiet) | Stray intrusion alerts |
|---|---|---|---|---|---|
| 1 | 100.0% | 1.95 s | 3.45 s | 0 | 0 |
| 7 | 100.0% | 1.95 s | 3.95 s | 0 | 0 |
| 123 | 100.0% | 2.45 s | 3.45 s | 0 | 0 |
| 2026 | 100.0% | 2.95 s | 2.95 s | 0 | 0 |

## Bug found and fixed by this verification

The first run exposed a real detector bug: `step_change` is unsigned, so a person *leaving* (walking → empty) and a device switching on both fired `intrusion_alert`, exactly like an entry. Fix in `csi/detector.py`: an intrusion step must start near the empty baseline and end away from it (`start_shift`/`end_shift`, from new first/last-quarter features in `csi/processing.py`), and must not coincide with a device-like RSSI rise. Regression tests: `test_exit_transition_is_not_intrusion`, `test_device_onset_is_not_intrusion`, `test_entry_transition_is_intrusion` in `tests/test_detector.py`. All numbers above are post-fix.

## Honest limits

- Simulated CSI only; no ESP32, no real room, no real RF. Multipath, furniture, other networks, body types, and through-wall effects are not modelled.
- Thresholds were tuned on this simulator, so passing here is necessary, not sufficient. Expect re-tuning on hardware captures.
- Segment boundaries (except intrusion entry) are abrupt scenario switches; real entries/exits have door, approach and settling dynamics the simulator lacks.
- One room profile per seed, one person, no pets/fans/curtains, no second person, no adversarial behaviour.
- Latencies are bounded below by the 5 s window; a shorter window would react faster and false-alarm more. That trade-off is untested on real data.
