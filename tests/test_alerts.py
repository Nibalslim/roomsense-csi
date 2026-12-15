"""Alert notifications: disabled by default, rate-limited, mocked senders.

No test here sends a real Telegram message or email.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from csi.alerts import AlertConfig, AlertNotifier, _email_sender, _telegram_sender
from csi.rooms import Device, RoomMonitor


def collecting_notifier(**config_kwargs):
    sent = []
    config = AlertConfig(telegram_bot_token="test-token",
                         telegram_chat_id="123", **config_kwargs)
    notifier = AlertNotifier(config, senders=[lambda s, b: sent.append((s, b))],
                             background=False)
    return notifier, sent


class TestAlertConfig(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertFalse(AlertConfig().enabled)
        self.assertFalse(AlertNotifier().enabled)
        self.assertFalse(AlertNotifier.from_env({}).enabled)

    def test_partial_config_stays_disabled(self):
        self.assertFalse(AlertConfig(telegram_bot_token="x").enabled)
        self.assertFalse(AlertConfig(smtp_host="h", smtp_from="a@b").enabled)

    def test_env_config(self):
        config = AlertConfig.from_env({
            "CSI_ALERT_TELEGRAM_BOT_TOKEN": "tok",
            "CSI_ALERT_TELEGRAM_CHAT_ID": "42",
            "CSI_ALERT_COOLDOWN_SECONDS": "60",
            "CSI_ALERT_STATES": "intrusion_alert",
        })
        self.assertTrue(config.telegram_enabled)
        self.assertEqual(config.cooldown_seconds, 60.0)
        self.assertEqual(config.states, ("intrusion_alert",))

    def test_json_file_config_env_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alerts.json"
            path.write_text(json.dumps({
                "telegram_bot_token": "file-token",
                "telegram_chat_id": "7",
                "cooldown_seconds": 10,
            }))
            config = AlertConfig.from_env({
                "CSI_ALERT_CONFIG": str(path),
                "CSI_ALERT_TELEGRAM_BOT_TOKEN": "env-token",
            })
        self.assertEqual(config.telegram_bot_token, "env-token")
        self.assertEqual(config.telegram_chat_id, "7")
        self.assertEqual(config.cooldown_seconds, 10.0)


class TestAlertNotifier(unittest.TestCase):
    def test_no_config_sends_nothing(self):
        self.assertFalse(AlertNotifier().notify("intrusion_alert"))

    def test_intrusion_and_device_anomaly_notify_others_do_not(self):
        notifier, sent = collecting_notifier()
        self.assertTrue(notifier.notify("intrusion_alert", room="Hallway"))
        self.assertTrue(notifier.notify("device_anomaly", room="Office"))
        self.assertFalse(notifier.notify("movement", room="Office"))
        self.assertFalse(notifier.notify("empty", room="Office"))
        self.assertEqual(len(sent), 2)

    def test_simulated_source_is_labeled(self):
        notifier, sent = collecting_notifier()
        notifier.notify("intrusion_alert", room="Hallway", source="simulated")
        subject, body = sent[0]
        self.assertIn("[SIMULATED]", subject)
        self.assertIn("simulated data, not a real room", body)

    def test_esp32_source_not_labeled_simulated(self):
        notifier, sent = collecting_notifier()
        notifier.notify("intrusion_alert", room="Hallway", source="esp32")
        self.assertNotIn("[SIMULATED]", sent[0][0])

    def test_cooldown_per_device_and_state(self):
        notifier, sent = collecting_notifier(cooldown_seconds=300)
        self.assertTrue(notifier.notify("intrusion_alert", device_id="CSI-01", now=0))
        self.assertFalse(notifier.notify("intrusion_alert", device_id="CSI-01", now=60))
        # Different device or different state is not suppressed.
        self.assertTrue(notifier.notify("intrusion_alert", device_id="CSI-02", now=60))
        self.assertTrue(notifier.notify("device_anomaly", device_id="CSI-01", now=60))
        # After the cooldown the same device/state notifies again.
        self.assertTrue(notifier.notify("intrusion_alert", device_id="CSI-01", now=301))
        self.assertEqual(len(sent), 4)

    def test_sender_failure_does_not_raise(self):
        def boom(subject, body):
            raise OSError("network down")
        notifier = AlertNotifier(
            AlertConfig(telegram_bot_token="t", telegram_chat_id="1"),
            senders=[boom], background=False)
        self.assertTrue(notifier.notify("intrusion_alert"))


class TestSendersMocked(unittest.TestCase):
    def test_telegram_payload(self):
        config = AlertConfig(telegram_bot_token="tok", telegram_chat_id="99")
        with mock.patch("csi.alerts.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = b"{}"
            _telegram_sender(config)("Subject", "Body")
        request = urlopen.call_args[0][0]
        self.assertIn("api.telegram.org/bottok/sendMessage", request.full_url)
        payload = json.loads(request.data)
        self.assertEqual(payload["chat_id"], "99")
        self.assertIn("Subject", payload["text"])

    def test_email_sender(self):
        config = AlertConfig(smtp_host="smtp.example.com", smtp_port=587,
                             smtp_username="u", smtp_password="p",
                             smtp_from="from@example.com",
                             smtp_to="to@example.com")
        with mock.patch("csi.alerts.smtplib.SMTP") as smtp_cls:
            smtp = smtp_cls.return_value.__enter__.return_value
            _email_sender(config)("Subject", "Body")
        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("u", "p")
        message = smtp.send_message.call_args[0][0]
        self.assertEqual(message["Subject"], "Subject")
        self.assertEqual(message["To"], "to@example.com")


class TestRoomMonitorWiring(unittest.TestCase):
    def test_on_event_callback_receives_state_changes(self):
        events = []
        monitor = RoomMonitor([Device("CSI-01", "Sofa", "Living room")],
                              source="simulated", on_event=events.append)
        monitor._record(monitor.sensors["CSI-01"], now=1.0)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["room"], "Living room")
        self.assertEqual(events[0]["source"], "simulated")


if __name__ == "__main__":
    unittest.main()
