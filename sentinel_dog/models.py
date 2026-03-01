from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from uuid import uuid4


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class Event:
    type: str
    source: str
    severity: str = "info"
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=utc_now_iso)
    event_id: str = field(default_factory=lambda: str(uuid4()))


@dataclass
class PersonObservation:
    timestamp: float
    height: float
    width: float
    centroid_y: float
    motion: float


@dataclass
class IncidentContext:
    incident_id: str
    trigger_type: str
    started_at: float
    fall_confirmed: bool = False
    strong_distress: bool = False
    repeated_triggers: int = 1
    responded_ok: Optional[bool] = None
    no_response_timeout: bool = False
    recovered_quickly: bool = False


@dataclass
class TTSStatus:
    provider: str
    latency_ms: int
    fallback_used: bool
    audio_bytes: bytes = b""
    error: Optional[str] = None

