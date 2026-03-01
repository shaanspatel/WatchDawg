import unittest

from sentinel_dog.fall_detection import FallDetector
from sentinel_dog.models import PersonObservation


class FallDetectionTests(unittest.TestCase):
    def test_fall_transition_and_confirmation(self) -> None:
        detector = FallDetector(confirm_dwell_sec=30)
        events = []
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=0,
                    height=120,
                    width=45,
                    centroid_y=120,
                    motion=0.5,
                )
            )
        )
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=1,
                    height=55,
                    width=82,
                    centroid_y=230,
                    motion=0.1,
                )
            )
        )
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=32,
                    height=50,
                    width=80,
                    centroid_y=235,
                    motion=0.01,
                )
            )
        )

        event_types = [e.type for e in events]
        self.assertIn("fall_possible", event_types)
        self.assertIn("fall_confirmed", event_types)

    def test_recovery_cancels_before_confirmation(self) -> None:
        detector = FallDetector(confirm_dwell_sec=30)
        events = []
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=0,
                    height=120,
                    width=45,
                    centroid_y=120,
                    motion=0.5,
                )
            )
        )
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=1,
                    height=58,
                    width=80,
                    centroid_y=228,
                    motion=0.1,
                )
            )
        )
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=3,
                    height=114,
                    width=50,
                    centroid_y=132,
                    motion=0.7,
                )
            )
        )

        event_types = [e.type for e in events]
        self.assertIn("fall_possible", event_types)
        self.assertIn("recovery_detected", event_types)
        self.assertNotIn("fall_confirmed", event_types)

    def test_flat_dwell_fallback_triggers_without_transition(self) -> None:
        detector = FallDetector(confirm_dwell_sec=4, flat_dwell_trigger_sec=2.0)
        events = []
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=0,
                    height=52,
                    width=84,
                    centroid_y=230,
                    motion=0.01,
                )
            )
        )
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=2.1,
                    height=50,
                    width=82,
                    centroid_y=232,
                    motion=0.01,
                )
            )
        )
        events.extend(
            detector.process(
                PersonObservation(
                    timestamp=6.5,
                    height=49,
                    width=81,
                    centroid_y=233,
                    motion=0.01,
                )
            )
        )

        event_types = [e.type for e in events]
        self.assertIn("fall_possible", event_types)
        self.assertIn("fall_confirmed", event_types)


if __name__ == "__main__":
    unittest.main()
