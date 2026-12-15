# RoomSense CSI

[![CI](https://github.com/Nibalslim/roomsense-csi/actions/workflows/ci.yml/badge.svg)](https://github.com/Nibalslim/roomsense-csi/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Presence, movement and intrusion detection for your rooms from WiFi
**Channel State Information** — how bodies distort the radio channel.
No cameras, no packet inspection. Flash an ESP32 per room, run the
receiver, and watch each room's state live.

> **Website:** <!-- TODO: replace with the Vercel URL after deploying
> (import this repo on Vercel, root directory `dashboard`) -->
> _Coming soon — deploy pending._ The site opens on the
> **Connect your ESP32** guide and includes a labeled simulation demo.
> Your live dashboard is served locally by the receiver (step 4 below):
> a hosted page cannot receive the boards' UDP frames.

![Multi-room dashboard](dashboard/screenshot-desktop.png)

| Intrusion alert (simulated) | Mobile |
| --- | --- |
| ![Intrusion alert](dashboard/screenshot-intrusion.png) | ![Mobile dashboard](dashboard/screenshot-mobile.png) |

## Quickstart — run it on real hardware

**0. Download RoomSense CSI.** Clone the repo, or use GitHub's
**Code → Download ZIP** button and unzip it:

```sh
git clone https://github.com/Nibalslim/roomsense-csi.git
cd roomsense-csi
```

You need, per room: a **classic ESP32 devkit** (~$5–10, e.g.
ESP32-WROOM-32; avoid ESP8266, it has no CSI), a USB data cable, and a
computer on the same WiFi network to run the receiver. Python 3.10+.

**1. Configure the board.** Copy `firmware/config.example.h` to
`firmware/csi_local_config.h` (gitignored, so credentials stay local)
and set your WiFi credentials, a unique `DEVICE_ID` per board, and
`RECEIVER_IP` to the receiver computer's LAN address:

```c
static const char* DEVICE_ID = "CSI-01";          // unique per board
static const char* WIFI_SSID = "YourWiFi";
static const char* WIFI_PASSWORD = "…";
static const char* RECEIVER_IP = "192.168.1.100"; // receiver computer
static const uint16_t RECEIVER_PORT = 5500;
```

**2. Flash it.** With the board plugged in, from the project root:

```sh
pio run -d firmware -t upload
```

Arduino IDE also works — see the [firmware guide](firmware/README.md).

**3. Map boards to rooms.** `rooms.json` assigns each `DEVICE_ID` a
room and sensor name (the sample file has Living room, Kitchen,
Hallway and Office). Edit it to match your boards.

**4. Run the receiver.** Live mode is the default:

```sh
python3 -m pip install -r requirements.txt
python3 rooms.py
```

Open the printed address (`http://127.0.0.1:8765/`). That page is
your live dashboard. Every device carries an explicit **connection
state**, in the dashboard (pill, frames/second, last-frame time, time
in state), in the console (each transition is logged), and in
`/snapshot.json` (`connection_state`, `frames_per_second`,
`last_frame_age_s`, `time_in_state_s`, plus a derived `system` status):

| State | Meaning |
|---|---|
| **Not connected** | Configured board; no frame has ever arrived |
| **Connecting** | First frames arriving; stream not stable yet |
| **Calibrating** | Connected; first 200 frames build the baseline |
| **Connected · live** | Calibrated, streaming at a healthy rate |
| **Degraded** | Connected but frames slow/intermittent (gap > 2.5 s) |
| **Disconnected** | Was connected, then silent for 5 seconds |

Power the board on and watch it go **not connected → connecting →
calibrating → connected · live**, with a frames/second status line
every 10 seconds. Connection state is separate from detection
(empty / presence / movement / intrusion), which is shown once a
device is live. The state machine lives in `csi/connection.py`.

**5. Calibrate.** Keep each room **empty** for its first 200 frames —
that builds the empty-room baseline, and whatever is present becomes
"normal". Then walk in: the room should report movement, still
presence when you stop, and an intrusion alert on a sudden entry from
empty. A sensor silent for five seconds is **disconnected**
(baseline retained; it reconnects automatically when frames return). Restart the receiver and recalibrate after moving
a board. Optional Telegram/email intrusion alerts are described below.

**Honest status:** the firmware compiles for the classic ESP32 and the
full pipeline is verified end-to-end on simulated frames (see
Verification), but **physical-board testing is still pending** and the
detection thresholds were tuned on the simulator. Expect to re-tune on
real captures. An entry alert means the radio channel changed — it
cannot identify a person or whether they may enter. Only monitor
spaces where everyone has agreed to it, on a trusted local network.

### Troubleshooting first connection

- **Stuck on "Not connected"** — board and receiver must share a network;
  `RECEIVER_IP` must be the computer's LAN address (not 127.0.0.1);
  check no firewall blocks inbound UDP 5500.
- **Console ignores frames** — the board's `DEVICE_ID` must match
  `rooms.json` exactly, capitalization included; one ID per board.
- **Calibration stalls** — CSI rate depends on WiFi traffic; a quiet
  channel yields few samples. Keep the room empty until it completes.

## Try it without hardware (simulation demo)

No board yet? Two labeled-simulation options:

- Open `RoomSense-CSI.html` in a browser — the whole dashboard in one
  file. It lands on the Connect guide; **Try without hardware** runs
  the multi-room simulation (choose **Intrusion event** on a sensor to
  see an alert), and **Replay** plays back the recorded Python
  verification run.
- Or serve the receiver view on simulated Python data:
  `python3 rooms.py --simulate`.

In the simulation you can add/edit/move/remove sensors, simulate one
disconnecting, and **Export rooms** to download a `rooms.json` for the
real receiver. Sample sensors are Sofa (Living room), Counter
(Kitchen), Front door (Hallway) and Desk (Office).

Room labels identify the sensor location you configured. Radio signals
can cross walls, and different sensors in one room can disagree. The
dashboard keeps their readings separate; it cannot determine the exact
location or identity of a person.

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
- **`dashboard/`** — web dashboard (Vite + React + TypeScript). It opens on
  **Connect ESP32** onboarding for the live path; the secondary
  **Try without hardware** simulation (subcarrier heatmap, anomaly
  gauge/timeline, event log, scenario picker, baseline calibration, a
  separate browser detector with a 0–100 scale) and **Replay** mode
  (recorded Python verification run) are labeled simulated. Served by
  `rooms.py`, the same bundle becomes the live receiver view.
  Deploy: import this repo on Vercel with root directory `dashboard`, or
  build `dashboard/` and host `dist/` on GitHub Pages. See
  `dashboard/README.md`.

## Developer checks (simulated)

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
