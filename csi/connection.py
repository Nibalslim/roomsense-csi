"""Per-device connection state machine: is the board actually streaming?

Detection (``Sensor.state``) answers "what is happening in the room?";
connection state answers the prior question "is this device connected at
all, and how healthy is the stream?". The two are deliberately separate
axes so the dashboard and console can always show an explicit
not-connected / connecting / calibrating / live / degraded / disconnected
status instead of inferring it from detection labels.

Transitions (evaluated on every accepted frame and on every snapshot):

- ``not_connected``: configured device, no frame has ever arrived.
- ``connecting``: first frames are arriving but the stream is not yet
  stable (fewer than ``CONNECT_MIN_FRAMES`` accepted frames this session,
  or a reconnected board refilling its analysis window).
- ``calibrating``: stream is stable, empty-room baseline still being built.
- ``connected_live``: calibrated and frames arriving at a healthy rate.
- ``degraded``: was live, but frames are slow or intermittent (gap over
  ``DEGRADED_GAP_SECONDS`` or sustained inter-frame gaps over
  ``DEGRADED_GAP_MEDIAN``). Recovers to ``connected_live`` once the rate is healthy again
  (hysteresis, so the pill does not flap).
- ``disconnected``: was seen before, then silent for at least
  ``HEARTBEAT_TIMEOUT_SECONDS``. A later frame starts a reconnect
  (``connecting`` again; the baseline is kept).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

NOT_CONNECTED = "not_connected"
CONNECTING = "connecting"
CALIBRATING = "calibrating"
CONNECTED_LIVE = "connected_live"
DEGRADED = "degraded"
DISCONNECTED = "disconnected"

CONNECTION_STATES = (NOT_CONNECTED, CONNECTING, CALIBRATING,
                     CONNECTED_LIVE, DEGRADED, DISCONNECTED)

# Silence at least this long means the board is gone, not just slow.
HEARTBEAT_TIMEOUT_SECONDS = 5.0
# A live stream with a gap this long (but under the heartbeat timeout),
# or sustained inter-frame gaps over DEGRADED_GAP_MEDIAN (under ~2 fps),
# is degraded rather than live. Gap medians, not a trailing fps average:
# an old burst ageing out of an fps window would flap the state.
DEGRADED_GAP_SECONDS = 2.5
DEGRADED_GAP_MEDIAN = 0.5
# Recovery needs clearly healthy gaps again (hysteresis, no flapping).
RECOVER_GAP_MEDIAN = 0.2
RECOVER_GAP_SECONDS = 1.0
# Accepted frames in a session before the stream counts as stable.
CONNECT_MIN_FRAMES = 5
# Trailing window for the frames/second estimate.
FPS_WINDOW_SECONDS = 5.0


@dataclass
class ConnectionTracker:
    """Connection lifecycle for one device, driven by frame arrivals.

    All times are local arrival times (``time.monotonic()`` in the
    receiver, a fake clock in tests) — never board timestamps, which a
    misbehaving board could fake.
    """

    state: str = NOT_CONNECTED
    since: float | None = None
    ever_seen: bool = False
    last_frame_at: float | None = None
    session_started_at: float | None = None
    session_frames: int = 0
    reconnects: int = 0
    arrivals: deque[float] = field(default_factory=deque)

    def _set(self, state: str, now: float, since: float | None = None) -> bool:
        if state == self.state:
            if self.since is None:
                self.since = now
            return False
        self.state = state
        # Time-based transitions are backdated to when the threshold was
        # crossed, not when a snapshot happened to notice.
        self.since = now if since is None else since
        return True

    def start(self, now: float) -> None:
        """Anchor time-in-state for a device that has not connected yet."""
        if self.since is None:
            self.since = now

    def note_frame(self, now: float) -> bool:
        """Record an accepted frame. Returns True if the state changed."""
        changed = False
        if self.state in (NOT_CONNECTED, DISCONNECTED):
            if self.state == DISCONNECTED:
                self.reconnects += 1
            self.session_started_at = now
            self.session_frames = 0
            self.arrivals.clear()
            changed = self._set(CONNECTING, now)
        self.ever_seen = True
        self.last_frame_at = now
        self.session_frames += 1
        self.arrivals.append(now)
        self._prune(now)
        return changed

    def _prune(self, now: float) -> None:
        cutoff = now - max(FPS_WINDOW_SECONDS, HEARTBEAT_TIMEOUT_SECONDS)
        while self.arrivals and self.arrivals[0] <= cutoff:
            self.arrivals.popleft()

    def frames_per_second(self, now: float) -> float | None:
        """Trailing arrival rate, or None while it is too early to tell."""
        if self.session_started_at is None or self.last_frame_at is None:
            return None
        self._prune(now)
        recent = [t for t in self.arrivals if t > now - FPS_WINDOW_SECONDS]
        span = min(FPS_WINDOW_SECONDS, now - self.session_started_at)
        if span < 0.5:
            return None
        return round(len(recent) / span, 1)

    def evaluate(self, now: float, *, calibrated: bool,
                 window_ready: bool) -> bool:
        """Advance time/rate-based transitions. True if the state changed."""
        if not self.ever_seen or self.last_frame_at is None:
            return self._set(NOT_CONNECTED, now)
        age = now - self.last_frame_at
        if age >= HEARTBEAT_TIMEOUT_SECONDS:
            return self._set(DISCONNECTED, now,
                             since=self.last_frame_at + HEARTBEAT_TIMEOUT_SECONDS)
        if self.state == CONNECTING:
            if self.session_frames < CONNECT_MIN_FRAMES:
                return False
            if not calibrated:
                return self._set(CALIBRATING, now)
            if not window_ready:
                return False  # reconnected board refilling its window
            return self._set(self._live_or_degraded(age), now)
        if self.state == CALIBRATING:
            if calibrated and window_ready:
                return self._set(self._live_or_degraded(age), now)
            return False
        if self.state == CONNECTED_LIVE:
            if age > DEGRADED_GAP_SECONDS:
                return self._set(DEGRADED, now,
                                 since=self.last_frame_at + DEGRADED_GAP_SECONDS)
            if self._slow():
                return self._set(DEGRADED, now)
            return False
        if self.state == DEGRADED:
            if age <= RECOVER_GAP_SECONDS and self._healthy():
                return self._set(CONNECTED_LIVE, now)
            return False
        return False

    def _recent_gaps(self) -> list[float]:
        times = list(self.arrivals)[-6:]
        return [b - a for a, b in zip(times, times[1:])]

    def _slow(self) -> bool:
        gaps = self._recent_gaps()
        if len(gaps) < 3:
            return False
        return sorted(gaps)[len(gaps) // 2] > DEGRADED_GAP_MEDIAN

    def _healthy(self) -> bool:
        gaps = self._recent_gaps()
        return len(gaps) >= 3 and max(gaps) <= RECOVER_GAP_MEDIAN

    def _live_or_degraded(self, age: float) -> str:
        if age > DEGRADED_GAP_SECONDS or self._slow():
            return DEGRADED
        return CONNECTED_LIVE

    def describe(self, now: float) -> dict:
        """Snapshot fields for the dashboard / console."""
        self.start(now)
        return {
            "connection_state": self.state,
            "time_in_state_s": round(
                max(0.0, now - (now if self.since is None else self.since)), 1),
            "last_frame_age_s": (None if self.last_frame_at is None
                                 else round(max(0.0, now - self.last_frame_at), 1)),
            "frames_per_second": self.frames_per_second(now),
            "ever_connected": self.ever_seen,
            "reconnects": self.reconnects,
        }


def system_status(states: list[str]) -> dict:
    """Derive one overall status from per-device connection states."""
    counts = {state: states.count(state) for state in CONNECTION_STATES}
    total = len(states)
    live = counts[CONNECTED_LIVE]
    if total == 0 or counts[NOT_CONNECTED] == total:
        overall = NOT_CONNECTED
    elif live == total:
        overall = CONNECTED_LIVE
    elif counts[DISCONNECTED] == total:
        overall = DISCONNECTED
    elif live > 0:
        # Some devices streaming, others not (or degraded): say so plainly
        # via degraded + counts rather than claiming everything is live.
        overall = DEGRADED
    elif counts[DEGRADED] > 0:
        overall = DEGRADED
    elif counts[CALIBRATING] > 0:
        overall = CALIBRATING
    elif counts[CONNECTING] > 0:
        overall = CONNECTING
    elif counts[DISCONNECTED] > 0:
        overall = DISCONNECTED
    else:
        overall = NOT_CONNECTED
    return {"state": overall, "counts": counts, "live": live, "total": total}
