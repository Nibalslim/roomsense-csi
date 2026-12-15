import { useState } from 'react';
import { CONNECTION_ORDER, ConnectionPill } from './connection';

/* Live-hardware onboarding: the primary path. A browser page cannot
   receive UDP, so the live dashboard is the one rooms.py serves on
   loopback; this page walks the user to that point. Simulation and
   replay are the secondary "try without hardware" modes. */

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="copy-btn"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1600);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? 'Copied' : 'Copy'}
    </button>
  );
}

function Code({ children }: { children: string }) {
  return (
    <div className="code-block">
      <pre>{children}</pre>
      <CopyButton text={children} />
    </div>
  );
}

/* The six connection states every device moves through, exactly as the
   receiver reports them (csi/connection.py). Detection (empty / presence
   / movement / intrusion) is a separate axis shown once a device is live. */
const STATE_NOTES: Record<string, string> = {
  not_connected: 'Receiver listening on UDP 5500; this board has never sent a frame. Check power, WiFi and RECEIVER_IP.',
  connecting: 'First frames arriving. A few stable frames move it to calibrating (or straight back to live after a reconnect).',
  calibrating: 'First 200 frames build the empty-room baseline — keep the room empty.',
  connected_live: 'Calibrated and streaming. Presence, movement and intrusion update in real time, with frames/sec shown.',
  degraded: 'Frames slow or intermittent (gap over 2.5 s). Usually weak WiFi or a quiet channel; detection continues.',
  disconnected: 'Silent for 5 seconds. Baseline is kept; when the board returns it reconnects without recalibrating.',
};

const TROUBLESHOOTING: Array<[string, string]> = [
  ['Receiver stuck on “Waiting for device”',
   'Board and receiver must share a network. Check RECEIVER_IP is this computer’s LAN address (not 127.0.0.1), the WiFi credentials are right, and no firewall blocks inbound UDP 5500.'],
  ['Console says frames are being ignored',
   'The board’s DEVICE_ID must match an id in rooms.json exactly, including capitalization. Each board needs its own ID.'],
  ['Calibration never finishes',
   'Frames are arriving too slowly or stopping. CSI rate depends on WiFi traffic — a quiet channel yields few samples. Keep the room empty until it completes.'],
  ['Everything alerts after moving the board',
   'The baseline describes the old position. Restart the receiver and recalibrate with the room empty.'],
  ['Wrong room names',
   'Room names come from rooms.json on the receiver, not from the board. Edit the file (or export it from the simulation’s device editor) and restart.'],
];

