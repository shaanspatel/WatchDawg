from __future__ import annotations

import unittest

from sentinel_dog.live import extract_transcript_text, parse_topic_list


class _Msg:
    def __init__(self, parameter: str = "", data: str = "", binary: list[int] | None = None) -> None:
        self.parameter = parameter
        self.data = data
        self.binary = binary or []


class LiveHelpersTests(unittest.TestCase):
    def test_parse_topic_list(self) -> None:
        topics = parse_topic_list(" /a ,/b,, /c ")
        self.assertEqual(topics, ["/a", "/b", "/c"])

    def test_extract_transcript_from_json_parameter(self) -> None:
        msg = _Msg(parameter='{"text":"please help"}')
        self.assertEqual(extract_transcript_text(msg), "please help")

    def test_extract_transcript_from_plain_data(self) -> None:
        msg = _Msg(data="I am not okay")
        self.assertEqual(extract_transcript_text(msg), "I am not okay")

    def test_extract_transcript_from_binary(self) -> None:
        msg = _Msg(binary=list("help me".encode("utf-8")))
        self.assertEqual(extract_transcript_text(msg), "help me")

    def test_extract_transcript_ignores_empty(self) -> None:
        msg = _Msg(parameter="", data="", binary=[])
        self.assertIsNone(extract_transcript_text(msg))


if __name__ == "__main__":
    unittest.main()

