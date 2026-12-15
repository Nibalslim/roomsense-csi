"""Serve the multi-room Python receiver on loopback. Default input is simulated."""
from __future__ import annotations

import argparse
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time

from csi import CSISimulator, Scenario, UDPReceiver
from csi.alerts import AlertNotifier
from csi.esp32_receiver import FrameParseError
from csi.rooms import Device, RoomMonitor, devices_from_json

ROOT = Path(__file__).resolve().parent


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "rooms.json")
    parser.add_argument("--udp-port", type=int, help="use configured ESP32 senders instead of simulation")
    parser.add_argument("--port", type=int, default=8765, help="local dashboard port")
    args = parser.parse_args()
    try:
        devices = devices_from_json(json.loads(args.config.read_text(encoding="utf8")))
        page = (ROOT / "RoomSense-CSI.html").read_bytes()
    except (ValueError, OSError) as err:
        parser.error(str(err))
    page = page.replace(b"<head>", b'<head><meta name="csi-receiver" content="local">', 1)
    live = args.udp_port is not None
    notifier = AlertNotifier.from_env()  # disabled unless configured; see README
    if notifier.enabled:
        print(f"Alert notifications on ({', '.join(notifier.channels())}), "
              f"cooldown {notifier.config.cooldown_seconds:.0f}s.", flush=True)

    def on_event(event):
        notifier.notify(event["state"], device_id=event["id"],
                        device_name=event["name"], room=event["room"],
                        source=event["source"], score=event.get("score"))

    monitor = RoomMonitor(devices, "esp32" if live else "simulated",
                          on_event=on_event if notifier.enabled else None)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(monitor, page)) as http:
        print(f"[{monitor.source.upper()}] http://127.0.0.1:{http.server_port}/ "
              f"({len(devices)} devices)", flush=True)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            if live:
                print("Keep each room empty for its first 200 frames.", flush=True)
                with UDPReceiver(port=args.udp_port) as rx:
                    while True:
                        try:
                            frame, address = rx.recv_with_peer()
                        except FrameParseError:
                            with monitor.lock:
                                monitor.rejected += 1
                            continue
                        monitor.feed(frame, address, time.monotonic())
            else:
                deadline = time.monotonic()
                for batch in simulation(devices):
                    for frame in batch:
                        monitor.feed(frame, "simulation", time.monotonic())
                    deadline += 0.05
                    time.sleep(max(0, deadline - time.monotonic()))
        except KeyboardInterrupt:
            pass
        finally:
            http.shutdown()


if __name__ == "__main__":
    main()
