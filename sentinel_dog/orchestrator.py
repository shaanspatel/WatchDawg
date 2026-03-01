from __future__ import annotations

import time
from dataclasses import asdict
from typing import List, Optional
from uuid import uuid4

from sentinel_dog.config import SentinelConfig
from sentinel_dog.fall_detection import FallDetector
from sentinel_dog.logger import EventLogger
from sentinel_dog.models import Event, IncidentContext, PersonObservation
from sentinel_dog.robot import BaseGo2Adapter, MockGo2Adapter
from sentinel_dog.severity import SeverityClassifier
from sentinel_dog.sms import AlertService
from sentinel_dog.tts import BaseTTS, LocalTTS
from sentinel_dog.voice_detection import VoiceKeywordDetector


class SentinelOrchestrator:
    def __init__(
        self,
        config: SentinelConfig,
        tts: BaseTTS,
        robot: Optional[BaseGo2Adapter] = None,
        alert_service: Optional[AlertService] = None,
        fall_detector: Optional[FallDetector] = None,
        voice_detector: Optional[VoiceKeywordDetector] = None,
        classifier: Optional[SeverityClassifier] = None,
        logger: Optional[EventLogger] = None,
    ) -> None:
        self.config = config
        self.tts = tts
        self.robot = robot or MockGo2Adapter()
        self.alert_service = alert_service or AlertService(config)
        self.fall_detector = fall_detector or FallDetector(
            confirm_dwell_sec=config.fall_confirm_dwell_sec,
            flat_dwell_trigger_sec=config.fall_flat_dwell_trigger_sec,
        )
        self.voice_detector = voice_detector or VoiceKeywordDetector()
        self.classifier = classifier or SeverityClassifier()
        self.logger = logger or EventLogger()

        self.state = "IDLE"
        self.current_incident: Optional[IncidentContext] = None
        self.checkin_started_at: Optional[float] = None
        self.event_history: List[Event] = []
        self.last_tts_status: Optional[dict] = None

    def process_observation(self, obs: PersonObservation) -> List[Event]:
        events = []
        for event in self.fall_detector.process(obs):
            events.extend(self._handle_event(event, obs.timestamp))
        self._handle_timeout(obs.timestamp)
        return events

    def process_transcript(self, transcript: str, now_ts: Optional[float] = None) -> List[Event]:
        now = time.time() if now_ts is None else now_ts

        # During active check-in, treat transcript as resident response first.
        if (
            self.current_incident is not None
            and self.checkin_started_at is not None
            and self.current_incident.responded_ok is None
        ):
            response = self.voice_detector.classify_checkin_response(transcript)
            if response is not None:
                return self.report_checkin_response(response, now_ts=now)

        events = []
        for event in self.voice_detector.process_transcript(transcript):
            events.extend(self._handle_event(event, now))
        self._handle_timeout(now)
        return events

    def report_checkin_response(self, responded_ok: bool, now_ts: Optional[float] = None) -> List[Event]:
        now = time.time() if now_ts is None else now_ts
        if not self.current_incident:
            return []
        self._emit(
            Event(
                type="checkin_response",
                source="audio",
                severity="info" if responded_ok else "warning",
                payload={"responded_ok": responded_ok},
            )
        )
        self.current_incident.responded_ok = responded_ok
        if responded_ok:
            self.current_incident.recovered_quickly = True
        return self._finalize_incident(now)

    def set_manual_safe_stop(self, enabled: bool) -> Event:
        self.robot.set_manual_safe_stop(enabled)
        self.state = "SAFE_STOP" if enabled else "IDLE"
        event = Event(
            type="robot_status",
            source="system",
            severity="warning" if enabled else "info",
            payload={"state": self.state, "manual_safe_stop": enabled},
        )
        self._emit(event)
        return event

    def _handle_event(self, event: Event, now_ts: float) -> List[Event]:
        emitted: List[Event] = [self._emit(event)]

        if event.type == "fall_possible":
            emitted.append(
                self._speak("Possible fall detected. I am coming to help.")
            )
            self.state = "INCIDENT_DETECTED"
            return emitted

        if event.type in {"fall_confirmed", "voice_distress"}:
            self._upsert_incident(event, now_ts)
            emitted.extend(self._approach_and_check_in(now_ts))
            return emitted

        if event.type == "recovery_detected" and self.current_incident:
            self.current_incident.recovered_quickly = True
            if self.current_incident.responded_ok is None:
                self.current_incident.responded_ok = True
            emitted.extend(self._finalize_incident(now_ts))
            return emitted

        return emitted

    def _upsert_incident(self, event: Event, now_ts: float) -> None:
        if self.current_incident is None:
            self.current_incident = IncidentContext(
                incident_id=str(uuid4()),
                trigger_type=event.type,
                started_at=now_ts,
            )
        else:
            self.current_incident.repeated_triggers += 1

        if event.type == "fall_confirmed":
            self.current_incident.fall_confirmed = True
        if event.type == "voice_distress":
            self.current_incident.strong_distress = bool(
                event.payload.get("strong_distress", False)
            )

    def _approach_and_check_in(self, now_ts: float) -> List[Event]:
        emitted: List[Event] = []
        self.state = "APPROACHING"
        if not self.robot.approach_person(max_distance_m=self.config.max_approach_distance_m):
            self.state = "SAFE_STOP"
            emitted.append(
                self._emit(
                    Event(
                        type="robot_status",
                        source="system",
                        severity="warning",
                        payload={"state": self.state, "reason": "manual_safe_stop"},
                    )
                )
            )
            return emitted

        self.robot.stop_safe(distance_m=self.config.max_approach_distance_m)
        alarm_sec = max(0.0, self.config.post_approach_alarm_sec)
        if alarm_sec > 0:
            alarm_ok = self.robot.play_alarm(alarm_sec)
            emitted.append(
                self._emit(
                    Event(
                        type="alarm_played",
                        source="system",
                        severity="info",
                        payload={"duration_sec": alarm_sec, "ok": alarm_ok},
                    )
                )
            )

        if not self.config.checkin_enabled:
            self.state = "ALERTING"
            if self.config.alert_both_when_checkin_disabled:
                emitted.append(
                    self._speak("I am contacting caregiver and emergency contact now.")
                )
                emitted.extend(self._dispatch_immediate_dual_alert(now_ts))
            else:
                emitted.append(self._speak("I am contacting caregiver now."))
                emitted.extend(self._finalize_incident(now_ts))
            self._clear_incident()
            return emitted

        self.state = "CHECKING_IN"
        self.checkin_started_at = now_ts
        emitted.append(self._speak("Are you okay? Should I call for help?"))
        return emitted

    def _dispatch_immediate_dual_alert(self, now_ts: float) -> List[Event]:
        """Send alerts to both caregiver and emergency contact for mic-less demos."""
        if not self.current_incident:
            return []

        if self.current_incident.fall_confirmed:
            reason = "confirmed_fall_no_response"
        elif self.current_incident.strong_distress:
            reason = "strong_voice_distress"
        else:
            reason = "possible_incident_immediate_dual_alert"

        emitted: List[Event] = []
        for route in ("caregiver", "emergency_contact"):
            body = self._format_alert_message(reason, route)
            sent = self.alert_service.send_alert(
                route=route,
                body=body,
                incident_key=f"{reason}:{self.current_incident.incident_id}",
                now_ts=now_ts,
            )
            emitted.append(
                self._emit(
                    Event(
                        type="alert_sent",
                        source="system",
                        severity="serious",
                        payload={
                            "sent": sent,
                            "route": route,
                            "reason": reason,
                            "incident_id": self.current_incident.incident_id,
                            "error": self.alert_service.last_error or None,
                            "provider_meta": self.alert_service.last_provider_meta or None,
                        },
                    )
                )
            )
        return emitted

    def _handle_timeout(self, now_ts: float) -> None:
        if not self.current_incident or self.checkin_started_at is None:
            return
        if self.current_incident.responded_ok is not None:
            return
        if now_ts - self.checkin_started_at < self.config.serious_timeout_sec:
            return
        self.current_incident.no_response_timeout = True
        self._emit(
            Event(
                type="checkin_timeout",
                source="system",
                severity="serious",
                payload={"timeout_sec": self.config.serious_timeout_sec},
            )
        )
        self._finalize_incident(now_ts)

    def _finalize_incident(self, now_ts: float) -> List[Event]:
        if not self.current_incident:
            return []
        decision = self.classifier.classify(self.current_incident)
        emitted: List[Event] = []

        if decision.route == "none":
            emitted.append(
                self._emit(
                    Event(
                        type="alert_sent",
                        source="system",
                        severity="info",
                        payload={
                            "sent": False,
                            "route": "none",
                            "reason": decision.reason,
                            "incident_id": self.current_incident.incident_id,
                        },
                    )
                )
            )
            self._clear_incident()
            return emitted

        body = self._format_alert_message(decision.reason, decision.route)
        sent = self.alert_service.send_alert(
            route=decision.route,
            body=body,
            incident_key=decision.reason,
            now_ts=now_ts,
        )
        emitted.append(
            self._emit(
                Event(
                    type="alert_sent",
                    source="system",
                    severity=decision.severity,
                    payload={
                        "sent": sent,
                        "route": decision.route,
                        "reason": decision.reason,
                        "incident_id": self.current_incident.incident_id,
                        "error": self.alert_service.last_error or None,
                        "provider_meta": self.alert_service.last_provider_meta or None,
                    },
                )
            )
        )
        emitted.append(
            self._speak("I am contacting your caregiver or emergency contact now.")
        )
        self._clear_incident()
        return emitted

    def _format_alert_message(self, reason: str, route: str) -> str:
        ts = time.strftime("%Y-%m-%d %I:%M:%S %p", time.localtime())
        reason_map = {
            "confirmed_fall_no_response": "resident appears to have fallen and did not respond",
            "strong_voice_distress": "strong distress voice trigger",
            "repeated_distress_triggers": "repeated distress triggers",
            "checkin_timeout": "no response during safety check-in after a possible incident",
            "non_serious_incident": "possible non-serious incident",
            "possible_incident_immediate_dual_alert": "possible fall detected",
        }
        reason_text = reason_map.get(reason, reason.replace("_", " "))
        route_text = "emergency contact" if route == "emergency_contact" else "caregiver"
        return (
            "Sentinel Dog ALERT: "
            f"{reason_text}. "
            "Please check the resident immediately. "
            f"Dispatch route: {route_text}. "
            f"Time: {ts}."
        )

    def _clear_incident(self) -> None:
        self.current_incident = None
        self.checkin_started_at = None
        self.state = "IDLE"

    def _speak(self, text: str) -> Event:
        status = self.tts.speak(text)
        # Always surface spoken prompts in terminal for demos, even when using cloud TTS.
        if status.provider != "local":
            print(f"[TTS] {text}")

        audio_played = False
        spoken_via_robot_api = False
        if status.audio_bytes:
            audio_played = self.robot.play_audio(status.audio_bytes)
            if not audio_played:
                # If MP3 playback is unavailable on robot, try robot-native speech API.
                spoken_via_robot_api = self.robot.speak_text(text)
        else:
            # When cloud TTS is unavailable we can still ask robot runtime to speak text.
            spoken_via_robot_api = self.robot.speak_text(text)

        if not audio_played and not spoken_via_robot_api and status.provider != "local":
            # Last fallback: local system TTS (or text-only print if unavailable).
            fallback = LocalTTS().speak(text)
            status.fallback_used = True
            if not status.error:
                status.error = "audio_playback_unavailable"
            status.provider = fallback.provider
            status.audio_bytes = b""

        self.last_tts_status = {
            "provider": status.provider,
            "latency_ms": status.latency_ms,
            "fallback_used": status.fallback_used,
            "error": status.error,
            "text": text,
            "audio_played": audio_played,
            "spoken_via_robot_api": spoken_via_robot_api,
        }
        event = Event(
            type="tts_status",
            source="system",
            severity="info",
            payload=self.last_tts_status,
        )
        return self._emit(event)

    def _emit(self, event: Event) -> Event:
        self.event_history.append(event)
        self.logger.log(event)
        return event

    def debug_snapshot(self) -> dict:
        return {
            "state": self.state,
            "manual_safe_stop": self.robot.status.manual_safe_stop,
            "robot_backend": self.robot.__class__.__name__,
            "pending_incident": asdict(self.current_incident)
            if self.current_incident
            else None,
            "events": len(self.event_history),
            "sent_messages": len(self.alert_service.sent_messages),
            "alert_last_error": self.alert_service.last_error,
            "alert_last_provider_meta": self.alert_service.last_provider_meta,
            "last_tts_status": self.last_tts_status,
            "robot_action_log": self.robot.action_log[-20:],
        }
