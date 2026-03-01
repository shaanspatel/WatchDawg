from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict


@dataclass
class SentinelConfig:
    caregiver_phone: str
    emergency_contact_phone: str
    serious_timeout_sec: int = 15
    checkin_enabled: bool = True
    alert_both_when_checkin_disabled: bool = True
    post_approach_alarm_sec: float = 0.0
    fall_confirm_dwell_sec: int = 30
    fall_flat_dwell_trigger_sec: float = 2.0
    max_approach_distance_m: float = 1.3
    cooldown_sec: int = 90
    tts_provider: str = "elevenlabs"
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    tts_latency_threshold_ms: int = 3500
    privacy_mode: str = "strict_edge"
    amd_benchmark_enabled: bool = False
    sms_provider: str = "mock"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_phone: str = ""
    twilio_messaging_service_sid: str = ""
    sms_relay_url: str = ""
    sms_relay_timeout_sec: float = 5.0
    sms_relay_shared_secret: str = ""
    sms_relay_preferred: bool = False
    robot_backend: str = "mock"  # mock | ros2
    ros_setup_script: str = "/opt/ros/humble/setup.bash"
    ros_ws_setup_script: str = "~/go2_robot_ws/install/setup.bash"
    robot_service_timeout_sec: int = 8
    approach_linear_speed_mps: float = 0.15
    approach_duration_sec: float = 2.0
    go2_speed_level: int = 1
    go2_enable_continuous_gait: bool = True
    ros2_control_api: str = "auto"  # auto | services | sport_api
    approach_max_retries: int = 2
    approach_settle_sec: float = 0.8
    ros2_pub_warmup_sec: float = 1.5
    alsa_device: str = ""
    speech_relay_host: str = ""
    speech_relay_port: int = 9999
    audioreceiver_tts_fallback_enabled: bool = False
    live_camera_index: int = 0
    live_camera_pipeline: str = ""
    live_camera_auto_scan: bool = True
    live_camera_scan_max_index: int = 8
    live_camera_width: int = 640
    live_camera_height: int = 480
    live_detection_fps: float = 5.0
    live_show_preview: bool = False
    live_enable_mic: bool = True
    live_transcript_topics: str = "/api/vui/response,/api/vui/request"
    live_max_runtime_sec: float = 0.0

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "SentinelConfig":
        return cls(
            caregiver_phone=str(raw.get("caregiver_phone", "")),
            emergency_contact_phone=str(raw.get("emergency_contact_phone", "")),
            serious_timeout_sec=int(raw.get("serious_timeout_sec", 15)),
            checkin_enabled=bool(raw.get("checkin_enabled", True)),
            alert_both_when_checkin_disabled=bool(
                raw.get("alert_both_when_checkin_disabled", True)
            ),
            post_approach_alarm_sec=float(raw.get("post_approach_alarm_sec", 0.0)),
            fall_confirm_dwell_sec=int(raw.get("fall_confirm_dwell_sec", 30)),
            fall_flat_dwell_trigger_sec=float(raw.get("fall_flat_dwell_trigger_sec", 2.0)),
            max_approach_distance_m=float(raw.get("max_approach_distance_m", 1.3)),
            cooldown_sec=int(raw.get("cooldown_sec", 90)),
            tts_provider=str(raw.get("tts_provider", "elevenlabs")),
            elevenlabs_api_key=str(raw.get("elevenlabs_api_key", "")),
            elevenlabs_voice_id=str(raw.get("elevenlabs_voice_id", "")),
            tts_latency_threshold_ms=int(raw.get("tts_latency_threshold_ms", 3500)),
            privacy_mode=str(raw.get("privacy_mode", "strict_edge")),
            amd_benchmark_enabled=bool(raw.get("amd_benchmark_enabled", False)),
            sms_provider=str(raw.get("sms_provider", "mock")),
            twilio_account_sid=str(raw.get("twilio_account_sid", "")),
            twilio_auth_token=str(raw.get("twilio_auth_token", "")),
            twilio_from_phone=str(raw.get("twilio_from_phone", "")),
            twilio_messaging_service_sid=str(
                raw.get("twilio_messaging_service_sid", "")
            ),
            sms_relay_url=str(raw.get("sms_relay_url", "")),
            sms_relay_timeout_sec=float(raw.get("sms_relay_timeout_sec", 5.0)),
            sms_relay_shared_secret=str(raw.get("sms_relay_shared_secret", "")),
            sms_relay_preferred=bool(raw.get("sms_relay_preferred", False)),
            robot_backend=str(raw.get("robot_backend", "mock")),
            ros_setup_script=str(
                raw.get("ros_setup_script", "/opt/ros/humble/setup.bash")
            ),
            ros_ws_setup_script=str(
                raw.get("ros_ws_setup_script", "~/go2_robot_ws/install/setup.bash")
            ),
            robot_service_timeout_sec=int(raw.get("robot_service_timeout_sec", 8)),
            approach_linear_speed_mps=float(raw.get("approach_linear_speed_mps", 0.15)),
            approach_duration_sec=float(raw.get("approach_duration_sec", 2.0)),
            go2_speed_level=int(raw.get("go2_speed_level", 1)),
            go2_enable_continuous_gait=bool(
                raw.get("go2_enable_continuous_gait", True)
            ),
            ros2_control_api=str(raw.get("ros2_control_api", "auto")),
            approach_max_retries=int(raw.get("approach_max_retries", 2)),
            approach_settle_sec=float(raw.get("approach_settle_sec", 2.0)),
            ros2_pub_warmup_sec=float(raw.get("ros2_pub_warmup_sec", 1.5)),
            alsa_device=str(raw.get("alsa_device", "")),
            speech_relay_host=str(raw.get("speech_relay_host", "")),
            speech_relay_port=int(raw.get("speech_relay_port", 9999)),
            audioreceiver_tts_fallback_enabled=bool(
                raw.get("audioreceiver_tts_fallback_enabled", False)
            ),
            live_camera_index=int(raw.get("live_camera_index", 0)),
            live_camera_pipeline=str(raw.get("live_camera_pipeline", "")),
            live_camera_auto_scan=bool(raw.get("live_camera_auto_scan", True)),
            live_camera_scan_max_index=int(raw.get("live_camera_scan_max_index", 8)),
            live_camera_width=int(raw.get("live_camera_width", 640)),
            live_camera_height=int(raw.get("live_camera_height", 480)),
            live_detection_fps=float(raw.get("live_detection_fps", 5.0)),
            live_show_preview=bool(raw.get("live_show_preview", False)),
            live_enable_mic=bool(raw.get("live_enable_mic", True)),
            live_transcript_topics=str(
                raw.get("live_transcript_topics", "/api/vui/response,/api/vui/request")
            ),
            live_max_runtime_sec=float(raw.get("live_max_runtime_sec", 0.0)),
        )


def load_config(path: str | Path) -> SentinelConfig:
    try:
        import yaml  # type: ignore
    except ModuleNotFoundError as exc:  # pragma: no cover - guarded by runtime environment
        raise ModuleNotFoundError(
            "PyYAML is required to load config.yaml. Install with: pip install -r requirements.txt"
        ) from exc

    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ValueError("Config root must be a mapping")
    return SentinelConfig.from_dict(raw)
