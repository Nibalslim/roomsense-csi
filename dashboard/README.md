# RoomSense CSI — Dashboard

Web dashboard for the RoomSense CSI: presence, movement and
intrusion detection from WiFi **Channel State Information** — how bodies
distort the radio channel — with no cameras and no packet inspection.

Vite + React + TypeScript. Fully static: no backend, deployable to Vercel or
GitHub Pages as-is.

## Connect first, simulate second

The dashboard opens on **Connect ESP32**: step-by-step onboarding for
running on real hardware (flash, configure, run the local receiver,
calibrate). A browser page cannot receive UDP frames, so the live
dashboard is the page `python3 rooms.py` serves on loopback — the
Connect tab walks the user to it, and the receiver view shows
waiting → calibrating → live states with frames/sec.

Two secondary modes display simulated data, labeled as such:

**Try without hardware** generates an independent stream for each sensor with a 64-subcarrier
baseline and scenario-dependent noise. The browser detector uses static
offset, motion and dropout features, a 0–100 score, persistence and a
latched alert. Device faults represent subcarrier dropouts in this mode.

**Replay** reads `public/replay-run.json`, a recorded Python simulation.
The Python detector scores 100-frame windows every 10 frames. Device
anomalies use a static amplitude change and rising RSSI. The two scores
use different units and thresholds. Only Replay shows Python results in the static dashboard.

Run `python3 verify_simulation.py` from the project root to refresh the
recording before building. Open `?mode=replay&t=453` to view the scripted
alert. Results show both overall accuracy and accuracy after a five-second
transition grace period.

## Rooms

Select a device to focus its charts. **Add device** creates a sensor in
an existing or new room. **Edit device** changes the selected assignment.
The browser stores names and IDs under `csi.devices.v1`. **Export rooms**
downloads a Python receiver configuration. Each sensor retains its own
baseline, status, alert, history and selected subcarrier during a session.
The original single-room Replay pauses all simulated sensors.

## Features

- Connect-your-ESP32 onboarding as the landing view
- Simulated CSI stream (~15 fps) generated in the browser (secondary mode)
- Subcarrier heatmap (64 subcarriers × 16 s, canvas) — click a row to
  inspect that subcarrier
- Amplitude waveform (mean + selected subcarrier)
- Anomaly-score gauge and timeline with the intrusion threshold line
- Color-coded room status: Empty / Presence / Movement / INTRUSION ALERT /
  Device anomaly, with the underlying feature values shown
- Scenario picker (empty / present / walking / intrusion / device anomaly);
  the detector only sees the stream and must classify it itself
- Three-second baseline calibration in the empty-room scenario
- Alerts and events labeled with room, name and device ID
- Responsive room selector and detailed charts
- Deep-link a scenario for demos: `?scenario=intrusion` (also `empty`,
  `presence`, `walking`, `device-anomaly`)

## Run locally

```bash
npm ci
npm run dev      # dev server
npm run build    # type-check + production build into dist/
npm run preview  # serve the production build
```

## Deploy

The build uses a relative base (`base: './'` in `vite.config.ts`), so the
same `dist/` works at a domain root and under a sub-path.

**Vercel:** import the repo, set the root directory to `dashboard/`.
Framework preset "Vite" is auto-detected (build `npm run build`, output
`dist`). No environment variables, no backend.

**GitHub Pages:** build and publish `dist/` (e.g. with the
`actions/deploy-pages` workflow, uploading `dashboard/dist` as the Pages
artifact). The relative base means asset URLs resolve correctly under
`https://<user>.github.io/<repo>/`.

## Offline build and local monitor

After building, run `python3 build_offline.py` from the project root.
This creates `RoomSense-CSI.html` with the styles, script and replay embedded.
The browser demo uses sample names from `src/sim/defaults.json`. Private
receiver assignments are separate from the frontend bundle.

Run `python3 rooms.py` from the project root to serve the read-only receiver
view. Live ESP32 input is the default (UDP 5500; `--udp-port` changes it);
`--simulate` serves simulated Python data instead. This local view polls
`/snapshot.json` twice per second. If the receiver stops, readings are
hidden until it reconnects. The static browser demo cannot ingest UDP.
