"""Device registry and independent CSI windows for a single local receiver."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from threading import Lock

from .connection import (HEARTBEAT_TIMEOUT_SECONDS, ConnectionTracker,
                         system_status)
from .detector import CSIDetector, STEP_FRAMES, WINDOW_FRAMES
from .simulator import CSIFrame, DEVICE_ID

CALIBRATION = 2 * WINDOW_FRAMES
# Detection readings go stale on the same heartbeat as the connection.
STALE_SECONDS = HEARTBEAT_TIMEOUT_SECONDS


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    room: str


def devices_from_json(rows: object) -> list[Device]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty list of devices")
    devices: list[Device] = []
    seen: set[str] = set()
    rooms: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str)
                                                for k in ("id", "name", "room")):
            raise ValueError("Every device needs an id, name and room")
        key = row["id"]
        if not DEVICE_ID.fullmatch(key) or key.lower() in seen:
            raise ValueError(f"Invalid or duplicate device ID {key!r}")
        seen.add(key.lower())
        name, room = row["name"].strip(), row["room"].strip()
        if any(not label or len(label) > 48 or not label.isprintable()
               for label in (name, room)):
            raise ValueError("Room and sensor names require 1–48 printable characters")
        devices.append(Device(key, name, rooms.setdefault(room.lower(), room)))
    return devices


@dataclass
class Sensor:
    device: Device
    detector: CSIDetector = field(default_factory=CSIDetector)
    window: deque[CSIFrame] = field(default_factory=lambda: deque(maxlen=CALIBRATION))
    peer: str | None = None
    width: int | None = None
    last_seen: float | None = None
    last_timestamp: float | None = None
    state: str = "waiting"
    score: float | None = None
    rssi: float | None = None
    received: int = 0
    pending: int = 0
    connection: ConnectionTracker = field(default_factory=ConnectionTracker)

    def expire(self, now: float) -> None:
        if self.last_seen is None or now - self.last_seen < STALE_SECONDS:
            return
        if self.state != "offline":
            self.state = "offline"
            self.score = self.rssi = self.last_timestamp = None
            self.pending = 0
            self.window.clear()

    def accept(self, frame: CSIFrame, peer: str, now: float) -> bool:
        # Reject conflicting senders, widths and reordered samples before
        # they can contribute to a baseline or refresh a stale sensor.
        if ((self.peer is not None and peer != self.peer)
                or (self.width is not None and self.width != frame.n_subcarriers)
                or (self.last_timestamp is not None and frame.timestamp <= self.last_timestamp)):
            return False
        self.peer, self.width = peer, frame.n_subcarriers
        self.last_seen, self.last_timestamp = now, frame.timestamp
        self.received += 1
        self.rssi = round(frame.rssi, 1)
        self.window.append(frame)
        if not self.detector.is_calibrated:
            self.state = "calibrating"
            if len(self.window) == CALIBRATION:
                self.detector.calibrate(list(self.window))
                self.window = deque(self.window, maxlen=WINDOW_FRAMES)
                self.state = "warming_up"
            return True
        # Never bridge an offline gap with pre-gap frames. Keep the prior
        # empty-room baseline rather than recalibrating an occupied room.
        self.pending += 1
        if len(self.window) < WINDOW_FRAMES:
            self.state = "warming_up"
            return True
        if self.pending >= STEP_FRAMES:
            self.pending = 0
            result = self.detector.classify_window(list(self.window))
            self.score = round(result.anomaly_score, 3)
            self.state = result.classification.value
            self.detector.events.clear()
        return True


class RoomMonitor:
    """Use local arrival time for liveness and per-board time for analysis.

    ``on_event`` (optional) is called with each recorded state-change event
    dict; ``rooms.py`` uses it for alert notifications. It runs under the
    monitor lock, so it must be fast and non-blocking.
    """

    def __init__(self, devices: list[Device], source: str = "esp32",
                 on_event=None, started_at: float | None = None):
        self.sensors = {d.id: Sensor(d) for d in devices}
        if not devices or len(self.sensors) != len(devices):
            raise ValueError("Each sensor needs a distinct device ID")
        self.source = source
        self.rejected = 0
        self.events: deque[dict] = deque(maxlen=100)
        self.lock = Lock()
        self.on_event = on_event
        if started_at is not None:
            for sensor in self.sensors.values():
                sensor.connection.start(started_at)

    def _record(self, sensor: Sensor, now: float, kind: str = "detection",
                previous: str | None = None) -> None:
        event = dict(**asdict(sensor.device), source=self.source, kind=kind,
                     state=sensor.state, score=sensor.score, at=now,
                     connection_state=sensor.connection.state,
                     previous_state=previous,
                     frames_per_second=sensor.connection.frames_per_second(now))
        self.events.appendleft(event)
        if self.on_event is not None:
            self.on_event(event)

    def _evaluate_connection(self, sensor: Sensor, now: float) -> None:
        """Advance the connection state machine; log every transition."""
        previous = sensor.connection.state
        changed = sensor.connection.evaluate(
            now, calibrated=sensor.detector.is_calibrated,
            window_ready=len(sensor.window) >= WINDOW_FRAMES)
        if changed:
            self._record(sensor, now, kind="connection", previous=previous)

    def _expire(self, sensor: Sensor, now: float) -> None:
        before = sensor.state
        sensor.expire(now)
        if sensor.state != before:
            self._record(sensor, now)
        self._evaluate_connection(sensor, now)

    def feed(self, frame: CSIFrame, peer: str, now: float) -> bool:
        with self.lock:
            sensor = self.sensors.get(frame.device_id)
            if not sensor or frame.source != self.source:
                self.rejected += 1
                return False
            self._expire(sensor, now)
            before = sensor.state
            if not sensor.accept(frame, peer, now):
                self.rejected += 1
                return False
            previous_connection = sensor.connection.state
            if sensor.connection.note_frame(now):
                self._record(sensor, now, kind="connection",
                             previous=previous_connection)
            self._evaluate_connection(sensor, now)
            if sensor.state != before:
                self._record(sensor, now)
            return True

    def snapshot(self, now: float) -> dict:
        with self.lock:
            devices = []
            for sensor in self.sensors.values():
                self._expire(sensor, now)
                age = None if sensor.last_seen is None else round(max(0, now - sensor.last_seen), 1)
                devices.append(dict(**asdict(sensor.device), state=sensor.state, age=age,
                                    score=sensor.score, rssi=sensor.rssi, frames=sensor.received,
                                    calibrated=sensor.detector.is_calibrated,
                                    buffered=len(sensor.window),
                                    **sensor.connection.describe(now)))
            events = [{**e, "age": round(max(0, now - e["at"]), 1)} for e in self.events]
            return dict(source=self.source, devices=devices, rejected=self.rejected,
                        calibration_frames=CALIBRATION, events=events,
                        system=system_status([d["connection_state"]
                                              for d in devices]))
