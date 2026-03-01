import time
import unittest

from sentinel_dog.config import SentinelConfig
from sentinel_dog.models import PersonObservation
from sentinel_dog.orchestrator import SentinelOrchestrator
from sentinel_dog.sms import AlertService, MockSmsSender
from sentinel_dog.tts import ElevenLabsTTS


class OrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = SentinelConfig(
            caregiver_phone="+15550001111",
            emergency_contact_phone="+15550002222",
            serious_timeout_sec=5,
            fall_confirm_dwell_sec=5,
            cooldown_sec=90,
            tts_provider="elevenlabs",
            elevenlabs_api_key="",  # Force fallback path for tests.
            elevenlabs_voice_id="",
        )
        sender = MockSmsSender(log_path="logs/test_sms.log")
        self.alert_service = AlertService(config=self.config, sender=sender)
        self.tts = ElevenLabsTTS(api_key="", voice_id="", latency_threshold_ms=1000)
        self.orchestrator = SentinelOrchestrator(
            config=self.config,
            tts=self.tts,
            alert_service=self.alert_service,
        )

    def test_confirmed_fall_no_response_routes_emergency(self) -> None:
        start = time.time()
        self.orchestrator.process_observation(
            PersonObservation(start, 120, 45, 120, 0.5)
        )
        self.orchestrator.process_observation(
            PersonObservation(start + 1, 55, 80, 230, 0.1)
        )
        self.orchestrator.process_observation(
            PersonObservation(start + 7, 52, 83, 234, 0.01)
        )
        # Timeout check
        self.orchestrator.process_observation(
            PersonObservation(start + 13, 51, 83, 235, 0.01)
        )
        self.assertTrue(self.alert_service.sent_messages)
        msg = self.alert_service.sent_messages[-1]
        self.assertEqual(msg.route, "emergency_contact")

    def test_fall_with_positive_response_is_suppressed(self) -> None:
        start = time.time()
        self.orchestrator.process_observation(
            PersonObservation(start, 120, 45, 120, 0.5)
        )
        self.orchestrator.process_observation(
            PersonObservation(start + 1, 57, 79, 228, 0.1)
        )
        self.orchestrator.process_observation(
            PersonObservation(start + 2, 112, 50, 130, 0.65)
        )
        self.orchestrator.report_checkin_response(True, now_ts=start + 3)
        # No messages should be sent on recovered + explicit positive response.
        self.assertEqual(len(self.alert_service.sent_messages), 0)

    def test_voice_chest_pain_routes_emergency(self) -> None:
        self.orchestrator.process_transcript("Emergency, chest pain, help", now_ts=time.time())
        self.orchestrator.process_observation(
            PersonObservation(time.time() + 10, 110, 50, 140, 0.0)
        )
        self.assertTrue(self.alert_service.sent_messages)
        self.assertEqual(self.alert_service.sent_messages[-1].route, "emergency_contact")

    def test_tts_fallback_event_is_emitted(self) -> None:
        self.orchestrator.process_transcript("help", now_ts=time.time())
        tts_events = [e for e in self.orchestrator.event_history if e.type == "tts_status"]
        self.assertTrue(tts_events)
        self.assertTrue(tts_events[-1].payload["fallback_used"])

    def test_cooldown_debounces_duplicate_alerts(self) -> None:
        now = time.time()
        sent_1 = self.alert_service.send_alert(
            route="emergency_contact",
            body="test",
            incident_key="confirmed_fall_no_response",
            now_ts=now,
        )
        sent_2 = self.alert_service.send_alert(
            route="emergency_contact",
            body="test",
            incident_key="confirmed_fall_no_response",
            now_ts=now + 10,
        )
        self.assertTrue(sent_1)
        self.assertFalse(sent_2)

    def test_manual_safe_stop_blocks_approach(self) -> None:
        self.orchestrator.set_manual_safe_stop(True)
        self.orchestrator.process_transcript("help", now_ts=time.time())
        self.assertEqual(self.orchestrator.state, "SAFE_STOP")

    def test_checkin_transcript_positive_suppresses_alert(self) -> None:
        start = time.time()
        self.orchestrator.process_transcript("help", now_ts=start)
        self.orchestrator.process_transcript("I am okay, dont call", now_ts=start + 1)
        self.assertEqual(len(self.alert_service.sent_messages), 0)
        self.assertEqual(self.orchestrator.state, "IDLE")
        self.assertTrue(
            any(e.type == "checkin_response" for e in self.orchestrator.event_history)
        )

    def test_checkin_transcript_negative_routes_caregiver(self) -> None:
        start = time.time()
        self.orchestrator.process_transcript("help", now_ts=start)
        self.orchestrator.process_transcript("I am not okay, please help", now_ts=start + 1)
        self.assertTrue(self.alert_service.sent_messages)
        self.assertEqual(self.alert_service.sent_messages[-1].route, "caregiver")

    def test_checkin_disabled_sends_both_routes_immediately(self) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+15550001111",
            emergency_contact_phone="+15550002222",
            checkin_enabled=False,
            post_approach_alarm_sec=0.0,
            tts_provider="local",
            fall_confirm_dwell_sec=4,
        )
        sender = MockSmsSender(log_path="logs/test_sms.log")
        service = AlertService(config=cfg, sender=sender)
        orch = SentinelOrchestrator(
            config=cfg,
            tts=self.tts,
            alert_service=service,
        )

        start = time.time()
        orch.process_observation(PersonObservation(start, 120, 45, 120, 0.5))
        orch.process_observation(PersonObservation(start + 1, 55, 82, 230, 0.1))
        orch.process_observation(PersonObservation(start + 7, 50, 80, 235, 0.01))

        routes = [m.route for m in service.sent_messages]
        self.assertIn("caregiver", routes)
        self.assertIn("emergency_contact", routes)
        self.assertEqual(orch.state, "IDLE")


if __name__ == "__main__":
    unittest.main()
