"""Ingestion of real ESP32 CSI frames over UDP or serial.

UNTESTED WITHOUT HARDWARE: no ESP32 was available while writing this.
The parsing/transport code is unit-tested with mock sockets/streams, but
the firmware side (``firmware/esp32_csi.ino``) and the end-to-end path
have never run against a real device.

Frame protocol (one JSON object per UDP datagram / per serial line)
--------------------------------------------------------------------
::

    {
      "timestamp": 1234.567,          // seconds, device monotonic clock
      "amplitudes": [12.3, ...],      // per-subcarrier amplitude (>= 0)
      "phases":     [0.42, ...],      // per-subcarrier phase, radians
      "rssi": -47,                    // dBm
      "source": "esp32",              // optional; defaults to "esp32"
      "device_id": "CSI-01"           // required for multi-device routing
    }

``amplitudes`` and ``phases`` must have equal, non-zero length (64 for the
simulator and 62 for the reference firmware; other CSI sources may yield a different
count depending on bandwidth -- calibrate the detector with whatever count
the hardware actually sends).  Extra fields are ignored so firmware can
add diagnostics (channel, MAC, sequence number) without breaking parsing.

No hardware is required to import this module: ``pyserial`` is only needed
if you open a real serial port by name, and it is imported lazily.
"""

from __future__ import annotations

import json
import logging
import socket
from typing import BinaryIO, Iterable, Iterator

from .simulator import CSIFrame

DEFAULT_UDP_PORT = 5500
MAX_DATAGRAM_BYTES = 65535


class FrameParseError(ValueError):
    """A datagram/line was not a valid CSI frame."""


def parse_frame(data: bytes | str | dict, source: str = "esp32") -> CSIFrame:
    """Parse and validate one JSON CSI frame (see module docstring)."""
    if isinstance(data, (bytes, bytearray)):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise FrameParseError(f"frame is not UTF-8: {exc}") from exc
    if isinstance(data, str):
        text = data.strip()
        if not text:
            raise FrameParseError("empty frame")
        try:
            data = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise FrameParseError(f"frame is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise FrameParseError(f"frame must be a JSON object, got {type(data).__name__}")

    missing = [k for k in ("timestamp", "amplitudes", "phases", "rssi") if k not in data]
    if missing:
        raise FrameParseError(f"frame missing field(s): {', '.join(missing)}")
    origin = data.get("source", source)
    if origin not in ("esp32", "simulated"):
        raise FrameParseError("expected source esp32 or simulated")
    try:
        frame = CSIFrame.from_dict(data, source=origin)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FrameParseError(f"invalid frame fields: {exc}") from exc
    return frame


def encode_frame(frame: CSIFrame) -> bytes:
    """Serialise a frame to the wire protocol (used by tests / replay)."""
    return json.dumps(frame.to_dict()).encode("utf-8")


class UDPReceiver:
    """Receives CSI frames as UDP datagrams (one JSON object each).

    Pass ``sock`` to inject a mock/fake socket in tests; otherwise a real
    UDP socket is bound to ``(host, port)``.
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = DEFAULT_UDP_PORT,
        sock: socket.socket | None = None,
    ) -> None:
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind((host, port))
        self._sock = sock
        self.host, self.port = host, port

    @property
    def address(self) -> tuple[str, int]:
        return self._sock.getsockname()

    def recv_one(self, timeout_s: float | None = None) -> CSIFrame:
        """Block for one frame; raises ``socket.timeout`` on timeout."""
        return self.recv_with_peer(timeout_s)[0]

    def recv_with_peer(self, timeout_s: float | None = None) -> tuple[CSIFrame, str]:
        """Return the sending address separately from self-reported metadata."""
        self._sock.settimeout(timeout_s)
        data, addr = self._sock.recvfrom(MAX_DATAGRAM_BYTES)
        return parse_frame(data), addr[0] if addr else ""

    def frames(self, timeout_s: float | None = None) -> Iterator[CSIFrame]:
        """Yield frames forever (or until the socket errors/times out)."""
        while True:
            yield self.recv_one(timeout_s=timeout_s)

    def monitoring_frames(self) -> Iterator[CSIFrame]:
        """Stay on the first stream format. A format change needs recalibration."""
        expected = None
        while True:
            try:
                frame, peer = self.recv_with_peer()
                signature = (frame.source, frame.n_subcarriers, frame.device_id, peer)
                if expected is None:
                    expected = signature
                elif signature != expected:
                    raise FrameParseError(f"expected {expected}, got {signature}")
            except FrameParseError as exc:
                logging.warning("Skipping incompatible CSI frame: %s", exc)
                continue
            yield frame

    def close(self) -> None:
        self._sock.close()

    def __enter__(self) -> "UDPReceiver":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class SerialReceiver:
    """Receives CSI frames as newline-delimited JSON over serial.

    Pass ``stream`` (any binary file-like object, or an iterable of
    bytes/str lines) to inject a mock in tests.  With ``port`` instead, a
    real serial port is opened via pyserial (``pip install pyserial``),
    imported lazily so this module works without it.
    """

    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 115200,
        stream: BinaryIO | Iterable[bytes | str] | None = None,
    ) -> None:
        if stream is None:
            if port is None:
                raise ValueError("SerialReceiver needs either port= or stream=")
            try:
                import serial  # pyserial, optional dependency
            except ImportError as exc:
                raise ImportError(
                    "pyserial is required for real serial ports: pip install pyserial"
                ) from exc
            stream = serial.Serial(port, baudrate, timeout=1.0)
        self._stream = stream if callable(getattr(stream, "readline", None)) else iter(stream)

    def frames(self) -> Iterator[CSIFrame]:
        """Yield frames, skipping blank lines; bad lines raise FrameParseError."""
        readline = getattr(self._stream, "readline", None)
        if callable(readline):
            while True:
                line = readline()
                if not line:
                    return
                if isinstance(line, (bytes, str)) and not line.strip():
                    continue
                yield parse_frame(line)
        else:
            for line in self._stream:  # type: ignore[union-attr]
                if isinstance(line, (bytes, str)) and not line.strip():
                    continue
                yield parse_frame(line)

    def recv_one(self) -> CSIFrame:
        return next(self.frames())

    def close(self) -> None:
        close = getattr(self._stream, "close", None)
        if callable(close):
            close()

    def __enter__(self) -> "SerialReceiver":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
