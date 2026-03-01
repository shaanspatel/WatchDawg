from __future__ import annotations

import argparse
import json
import time

from sentinel_dog.config import load_config
from sentinel_dog.live import run_live_session
from sentinel_dog.models import PersonObservation
from sentinel_dog.orchestrator import SentinelOrchestrator
from sentinel_dog.robot import build_robot_adapter
from sentinel_dog.tts import build_tts


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sentinel Dog MVP runner")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument(
        "--scenario",
        default="live",
        choices=["live", "fall_no_response", "fall_recovery", "voice_chest_pain"],
        help="Run live mode or a scripted demo scenario",
    )
    parser.add_argument("--camera-index", type=int, default=None, help="Camera index for live mode")
    parser.add_argument(
        "--camera-pipeline",
        default=None,
        help="Optional OpenCV GStreamer pipeline for live mode",
    )
    parser.add_argument("--show-preview", action="store_true", help="Show camera preview window in live mode")
    parser.add_argument("--no-mic", action="store_true", help="Disable ROS microphone transcript listener in live mode")
    parser.add_argument("--max-seconds", type=float, default=None, help="Optional max live runtime in seconds")
    parser.add_argument(
        "--test-alert",
        choices=["none", "caregiver", "emergency", "both"],
        default="none",
        help="Send a Twilio/mock alert test and exit",
    )
    return parser


def run_scenario(orchestrator: SentinelOrchestrator, scenario: str) -> None:
    print(
        f"[SCENARIO] Running scripted scenario '{scenario}' "
        "(synthetic inputs, not live camera/mic)."
    )
    start = time.time()

    if scenario == "fall_no_response":
        feed_fall_sequence(orchestrator, start, confirm_wait=True)
        # Trigger timeout
        orchestrator.process_observation(
            PersonObservation(
                timestamp=start + 50,
                height=40,
                width=70,
                centroid_y=240,
                motion=0.01,
            )
        )
        return

    if scenario == "fall_recovery":
        feed_fall_sequence(orchestrator, start, confirm_wait=False)
        orchestrator.process_transcript("help", now_ts=start + 2)
        orchestrator.report_checkin_response(True, now_ts=start + 6)
        return

    if scenario == "voice_chest_pain":
        orchestrator.process_transcript("Emergency, chest pain, I need help", now_ts=start + 1)
        orchestrator.process_observation(
            PersonObservation(
                timestamp=start + 20,
                height=42,
                width=72,
                centroid_y=245,
                motion=0.0,
            )
        )


def feed_fall_sequence(
    orchestrator: SentinelOrchestrator, start: float, confirm_wait: bool
) -> None:
    # Standing
    orchestrator.process_observation(
        PersonObservation(
            timestamp=start + 0,
            height=120,
            width=45,
            centroid_y=120,
            motion=0.45,
        )
    )
    # Sudden transition to prone
    orchestrator.process_observation(
        PersonObservation(
            timestamp=start + 1,
            height=55,
            width=80,
            centroid_y=230,
            motion=0.12,
        )
    )
    if confirm_wait:
        # Dwell long enough to confirm
        orchestrator.process_observation(
            PersonObservation(
                timestamp=start + 32,
                height=48,
                width=82,
                centroid_y=235,
                motion=0.01,
            )
        )
    else:
        # Recovery posture
        orchestrator.process_observation(
            PersonObservation(
                timestamp=start + 4,
                height=110,
                width=50,
                centroid_y=140,
                motion=0.6,
            )
        )


def main() -> None:
    args = build_arg_parser().parse_args()
    config = load_config(args.config)
    tts = build_tts(config)
    robot = build_robot_adapter(config)
    orchestrator = SentinelOrchestrator(config=config, tts=tts, robot=robot)

    if args.test_alert != "none":
        now = time.time()
        routes = (
            ["caregiver", "emergency_contact"]
            if args.test_alert == "both"
            else [("caregiver" if args.test_alert == "caregiver" else "emergency_contact")]
        )
        for route in routes:
            route_label = "caregiver" if route == "caregiver" else "emergency contact"
            body = (
                "Sentinel Dog TEST ALERT: Possible fall detected. "
                f"Please check on the resident now. "
                f"Dispatch route: {route_label}. "
                f"Time: {time.strftime('%Y-%m-%d %I:%M:%S %p', time.localtime(now))}."
            )
            sent = orchestrator.alert_service.send_alert(
                route=route,
                body=body,
                incident_key="manual_test",
                now_ts=now,
            )
            print(
                f"[TEST_ALERT] route={route} sent={sent} "
                f"error={orchestrator.alert_service.last_error} "
                f"meta={orchestrator.alert_service.last_provider_meta}"
            )
        print(json.dumps(orchestrator.debug_snapshot(), indent=2))
        return

    if args.scenario == "live":
        try:
            run_live_session(
                orchestrator,
                config,
                camera_index=args.camera_index,
                camera_pipeline=args.camera_pipeline,
                show_preview=args.show_preview,
                enable_mic=not args.no_mic,
                max_runtime_sec=args.max_seconds,
            )
        except RuntimeError as exc:
            print(f"[LIVE][ERROR] {exc}")
    else:
        run_scenario(orchestrator, args.scenario)

    print(json.dumps(orchestrator.debug_snapshot(), indent=2))


if __name__ == "__main__":
    main()
