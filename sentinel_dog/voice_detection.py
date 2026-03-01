from __future__ import annotations

from typing import Dict, List, Set

from sentinel_dog.models import Event


class VoiceKeywordDetector:
    """Offline-friendly keyword matcher over transcript text."""

    STRONG_TERMS: Set[str] = {
        "emergency",
        "chest pain",
        "heart attack",
        "heart",
        "cant breathe",
        "can't breathe",
    }
    DISTRESS_TERMS: Set[str] = {
        "help",
        "i fell",
        "fallen",
        "need help",
        "please help",
    } | STRONG_TERMS
    CHECKIN_POSITIVE_TERMS: Set[str] = {
        "i am okay",
        "i'm okay",
        "im okay",
        "i am fine",
        "i'm fine",
        "im fine",
        "no help needed",
        "dont call",
        "don't call",
        "i am alright",
        "i'm alright",
        "im alright",
    }
    CHECKIN_NEGATIVE_TERMS: Set[str] = {
        "not okay",
        "call for help",
        "call emergency",
        "need help",
        "please help",
        "help me",
        "emergency",
        "chest pain",
        "cant breathe",
        "can't breathe",
    }

    def process_transcript(self, transcript: str) -> List[Event]:
        text = transcript.lower().strip()
        if not text:
            return []

        matched = [term for term in self.DISTRESS_TERMS if term in text]
        if not matched:
            return []

        strong = any(term in text for term in self.STRONG_TERMS)
        payload: Dict[str, object] = {
            "matched_terms": sorted(matched),
            "strong_distress": strong,
            "transcript": transcript,
        }
        return [
            Event(
                type="voice_distress",
                source="audio",
                severity="serious" if strong else "warning",
                payload=payload,
            )
        ]

    def classify_checkin_response(self, transcript: str) -> bool | None:
        """Classify transcript while in CHECKING_IN phase.

        Returns:
            True if resident indicates they are okay.
            False if resident asks for help / sounds distressed.
            None if transcript is ambiguous.
        """
        text = transcript.lower().strip()
        if not text:
            return None

        if any(term in text for term in self.CHECKIN_NEGATIVE_TERMS):
            return False
        if any(term in text for term in self.CHECKIN_POSITIVE_TERMS):
            return True
        return None
