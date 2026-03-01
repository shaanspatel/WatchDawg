from __future__ import annotations

import unittest

from sentinel_dog.voice_detection import VoiceKeywordDetector


class VoiceDetectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.detector = VoiceKeywordDetector()

    def test_checkin_positive_response(self) -> None:
        result = self.detector.classify_checkin_response("I'm okay, don't call")
        self.assertIs(result, True)

    def test_checkin_negative_response(self) -> None:
        result = self.detector.classify_checkin_response("Not okay, please help")
        self.assertIs(result, False)

    def test_checkin_ambiguous_response(self) -> None:
        result = self.detector.classify_checkin_response("hello there")
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()

