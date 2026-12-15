"""RoomSense CSI receiver: live ESP32 frames in, room monitor out.

Live is the default path. Flash an ESP32 with ``firmware/esp32_csi.ino``
(see ``firmware/README.md``), point it at this machine, then run::

    python3 rooms.py                 # listen for ESP32 frames on UDP 5500
    python3 rooms.py --simulate      # no hardware: simulated demo data

Either way the dashboard is served on loopback; open the printed URL.
The console narrates the connection lifecycle: waiting for a device,
device connected, calibrating (keep the room empty), live frames with a
frames/second status line, and offline/returned transitions.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
import time

from csi import CSISimulator, Scenario, UDPReceiver
from csi.alerts import AlertNotifier
from csi.esp32_receiver import DEFAULT_UDP_PORT, FrameParseError
from csi.rooms import CALIBRATION, Device, RoomMonitor, devices_from_json

ROOT = Path(__file__).resolve().parent

CONNECTION_LABELS = {
    "not_connected": "not connected",
    "connecting": "connecting — first frames arriving",
    "calibrating": "connected · calibrating — keep the room empty",
    "connected_live": "connected · live",
    "degraded": "connection degraded — frames slow or intermittent",
    "disconnected": "disconnected — no frames for 5 s",
}

STATE_LABELS = {
    "waiting": "waiting for data",
    "calibrating": "connected — calibrating, keep the room empty",
    "warming_up": "calibrated — collecting samples",
    "empty": "live — room empty",
    "presence_still": "live — still presence",
    "movement": "live — movement",
    "intrusion_alert": "INTRUSION ALERT",
    "device_anomaly": "device anomaly",
    "offline": "offline (no frames for 5 s)",
}


def simulation(devices: list[Device]):
    """Yield one interleaved batch per 50 ms, with a separate radio profile per sensor."""
    sims = [CSISimulator(seed=42 + i) for i in range(len(devices))]
    cycle = (Scenario.EMPTY_ROOM, Scenario.PERSON_STILL, Scenario.WALKING,
             Scenario.INTRUSION, Scenario.DEVICE_ANOMALY)
    block = 0
    while True:
        batches = []
        for i, sim in enumerate(sims):
            scenario = cycle[0] if not block else cycle[(i + block - 1) % len(cycle)]
            batches.append(sim.generate(scenario, duration_s=10, start_time=10 * block,
                                        seed_offset=block))
        for frames in zip(*batches):
            yield [replace(f, device_id=d.id) for d, f in zip(devices, frames)]
        block += 1


class ConsoleReporter:
    """Human-readable connection lifecycle for the terminal.

    Fed by ``RoomMonitor`` state-change events plus periodic snapshots.
    ``emit`` is injectable so tests can capture lines without a terminal.
    """

    def __init__(self, devices: list[Device], live: bool, emit=print):
        self.devices = {d.id: d for d in devices}
        self.live = live
        self.emit = emit
        self.seen: set[str] = set()
        self._hinted: dict[str, float] = {}
        self._last_frames = 0
        self._last_status_at: float | None = None

    def banner(self, udp_port: int | None, url: str) -> None:
        if self.live:
            self.emit("RoomSense CSI receiver — LIVE mode (ESP32)")
            self.emit(f"Listening for ESP32 CSI frames on UDP port {udp_port} "
                      f"(all interfaces).")
            self.emit(f"Dashboard: {url}")
            names = ", ".join(f"{d.id} ({d.room} · {d.name})"
                              for d in self.devices.values())
            self.emit(f"Configured devices: {names}")
            self.emit("Waiting for ESP32 device(s)… power on a flashed board "
                      "pointed at this machine. Ctrl+C stops.")
        else:
            self.emit("RoomSense CSI receiver — SIMULATION mode (no hardware)")
            self.emit(f"Dashboard: {url}")
            self.emit("Data is simulated and labeled as such. "
                      "Run without --simulate to connect a real ESP32.")

    def on_event(self, event: dict) -> None:
        device = self.devices.get(event["id"])
        label = f"{event['room']} · {event['name']} ({event['id']})"
        state = event["state"]
        if event.get("kind") == "connection":
            connection = event["connection_state"]
            line = CONNECTION_LABELS.get(connection, connection)
            fps = event.get("frames_per_second")
            if connection in ("connected_live", "degraded") and fps:
                line += f" ({fps:.0f} frames/s)"
            if connection == "connecting" and event.get("previous_state") == "disconnected":
                line = "reconnecting — frames arriving again"
            self.emit(f"[{label}] {line}")
            return
        if state == "calibrating" and event["id"] not in self.seen:
            self.seen.add(event["id"])
            self.emit(f"[{label}] device connected — calibrating on the first "
                      f"{CALIBRATION} frames; keep the room empty.")
            return
        if device is not None:
            self.emit(f"[{label}] {STATE_LABELS.get(state, state)}")

    def rejected(self, what: str, now: float) -> None:
        """Throttled hint for frames we cannot use (unknown ID, bad JSON…)."""
        if now - self._hinted.get(what, -60) < 30:
            return
        self._hinted[what] = now
        self.emit(f"  ! Ignoring {what}. Check the board's DEVICE_ID matches "
                  f"rooms.json and it sends to this machine's IP.")

    def status_line(self, snapshot: dict, now: float) -> str | None:
        """One line every ~10 s: per-device state and aggregate frames/sec."""
        total = sum(d["frames"] for d in snapshot["devices"])
        if self._last_status_at is None:
            self._last_status_at, self._last_frames = now, total
            return None
        elapsed = now - self._last_status_at
        if elapsed < 10:
            return None
        fps = (total - self._last_frames) / elapsed
        self._last_status_at, self._last_frames = now, total
        parts = []
        for d in snapshot["devices"]:
            connection = d.get("connection_state")
            if connection == "calibrating" or d["state"] == "calibrating":
                parts.append(f"{d['id']}: calibrating "
                             f"{d['buffered']}/{snapshot['calibration_frames']}")
            elif connection:
                part = f"{d['id']}: {CONNECTION_LABELS.get(connection, connection)}"
                if connection == "connected_live":
                    part += f" ({STATE_LABELS.get(d['state'], d['state'])})"
                fps = d.get("frames_per_second")
                if fps:
                    part += f" {fps:.0f} fps"
                parts.append(part)
            elif d["frames"] == 0:
                parts.append(f"{d['id']}: waiting")
            else:
                parts.append(f"{d['id']}: {STATE_LABELS.get(d['state'], d['state'])}")
        line = f"Status: {' · '.join(parts)} · {fps:.0f} frames/s"
        if snapshot["rejected"]:
            line += f" · {snapshot['rejected']} rejected"
        self.emit(line)
        return line


def handler_for(monitor: RoomMonitor, page: bytes):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            port = self.server.server_port
            if self.headers.get('Host') not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self.send_error(403)
                return
            if self.path == "/":
                body = page
                mime = "text/html"
            elif self.path == "/snapshot.json":
                body = json.dumps(monitor.snapshot(time.monotonic()), allow_nan=False).encode()
                mime = "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def run_live(monitor: RoomMonitor, reporter: ConsoleReporter, udp_port: int) -> None:
    """Receive ESP32 frames until Ctrl+C, narrating as devices come and go."""
    last_status_check = 0.0
    with UDPReceiver(port=udp_port) as rx:
        while True:
            try:
                frame, address = rx.recv_with_peer(timeout_s=1.0)
            except socket.timeout:
                frame = None
            except FrameParseError:
                with monitor.lock:
                    monitor.rejected += 1
                reporter.rejected("a datagram that is not a valid CSI frame",
                                  time.monotonic())
                frame = None
            if frame is not None and not monitor.feed(frame, address,
                                                      time.monotonic()):
                reporter.rejected(
                    f"frames from {frame.device_id!r} at {address} "
                    f"(unknown ID, wrong source, or conflicting sender)",
                    time.monotonic())
            now = time.monotonic()
            if now - last_status_check >= 1.0:
                last_status_check = now
                reporter.status_line(monitor.snapshot(now), now)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "rooms.json")
    parser.add_argument("--udp-port", type=int, default=DEFAULT_UDP_PORT,
                        help=f"UDP port for ESP32 frames (default {DEFAULT_UDP_PORT})")
    parser.add_argument("--simulate", action="store_true",
                        help="demo with simulated data instead of a real ESP32")
    parser.add_argument("--port", type=int, default=8765, help="local dashboard port")
    args = parser.parse_args()
    try:
        devices = devices_from_json(json.loads(args.config.read_text(encoding="utf8")))
        page = (ROOT / "RoomSense-CSI.html").read_bytes()
    except (ValueError, OSError) as err:
        parser.error(str(err))
    page = page.replace(b"<head>", b'<head><meta name="csi-receiver" content="local">', 1)
    live = not args.simulate
    notifier = AlertNotifier.from_env()  # disabled unless configured; see README
    if notifier.enabled:
        print(f"Alert notifications on ({', '.join(notifier.channels())}), "
              f"cooldown {notifier.config.cooldown_seconds:.0f}s.", flush=True)
    reporter = ConsoleReporter(devices, live,
                               emit=lambda line: print(line, flush=True))

    def on_event(event):
        reporter.on_event(event)
        if notifier.enabled:
            notifier.notify(event["state"], device_id=event["id"],
                            device_name=event["name"], room=event["room"],
                            source=event["source"], score=event.get("score"))

    monitor = RoomMonitor(devices, "esp32" if live else "simulated",
                          on_event=on_event, started_at=time.monotonic())
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(monitor, page)) as http:
        reporter.banner(args.udp_port if live else None,
                        f"http://127.0.0.1:{http.server_port}/")
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            if live:
                run_live(monitor, reporter, args.udp_port)
            else:
                deadline = time.monotonic()
                for tick, batch in enumerate(simulation(devices)):
                    for frame in batch:
                        monitor.feed(frame, "simulation", time.monotonic())
                    if tick % 20 == 0:  # 1 s: drive connection transitions
                        now = time.monotonic()
                        reporter.status_line(monitor.snapshot(now), now)
                    deadline += 0.05
                    time.sleep(max(0, deadline - time.monotonic()))
        except KeyboardInterrupt:
            print("\nStopped.", flush=True)
        finally:
            http.shutdown()


if __name__ == "__main__":
    main()
