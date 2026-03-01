from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sentinel_dog.models import IncidentContext

Severity = Literal["serious", "warning", "suppressed"]
Route = Literal["emergency_contact", "caregiver", "none"]


@dataclass
class SeverityDecision:
    severity: Severity
    route: Route
    reason: str


class SeverityClassifier:
    """Rule-based incident classifier for caregiver vs emergency routing."""

    def classify(self, ctx: IncidentContext) -> SeverityDecision:
        if ctx.recovered_quickly and ctx.responded_ok is True and not ctx.strong_distress:
            return SeverityDecision(
                severity="suppressed",
                route="none",
                reason="quick_recovery_and_positive_response",
            )

        if ctx.strong_distress:
            return SeverityDecision(
                severity="serious",
                route="emergency_contact",
                reason="strong_voice_distress",
            )

        if ctx.fall_confirmed and ctx.no_response_timeout:
            return SeverityDecision(
                severity="serious",
                route="emergency_contact",
                reason="confirmed_fall_no_response",
            )

        if ctx.repeated_triggers >= 2:
            return SeverityDecision(
                severity="serious",
                route="emergency_contact",
                reason="repeated_distress_triggers",
            )

        if ctx.no_response_timeout:
            return SeverityDecision(
                severity="serious",
                route="emergency_contact",
                reason="checkin_timeout",
            )

        return SeverityDecision(
            severity="warning",
            route="caregiver",
            reason="non_serious_incident",
        )

