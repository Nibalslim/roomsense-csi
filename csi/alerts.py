"""Optional alert notifications (Telegram / email) for detector events.

Disabled by default: with no configuration, :class:`AlertNotifier` sends
nothing and the rest of the system behaves exactly as before. Configure via
environment variables (see ``.env.example``) or a JSON file named by
``CSI_ALERT_CONFIG`` (see ``alerts.example.json``). Secrets belong in the
environment or in a local, gitignored config file -- never in the repo.

Honesty: the message text carries the data source. An alert raised on
simulated frames is labeled ``[SIMULATED]`` so a test run can never be
mistaken for a real intrusion.
"""
from __future__ import annotations

import json
import os
import smtplib
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path
from typing import Callable, Mapping

DEFAULT_ALERT_STATES = ("intrusion_alert", "device_anomaly")
DEFAULT_COOLDOWN_SECONDS = 300.0

Sender = Callable[[str, str], None]  # (subject, body) -> None; raises on failure


@dataclass(frozen=True)
class AlertConfig:
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""  # comma-separated recipients
    smtp_starttls: bool = True
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS
    states: tuple[str, ...] = DEFAULT_ALERT_STATES

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_from and self.smtp_to)

    @property
    def enabled(self) -> bool:
        return self.telegram_enabled or self.email_enabled

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AlertConfig":
        env = os.environ if env is None else env
        values: dict = {}
        config_path = env.get("CSI_ALERT_CONFIG", "").strip()
        if config_path:
            values.update(json.loads(Path(config_path).read_text(encoding="utf8")))
        # Environment wins over the file, so secrets can stay out of files.
        env_map = {
            "CSI_ALERT_TELEGRAM_BOT_TOKEN": "telegram_bot_token",
            "CSI_ALERT_TELEGRAM_CHAT_ID": "telegram_chat_id",
            "CSI_ALERT_SMTP_HOST": "smtp_host",
            "CSI_ALERT_SMTP_PORT": "smtp_port",
            "CSI_ALERT_SMTP_USERNAME": "smtp_username",
            "CSI_ALERT_SMTP_PASSWORD": "smtp_password",
            "CSI_ALERT_SMTP_FROM": "smtp_from",
            "CSI_ALERT_SMTP_TO": "smtp_to",
            "CSI_ALERT_SMTP_STARTTLS": "smtp_starttls",
            "CSI_ALERT_COOLDOWN_SECONDS": "cooldown_seconds",
            "CSI_ALERT_STATES": "states",
        }
        for env_name, field_name in env_map.items():
            if env.get(env_name, "").strip():
                values[field_name] = env[env_name].strip()
        if isinstance(values.get("states"), str):
            values["states"] = tuple(
                s.strip() for s in values["states"].split(",") if s.strip())
        elif isinstance(values.get("states"), list):
            values["states"] = tuple(values["states"])
        if "smtp_port" in values:
            values["smtp_port"] = int(values["smtp_port"])
        if "cooldown_seconds" in values:
            values["cooldown_seconds"] = float(values["cooldown_seconds"])
        if isinstance(values.get("smtp_starttls"), str):
            values["smtp_starttls"] = values["smtp_starttls"].lower() not in (
                "0", "false", "no", "off")
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in values.items() if k in known})


def _telegram_sender(config: AlertConfig) -> Sender:
    def send(subject: str, body: str) -> None:
        payload = json.dumps({
            "chat_id": config.telegram_chat_id,
            "text": f"{subject}\n\n{body}",
        }).encode("utf8")
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{config.telegram_bot_token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
    return send


def _email_sender(config: AlertConfig) -> Sender:
    def send(subject: str, body: str) -> None:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = config.smtp_from
        message["To"] = config.smtp_to
        message.set_content(body)
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=15) as smtp:
            if config.smtp_starttls:
                smtp.starttls()
            if config.smtp_username:
                smtp.login(config.smtp_username, config.smtp_password)
            smtp.send_message(message)
    return send


@dataclass
class AlertNotifier:
    """Rate-limited alert dispatcher. No config -> no notifications.

    Cooldown is per (device, state): a sensor stuck in ``intrusion_alert``
    re-notifies at most once per ``cooldown_seconds``, while a different
    room or a different alert state notifies immediately.
    """

    config: AlertConfig = field(default_factory=AlertConfig)
    senders: list[Sender] | None = None  # injectable for tests
    background: bool = True  # send off-thread so monitoring never blocks
    _last_sent: dict[tuple[str, str], float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        if self.senders is None:
            self.senders = []
            if self.config.telegram_enabled:
                self.senders.append(_telegram_sender(self.config))
            if self.config.email_enabled:
                self.senders.append(_email_sender(self.config))

    @property
    def enabled(self) -> bool:
        return bool(self.senders)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AlertNotifier":
        return cls(AlertConfig.from_env(env))

    def channels(self) -> list[str]:
        names = []
        if self.config.telegram_enabled:
            names.append("telegram")
        if self.config.email_enabled:
            names.append("email")
        return names

    def notify(self, state: str, *, device_id: str = "", device_name: str = "",
               room: str = "", source: str = "simulated",
               score: float | None = None, message: str = "",
               now: float | None = None) -> bool:
        """Send an alert for ``state`` if configured and outside cooldown.

        Returns True when a notification was dispatched (or queued).
        """
        if not self.enabled or state not in self.config.states:
            return False
        now = time.monotonic() if now is None else now
        key = (device_id or device_name or room or "default", state)
        with self._lock:
            last = self._last_sent.get(key)
            if last is not None and now - last < self.config.cooldown_seconds:
                return False
            self._last_sent[key] = now
        label = "[SIMULATED] " if source == "simulated" else ""
        where = " / ".join(p for p in (room, device_name, device_id) if p)
        subject = f"{label}CSI alert: {state}" + (f" in {room}" if room else "")
        lines = [
            f"{label}RoomSense CSI alert",
            f"State: {state}",
        ]
        if where:
            lines.append(f"Sensor: {where}")
        if score is not None:
            lines.append(f"Anomaly score: {score:.2f}")
        lines.append(f"Data source: {source}")
        if source == "simulated":
            lines.append("This alert came from simulated data, not a real room.")
        if message:
            lines.append(message)
        body = "\n".join(lines)
        if self.background:
            threading.Thread(target=self._dispatch, args=(subject, body),
                             daemon=True).start()
        else:
            self._dispatch(subject, body)
        return True

    def _dispatch(self, subject: str, body: str) -> None:
        for sender in self.senders or []:
            try:
                sender(subject, body)
            except Exception as err:  # never let alerting break monitoring
                print(f"alert delivery failed: {err}", flush=True)
