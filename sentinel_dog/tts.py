from __future__ import annotations

import json
import shutil
import subprocess
import time
from typing import Optional
from urllib import error, request

from sentinel_dog.config import SentinelConfig
from sentinel_dog.models import TTSStatus


class BaseTTS:
    def speak(self, text: str) -> TTSStatus:  # pragma: no cover - interface
        raise NotImplementedError


class LocalTTS(BaseTTS):
    def __init__(self) -> None:
        self._candidates = [
            ["spd-say", "--wait"],
            ["espeak-ng"],
            ["espeak"],
        ]

    def speak(self, text: str) -> TTSStatus:
        # Always print so demo operators can see spoken prompts in terminal.
        print(f"[LOCAL_TTS] {text}")

        # Try local system TTS first for audible fallback on robot.
        for base_cmd in self._candidates:
            if not shutil.which(base_cmd[0]):
                continue
            try:
                proc = subprocess.run(
                    base_cmd + [text],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if proc.returncode == 0:
                    return TTSStatus(
                        provider="local",
                        latency_ms=0,
                        fallback_used=False,
                        audio_bytes=b"",
                    )
            except (OSError, subprocess.TimeoutExpired):
                continue

        # Last-resort text-only fallback.
        return TTSStatus(provider="local", latency_ms=0, fallback_used=False, audio_bytes=b"")


class ElevenLabsTTS(BaseTTS):
    def __init__(
        self,
        api_key: str,
        voice_id: str,
        latency_threshold_ms: int = 3500,
        local_fallback: Optional[BaseTTS] = None,
    ) -> None:
        self.api_key = api_key
        self.voice_id = voice_id
        self.latency_threshold_ms = latency_threshold_ms
        self.local_fallback = local_fallback or LocalTTS()

    def speak(self, text: str) -> TTSStatus:
        start = time.perf_counter()
        if not self.api_key or not self.voice_id:
            fallback = self.local_fallback.speak(text)
            fallback.fallback_used = True
            fallback.error = "missing_elevenlabs_credentials"
            return fallback

        endpoint = f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}"
        payload = json.dumps(
            {
                "text": text,
                "model_id": "eleven_flash_v2_5",
                "voice_settings": {"stability": 0.35, "similarity_boost": 0.7},
            }
        ).encode("utf-8")
        req = request.Request(endpoint, data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "audio/mpeg")
        req.add_header("xi-api-key", self.api_key)

        try:
            with request.urlopen(req, timeout=6) as resp:
                audio = resp.read()
        except (error.URLError, TimeoutError, OSError) as exc:
            fallback = self.local_fallback.speak(text)
            fallback.fallback_used = True
            fallback.error = f"elevenlabs_error:{exc.__class__.__name__}"
            return fallback

        latency_ms = int((time.perf_counter() - start) * 1000)
        if latency_ms > self.latency_threshold_ms:
            fallback = self.local_fallback.speak(text)
            fallback.fallback_used = True
            fallback.error = "elevenlabs_latency_threshold_exceeded"
            return fallback
        return TTSStatus(
            provider="elevenlabs",
            latency_ms=latency_ms,
            fallback_used=False,
            audio_bytes=audio,
        )


def build_tts(config: SentinelConfig) -> BaseTTS:
    if config.tts_provider == "local":
        return LocalTTS()
    return ElevenLabsTTS(
        api_key=config.elevenlabs_api_key,
        voice_id=config.elevenlabs_voice_id,
        latency_threshold_ms=config.tts_latency_threshold_ms,
    )
