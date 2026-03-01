from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from sentinel_dog.models import Event


class EventLogger:
    def __init__(self, path: str = "logs/incidents.jsonl") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event: Event) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(event)) + "\n")

