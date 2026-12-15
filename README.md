# RoomSense CSI

[![CI](https://github.com/Nibalslim/roomsense-csi/actions/workflows/ci.yml/badge.svg)](https://github.com/Nibalslim/roomsense-csi/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **Live demo:** <!-- TODO: replace with the Vercel URL after deploying
> (import this repo on Vercel, root directory `dashboard`) -->
> _Coming soon — deploy pending._ Until then, open `RoomSense-CSI.html`
> locally: the whole multi-room dashboard in one file, no server needed.
> The demo runs on **simulated data**, labeled as such in the UI.

![Multi-room dashboard](dashboard/screenshot-desktop.png)

| Intrusion alert (simulated) | Mobile |
| --- | --- |
| ![Intrusion alert](dashboard/screenshot-intrusion.png) | ![Mobile dashboard](dashboard/screenshot-mobile.png) |

This prototype detects changes in a room by comparing WiFi Channel State
Information (CSI) against an empty-room baseline. It processes signal
measurements without reading network payloads. An entry alert indicates
a change in the radio channel. It cannot identify a person or establish
whether someone has permission to enter.

## Rooms and devices

**Start here.** Open `RoomSense-CSI.html` in a modern browser. It includes
a multi-room simulation and the original single-room Python replay. No
server or hardware is needed for this file. The example sensors are
Sofa in Living room, Counter in Kitchen, Front door in Hallway and
Desk in Office. These are sample labels you can change.

1. Select a sensor to see its status, charts and scenario controls.
   Choose **Intrusion event** to simulate an entry. Alerts and the event
   log show the assigned room, device name and ID. Other devices keep running.
2. Use **Add device** to add a sensor. Type a room name or pick an existing
   room to put multiple sensors there. Device IDs must be unique.
3. Use **Edit device** to rename, move or remove a sensor. Moving a sensor
   resets its simulated baseline and chart history. Use **Simulate offline**
   and **Reconnect** to test loss of data for just that sensor.
4. The browser saves assignments locally when storage is available.
   Scenarios, calibrations and history are session data. **Export rooms**
   downloads assignments for the Python receiver. Use the same capitalization
   for each board's ID. Room names stay on the receiver.

Room labels identify the sensor location you configured. Radio signals can
cross walls, and different sensors in one room can disagree. The dashboard
keeps their readings separate. It cannot determine the exact location or
identity of a person. The firmware has been compiled for the original ESP32,
but physical tests are still pending.

### Local Python monitor

From the project directory, use Python 3.10 or later.

```sh
python3 -m pip install -r requirements.txt
python3 rooms.py
```

Open the local URL printed in the terminal. This runs the **Python simulation**
with separate baselines and 10-second scenario blocks. It accepts a different
map via `--config path/to/rooms.json`. The read-only page is served on
127.0.0.1. Keep the terminal open while using it. Stop with Ctrl+C.

For the experimental hardware path, match each device ID to one board as
described in the [firmware guide](firmware/README.md). Run
`python3 rooms.py --udp-port 5500 --config rooms.json` and open the printed
address. The Python receiver uses the first 200 valid frames per device
as its empty-room baseline. A device with no data is shown as waiting.
A gap of five seconds marks it offline and clears the current reading.
On return it needs a fresh window. A previously completed baseline is retained.
Restart the receiver and calibrate with empty rooms after moving a device or
changing a sender's address, channel width or configuration.

### Multi-room check

Run `python3 verify_rooms.py` in memory or `python3 verify_rooms.py --loopback`
to use local UDP. The [recorded test](rooms-results.json) compares each
sensor's interleaved classifications and scores against its own isolated run.
All 4,720 decisions matched across 48,000 synthetic frames. This checks data
separation. It does not measure physical room localization accuracy.
The original single-room verification is separate.

## Architecture

```
 simulated frames ──┐
 (csi/simulator.py) │
                    ├──> processing.py ──> detector.py ──> events
 ESP32 frames ──────┘    (phase sanitize,   (baseline profile,
 (csi/esp32_receiver.py,  outlier removal,   Mahalanobis-style score,
  UDP / serial JSON)      FFT features)      rule classification)
```

- **`csi/simulator.py`** — deterministic simulated CSI (64 subcarriers,
  20 Hz): multipath fading profile, noise, breathing (~0.25 Hz) for a
  still person, Doppler-ish modulation for walking, a sudden-entry
  transition for intrusion, and a static narrowband jump + RSSI rise for
  a device anomaly. Scenarios: `empty_room`, `person_still`, `walking`,
  `intrusion`, `device_anomaly`. Same seed ⇒ identical frames.
- **`csi/processing.py`** — phase sanitisation (unwrap + linear-slope
  removal), Hampel-style outlier clipping, relative variance, and window
  features including motion energy, adjacent-subcarrier
  correlation, breathing/motion spectral band ratios (FFT), within-window
  step change, phase spread.
- **`csi/detector.py`** — calibrate on the empty room (per-subcarrier
  mean/σ + RSSI), score windows by diagonal-Mahalanobis distance from
  baseline, classify as `empty` / `presence_still` / `movement` /
  `intrusion_alert` / `device_anomaly`, emit events on change/alert.
  Thresholds are named constants, tuned on the simulator, to be re-tuned
  on real captures.
- **`csi/esp32_receiver.py`** — UDP + serial JSON frame ingestion feeding
  the identical pipeline; protocol documented in the module docstring.
  No hardware needed to import or test (mock sockets/streams).
- **`firmware/esp32_csi.ino`** — ESP32 sketch capturing CSI via the
  `esp_wifi` CSI callback and streaming JSON frames over UDP.
  **Hardware testing pending.** See `firmware/README.md`.
- **`dashboard/`** — web dashboard (Vite + React + TypeScript): subcarrier heatmap, anomaly gauge/timeline, event log,
  scenario picker, baseline calibration, and a **Replay** mode that plays
  back the recorded Python verification run. Live mode uses a separate browser detector
  with a 0–100 scale. Both modes label the data as simulated.
  Deploy: import this repo on Vercel with root directory `dashboard`, or
  build `dashboard/` and host `dist/` on GitHub Pages. See
  `dashboard/README.md`.

## Run it (simulated)

```bash
python3 -m pip install -r requirements.txt  # NumPy and Pillow
python3 demo.py                        # full simulated timeline
python3 demo.py --scenario intrusion   # one scenario
python3 -m unittest discover -s tests -v
python3 verify_simulation.py           # end-to-end verification (below)
```

## Verification (simulated, end to end)

`python3 verify_simulation.py` runs the real pipeline
(simulator → processing → detector) through a scripted 10-minute,
20 Hz timeline (12,000 frames, accelerated clock): empty room with
30 s baseline calibration → person enters → still → walking → leaves →
empty → sudden intrusion entry → empty → device anomaly. The detector
only sees CSI frames; ground truth scores it afterwards. It writes
`VERIFICATION.md`, `verification-results.json`,
`verification-trace.png`, and the dashboard replay asset
(`dashboard/public/replay-run.json`, played back in the dashboard's
**Replay** mode — the recorded Python output, not the client-side sim).

The following results use seed 42. See [the full report](VERIFICATION.md).

- **97.02%** across all decisions (1,106 of 1,140). Excluding five
  seconds after each segment change gives **100%** (1,060 of 1,060).
  Ongoing movement counts as correct after entry. Alert latency is
  measured separately. All four additional seeds scored 100% with grace.
- Intrusion alert **2.45 s** after entry; device anomaly **3.45 s**;
  person entry 1.45 s to first movement/alert; still/empty states
  ~3.95 s (window must flush walking frames).
- **0 false alerts** during empty + still periods (650 scored
  decisions) and 0 stray intrusion alerts outside the two entries.
- The first verification run found a real bug — exits and device
  switch-on fired `intrusion_alert` because the step-change feature is
  unsigned — fixed by requiring an intrusion step to start near the
  empty baseline and end away from it, with regression tests.

**Honest limits:** this validates pipeline logic against the
simulator's own physics. It is **not** evidence of real-world RF
accuracy: thresholds were tuned on this simulator, segment boundaries
are cleaner than reality, and no ESP32/real room is involved. Real
accuracy requires hardware captures and re-tuning.

## Single-device CLI for hardware testing

```bash
python3 demo.py --udp-port 5500        # first 200 frames = empty baseline
```

For more than one device, use `rooms.py` as described above.
The single-device CLI follows the first sender. It advances a 100-frame window by 10 samples. At 20 Hz that gives
a decision every half second. The board's capture rate depends on traffic.
The verification run uses a longer 600-frame calibration. The batch helper
`process_stream` intentionally groups disjoint windows. Use `sliding_windows`
for continuous monitoring.

## Interpretation and limitations

- The Python score is the root mean square of per-subcarrier deviations
  in baseline standard deviations. The classifier uses amplitude shift,
  variance, motion, entry direction and RSSI. The breathing band informs
  heuristic confidence. Phase spread and neighboring correlations are
  diagnostics. No score represents a probability of intrusion.
- The FFT interpolates uneven sampling onto a uniform grid. Large gaps
  and variable rates can distort the result. The simulator has stable
  sampling and synthetic room profiles. Thresholds need independent
  evaluation on labeled captures.
- The receiver uses the source field as metadata. UDP does not prove
  which device sent a frame. Keep experiments on a trusted local network
  with consent from people in the monitored space. Treat occupancy
  measurements as private.

## Alert notifications (optional, off by default)

`rooms.py` and `demo.py` can send a Telegram message and/or email when a
sensor enters `intrusion_alert` or `device_anomaly`. Nothing is sent
until you configure a channel, and alerts raised on simulated data are
labeled `[SIMULATED]` in the message. Repeat alerts for the same sensor
and state are rate-limited by a cooldown (default 300 s); a different
room or state notifies immediately.

Configure with environment variables (see [`.env.example`](.env.example))
or a JSON file named by `CSI_ALERT_CONFIG` (see
[`alerts.example.json`](alerts.example.json); copy it to `alerts.json`,
which is gitignored). Environment variables win over the file. Never
commit real tokens or passwords.

**Telegram:** message [@BotFather](https://t.me/BotFather), run
`/newbot`, and copy the bot token. Send your new bot any message, then
open `https://api.telegram.org/bot<TOKEN>/getUpdates` to read your
`chat.id`. Set `CSI_ALERT_TELEGRAM_BOT_TOKEN` and
`CSI_ALERT_TELEGRAM_CHAT_ID`.

**Email (SMTP):** set `CSI_ALERT_SMTP_HOST`, `CSI_ALERT_SMTP_PORT`
(587 for STARTTLS), `CSI_ALERT_SMTP_USERNAME`, `CSI_ALERT_SMTP_PASSWORD`,
`CSI_ALERT_SMTP_FROM`, and `CSI_ALERT_SMTP_TO` (comma-separated for
several recipients). For Gmail, use an
[App Password](https://myaccount.google.com/apppasswords), not your
account password.

Optional tuning: `CSI_ALERT_COOLDOWN_SECONDS`,
`CSI_ALERT_STATES` (comma-separated, default
`intrusion_alert,device_anomaly`).

## License

[MIT](LICENSE) — Copyright © 2026 Nibal Sleem.
