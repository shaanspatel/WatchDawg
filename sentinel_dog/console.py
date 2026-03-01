from __future__ import annotations

import argparse
import json
import time

from sentinel_dog.config import load_config
from sentinel_dog.models import PersonObservation
from sentinel_dog.orchestrator import SentinelOrchestrator
from sentinel_dog.robot import build_robot_adapter
from sentinel_dog.tts import build_tts


HELP_TEXT = """Commands:
  help
  status
  safe on|off
  resp yes|no
  say <transcript text>
  obs <height> <width> <centroid_y> <motion> [timestamp]
  quit
"""


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Interactive Sentinel Dog operator console")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    return parser


def _snapshot(orchestrator: SentinelOrchestrator) -> None:
    print(json.dumps(orchestrator.debug_snapshot(), indent=2))


def main() -> None:
    args = build_arg_parser().parse_args()
    config = load_config(args.config)
    orchestrator = SentinelOrchestrator(
        config=config,
        tts=build_tts(config),
        robot=build_robot_adapter(config),
    )

    print("Sentinel Dog Console")
    print(HELP_TEXT)

    while True:
        try:
            line = input("sentinel> ").strip()
        except EOFError:
            print()
            break

        if not line:
            continue

        parts = line.split()
        cmd = parts[0].lower()

        if cmd in {"quit", "exit"}:
            break
        if cmd == "help":
            print(HELP_TEXT)
            continue
        if cmd == "status":
            _snapshot(orchestrator)
            continue
        if cmd == "safe" and len(parts) == 2:
            enabled = parts[1].lower() in {"on", "true", "1", "yes"}
            orchestrator.set_manual_safe_stop(enabled)
            _snapshot(orchestrator)
            continue
        if cmd == "resp" and len(parts) == 2:
            val = parts[1].lower()
            if val not in {"yes", "no"}:
                print("resp expects yes|no")
                continue
            orchestrator.report_checkin_response(responded_ok=(val == "yes"))
            _snapshot(orchestrator)
            continue
        if cmd == "say":
            transcript = line[len("say") :].strip()
            orchestrator.process_transcript(transcript)
            _snapshot(orchestrator)
            continue
        if cmd == "obs":
            if len(parts) not in {5, 6}:
                print("obs expects: obs <height> <width> <centroid_y> <motion> [timestamp]")
                continue
            try:
                height = float(parts[1])
                width = float(parts[2])
                centroid_y = float(parts[3])
                motion = float(parts[4])
                ts = float(parts[5]) if len(parts) == 6 else time.time()
            except ValueError:
                print("obs expects numeric values")
                continue
            orchestrator.process_observation(
                PersonObservation(
                    timestamp=ts,
                    height=height,
                    width=width,
                    centroid_y=centroid_y,
                    motion=motion,
                )
            )
            _snapshot(orchestrator)
            continue

        print("Unknown command. Type `help`.")


if __name__ == "__main__":
    main()

