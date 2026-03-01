from __future__ import annotations

import unittest
from unittest import mock

from sentinel_dog.tts import LocalTTS


class LocalTTSTests(unittest.TestCase):
    @mock.patch("sentinel_dog.tts.subprocess.run")
    @mock.patch("sentinel_dog.tts.shutil.which")
    def test_local_tts_uses_system_command_when_available(
        self, mock_which: mock.Mock, mock_run: mock.Mock
    ) -> None:
        mock_which.side_effect = lambda name: "/usr/bin/espeak" if name == "espeak" else None
        mock_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")

        tts = LocalTTS()
        status = tts.speak("hello")

        self.assertEqual(status.provider, "local")
        self.assertFalse(status.fallback_used)
        self.assertEqual(status.audio_bytes, b"")
        self.assertTrue(mock_run.called)

    @mock.patch("builtins.print")
    @mock.patch("sentinel_dog.tts.shutil.which", return_value=None)
    def test_local_tts_prints_when_no_system_command(
        self, _mock_which: mock.Mock, mock_print: mock.Mock
    ) -> None:
        tts = LocalTTS()
        status = tts.speak("fallback text")

        self.assertEqual(status.provider, "local")
        self.assertFalse(status.fallback_used)
        mock_print.assert_called_once()


if __name__ == "__main__":
    unittest.main()