export default function Connect({
  onTrySimulation,
  onReplay,
}: {
  onTrySimulation: () => void;
  onReplay: () => void;
}) {
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Connect your ESP32</h1>
          <p className="page-sub">
            Run RoomSense CSI on real hardware: a flashed ESP32 streams WiFi
            Channel State Information to the local receiver, which detects
            presence, movement and intrusion per room. About 15 minutes,
            most of it waiting for the first flash.
          </p>
        </div>
        <span className="page-meta live-chip">
          <span className="live-dot" /> Live hardware path
        </span>
      </div>

      <section className="panel" id="receiver-states" aria-label="Receiver states">
        <div className="panel-head">
          <h2>What you will see</h2>
          <span className="panel-meta">Receiver + dashboard states</span>
        </div>
        <div className="panel-body">
          <div className="state-strip">
            {CONNECTION_ORDER.map(state => (
              <div className="state-step" key={state}>
                <ConnectionPill state={state} />
                <p>{STATE_NOTES[state]}</p>
              </div>
            ))}
          </div>
          <p className="card-sub" style={{ marginTop: 12 }}>
            Every device card shows its connection pill, frames/sec, last-frame
            time and time in state; the header shows the overall system status
            derived from all devices. The console logs each transition as it
            happens.
          </p>
        </div>
      </section>

      <div className="grid connect-grid" id="setup">
        <section className="panel span-6">
          <div className="panel-head"><h2>1 · Get the hardware</h2><span className="panel-meta">~$5–10 per room</span></div>
          <div className="panel-body">
            <ul className="plain-list">
              <li><strong>ESP32 devkit</strong> (classic ESP32, e.g. ESP32-WROOM-32 board) — one per monitored room. Avoid ESP8266; it has no CSI.</li>
              <li><strong>USB data cable</strong> for flashing and power.</li>
              <li>A computer on the <strong>same WiFi network</strong> to run the receiver.</li>
            </ul>
            <p className="card-sub">
              No camera, no extra sensors. The board listens to the WiFi
              channel it is connected to; people moving through the room
              disturb that channel in measurable ways.
            </p>
          </div>
        </section>

        <section className="panel span-6">
          <div className="panel-head"><h2>2 · Flash the firmware</h2><span className="panel-meta">PlatformIO or Arduino IDE</span></div>
          <div className="panel-body">
            <p className="card-sub">
              Clone the repo, plug the board in, then from the project root:
            </p>
            <Code>{'pio run -d firmware -t upload'}</Code>
            <p className="card-sub">
              Arduino IDE works too: put the sketch and headers from{' '}
              <code>firmware/</code> in one sketch folder and upload with the
              ESP32 Dev Module board selected. Full detail in{' '}
              <code>firmware/README.md</code>.
            </p>
          </div>
        </section>

        <section className="panel span-6">
          <div className="panel-head"><h2>3 · Configure the board</h2><span className="panel-meta">firmware/csi_local_config.h</span></div>
          <div className="panel-body">
            <p className="card-sub">
              Copy <code>firmware/config.example.h</code> to{' '}
              <code>firmware/csi_local_config.h</code> (gitignored — your
              credentials stay local) and set:
            </p>
            <Code>{`static const char* DEVICE_ID = "CSI-01";   // unique per board
static const char* WIFI_SSID = "YourWiFi";
static const char* WIFI_PASSWORD = "…";
static const char* RECEIVER_IP = "192.168.1.100";  // this computer
static const uint16_t RECEIVER_PORT = 5500;`}</Code>
            <p className="card-sub">
              <code>DEVICE_ID</code> must match an entry in{' '}
              <code>rooms.json</code> — that file maps each board to its room
              name. Find this computer’s LAN IP in its network settings
              (<code>ipconfig</code> / <code>ip addr</code>).
            </p>
          </div>
        </section>

        <section className="panel span-6">
          <div className="panel-head"><h2>4 · Run the receiver</h2><span className="panel-meta">Python 3.10+</span></div>
          <div className="panel-body">
            <Code>{`python3 -m pip install -r requirements.txt
python3 rooms.py`}</Code>
            <p className="card-sub">
              Live mode is the default: it listens for ESP32 frames on UDP
              5500 and prints the dashboard address (
              <code>http://127.0.0.1:8765/</code>). Open that address —{' '}
              <strong>that</strong> page is your live dashboard. This hosted
              page cannot receive UDP frames, so it can only show the
              simulation. Power the board on and watch the console go{' '}
              <em>not connected → connecting → calibrating → connected · live</em>.
            </p>
          </div>
        </section>

        <section className="panel span-12">
          <div className="panel-head"><h2>5 · Calibrate, then it watches the room</h2><span className="panel-meta">First 200 frames</span></div>
          <div className="panel-body">
            <ol className="calib-steps connect-steps">
              <li>Keep the room <strong>empty</strong> while the first 200 frames build the baseline — whatever is present becomes “normal”.</li>
              <li>Walk in. The dashboard should move to <strong>movement</strong>, then <strong>still presence</strong> when you stop; a sudden entry from empty raises an <strong>intrusion alert</strong>.</li>
              <li>Optional: turn on Telegram/email alerts (see the README’s alert section) so intrusions reach your phone.</li>
              <li>Add a board per room: flash with a new <code>DEVICE_ID</code>, add it to <code>rooms.json</code>, restart the receiver.</li>
            </ol>
            <p className="card-sub">
              Honest status: the firmware compiles for the classic ESP32 and
              the full pipeline is verified end-to-end on simulated frames,
              but detection thresholds were tuned on the simulator and{' '}
              <strong>physical-board testing is still pending</strong>.
              Expect to re-tune thresholds on real captures, and only monitor
              spaces where everyone has agreed to it.
            </p>
          </div>
        </section>

        <section className="panel span-12" id="troubleshooting">
          <div className="panel-head"><h2>Troubleshooting</h2><span className="panel-meta">First-run problems</span></div>
          <div className="panel-body flush">
            <table className="trouble-table">
              <tbody>
                {TROUBLESHOOTING.map(([problem, fix]) => (
                  <tr key={problem}>
                    <th scope="row">{problem}</th>
                    <td>{fix}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel span-12 try-panel">
          <div className="panel-body try-body">
            <div>
              <strong>No hardware yet?</strong>
              <p className="card-sub">
                Try the multi-room simulation (simulated data, labeled as
                such) or replay the recorded verification run — same
                detection ideas, no board required.
              </p>
            </div>
            <div className="try-actions">
              <button type="button" className="btn" onClick={onTrySimulation}>
                Try without hardware
              </button>
              <button type="button" className="btn" onClick={onReplay}>
                Watch the replay
              </button>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
