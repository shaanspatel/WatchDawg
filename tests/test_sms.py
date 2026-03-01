from __future__ import annotations

import unittest
from unittest import mock

from sentinel_dog.config import SentinelConfig
from sentinel_dog.sms import AlertService, BaseSmsSender


class _FailingSender(BaseSmsSender):
    def send(self, to: str, body: str) -> dict:
        raise RuntimeError("network down")


class _SuccessSender(BaseSmsSender):
    def send(self, to: str, body: str) -> dict:
        return {"provider": "twilio", "sid": "SM123", "status": "queued"}


class SmsServiceTests(unittest.TestCase):
    def test_send_alert_handles_sender_exceptions(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+15550001111", emergency_contact_phone="+15550002222")
        service = AlertService(config=cfg, sender=_FailingSender())
        sent = service.send_alert(
            route="caregiver",
            body="test",
            incident_key="x",
            now_ts=1.0,
        )
        self.assertFalse(sent)
        self.assertIn("RuntimeError", service.last_error)

    def test_send_alert_missing_destination(self) -> None:
        cfg = SentinelConfig(caregiver_phone="", emergency_contact_phone="")
        service = AlertService(config=cfg, sender=_FailingSender())
        sent = service.send_alert(
            route="caregiver",
            body="test",
            incident_key="x",
            now_ts=1.0,
        )
        self.assertFalse(sent)
        self.assertEqual(service.last_error, "missing_destination_phone")

    def test_phone_normalization_to_e164(self) -> None:
        cfg = SentinelConfig(caregiver_phone="6502452437", emergency_contact_phone="16502452437")
        service = AlertService(config=cfg, sender=_SuccessSender())
        self.assertEqual(service.route_to_phone("caregiver"), "+16502452437")
        self.assertEqual(service.route_to_phone("emergency_contact"), "+16502452437")

    def test_send_alert_captures_provider_meta(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+15550001111", emergency_contact_phone="+15550002222")
        service = AlertService(config=cfg, sender=_SuccessSender())
        sent = service.send_alert(
            route="caregiver",
            body="test",
            incident_key="x",
            now_ts=1.0,
        )
        self.assertTrue(sent)
        self.assertEqual(service.last_provider_meta.get("sid"), "SM123")
        self.assertEqual(service.sent_messages[-1].provider_meta.get("status"), "queued")

    @mock.patch("sentinel_dog.sms.request.urlopen")
    def test_send_alert_falls_back_to_relay(self, mock_urlopen: mock.Mock) -> None:
        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return b'{"ok": true, "meta": {"sid": "SMREL", "status": "queued"}}'

        mock_urlopen.return_value = _Resp()
        cfg = SentinelConfig(
            caregiver_phone="+15550001111",
            emergency_contact_phone="+15550002222",
            sms_relay_url="http://127.0.0.1:8787/alert",
        )
        service = AlertService(config=cfg, sender=_FailingSender())
        sent = service.send_alert(
            route="caregiver",
            body="test",
            incident_key="x",
            now_ts=1.0,
        )
        self.assertTrue(sent)
        self.assertEqual(service.last_provider_meta.get("provider"), "relay")
        self.assertEqual(service.last_provider_meta.get("sid"), "SMREL")


if __name__ == "__main__":
    unittest.main()
