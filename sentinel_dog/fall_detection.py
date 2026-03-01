from __future__ import annotations

from collections import deque
from typing import Deque, List, Optional

from sentinel_dog.models import Event, PersonObservation


class FallDetector:
    """Simple fall detector using box geometry and dwell confirmation."""

    def __init__(
        self,
        confirm_dwell_sec: int = 30,
        flat_dwell_trigger_sec: float = 2.0,
        drop_ratio_threshold: float = 0.35,
        transition_window_sec: float = 2.0,
        min_motion_for_recovery: float = 0.2,
    ) -> None:
        self.confirm_dwell_sec = confirm_dwell_sec
        self.flat_dwell_trigger_sec = flat_dwell_trigger_sec
        self.drop_ratio_threshold = drop_ratio_threshold
        self.transition_window_sec = transition_window_sec
        self.min_motion_for_recovery = min_motion_for_recovery

        self.history: Deque[PersonObservation] = deque(maxlen=300)
        self.possible_fall_at: Optional[float] = None
        self.flat_since: Optional[float] = None
        self.confirmed_sent = False

    def process(self, obs: PersonObservation) -> List[Event]:
        self.history.append(obs)
        events: List[Event] = []

        if self.possible_fall_at is None:
            if self._is_fall_transition(obs):
                self.possible_fall_at = obs.timestamp
                self.flat_since = None
                self.confirmed_sent = False
                events.append(
                    Event(
                        type="fall_possible",
                        source="vision",
                        severity="warning",
                        payload={
                            "height": obs.height,
                            "width": obs.width,
                            "centroid_y": obs.centroid_y,
                        },
                    )
                )
            elif self._is_flat(obs) and obs.motion < self.min_motion_for_recovery:
                # Live demos often miss the exact transition frame. If a person stays
                # prone with low motion for a short dwell, raise a possible-fall signal.
                if self.flat_since is None:
                    self.flat_since = obs.timestamp
                elif obs.timestamp - self.flat_since >= self.flat_dwell_trigger_sec:
                    self.possible_fall_at = self.flat_since
                    self.confirmed_sent = False
                    events.append(
                        Event(
                            type="fall_possible",
                            source="vision",
                            severity="warning",
                            payload={
                                "height": obs.height,
                                "width": obs.width,
                                "centroid_y": obs.centroid_y,
                                "trigger": "flat_dwell",
                                "dwell_sec": round(obs.timestamp - self.flat_since, 2),
                            },
                        )
                    )
            else:
                self.flat_since = None
            return events

        # Recovery before confirmation: cancel incident candidate.
        if self._is_recovery(obs):
            events.append(
                Event(
                    type="recovery_detected",
                    source="vision",
                    severity="info",
                    payload={"reason": "person_recovered_posture"},
                )
            )
            self.possible_fall_at = None
            self.flat_since = None
            self.confirmed_sent = False
            return events

        if (
            not self.confirmed_sent
            and obs.timestamp - self.possible_fall_at >= self.confirm_dwell_sec
            and self._is_flat(obs)
            and obs.motion < self.min_motion_for_recovery
        ):
            self.confirmed_sent = True
            events.append(
                Event(
                    type="fall_confirmed",
                    source="vision",
                    severity="serious",
                    payload={
                        "dwell_sec": self.confirm_dwell_sec,
                        "trigger": "flat_dwell" if self.flat_since is not None else "transition",
                    },
                )
            )

        return events

    def _is_fall_transition(self, current: PersonObservation) -> bool:
        if not self._is_flat(current):
            return False
        for candidate in reversed(self.history):
            if current.timestamp - candidate.timestamp > self.transition_window_sec:
                break
            if not self._is_portrait(candidate):
                continue
            if candidate.height <= 0:
                continue
            drop_ratio = (candidate.height - current.height) / candidate.height
            if drop_ratio < self.drop_ratio_threshold:
                continue
            if current.centroid_y <= candidate.centroid_y:
                continue
            return True
        return False

    def _is_portrait(self, obs: PersonObservation) -> bool:
        return obs.height > obs.width

    def _is_flat(self, obs: PersonObservation) -> bool:
        return obs.width >= obs.height

    def _is_recovery(self, obs: PersonObservation) -> bool:
        return self._is_portrait(obs) and obs.motion >= self.min_motion_for_recovery
