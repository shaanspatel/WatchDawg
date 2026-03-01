#!/usr/bin/env python3
"""
Laptop-side speech relay for Sentinel Dog.

Run this on the LAPTOP (which has a working speaker):
    python3 speech_relay.py

The robot sends text over UDP. This script receives it and plays
alert tones (or real TTS speech if gTTS is installed) through the
laptop speaker.

Install gTTS for real speech (optional):
    pip install gTTS
"""
from __future__ import annotations

import math
import os
import site
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import wave

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".deps"))
sys.path.insert(0, site.getusersitepackages())

PORT = 9999
TRY_GTTS = True


def generate_alert_wav(text: str) -> str:
    lower = text.lower()
    if "fall" in lower or "coming" in lower:
        tones = [(523, 0.25), (659, 0.25), (784, 0.4)]
    elif "okay" in lower or "help" in lower:
        tones = [(440, 0.35), (523, 0.35)]
    elif "contact" in lower or "caregiver" in lower:
        tones = [(659, 0.2), (0, 0.1), (659, 0.2), (0, 0.1), (784, 0.3)]
    else:
        tones = [(880, 0.5)]

    sample_rate = 44100
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    with wave.open(path, "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for freq, dur in tones:
            n = int(sample_rate * dur)
            for i in range(n):
                t = i / sample_rate
                ramp_in = min(1.0, i / max(1, sample_rate * 0.005))
                ramp_out = min(1.0, (n - i) / max(1, sample_rate * 0.005))
                env = ramp_in * ramp_out
                if freq > 0:
                    sample = int(32767 * 0.85 * env * math.sin(2 * math.pi * freq * t))
                else:
                    sample = 0
                frames.extend(struct.pack("<h", max(-32768, min(32767, sample))))
        wf.writeframes(bytes(frames))
    return path


def generate_gtts_mp3(text: str) -> str | None:
    if not TRY_GTTS:
        return None
    try:
        from gtts import gTTS  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        tts = gTTS(text=text, lang="en", slow=False)
        tts.save(path)
        return path
    except Exception as exc:
        print(f"  gTTS error: {exc}")
        return None


def play_file(path: str) -> bool:
    is_mp3 = path.lower().endswith(".mp3")
    if is_mp3:
        players = [
            ["gst-play-1.0", path],
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path],
            ["mpv", "--no-video", "--really-quiet", path],
            ["mpg123", "-q", path],
        ]
    else:
        players = [
            ["paplay", path],
            ["aplay", path],
            ["gst-play-1.0", path],
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path],
        ]
    for cmd in players:
        if not shutil.which(cmd[0]):
            continue
        try:
            proc = subprocess.run(cmd, check=False, capture_output=True, timeout=15)
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False


def main() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", PORT))
    print(f"=== Sentinel Dog Speech Relay ===")
    print(f"Listening on UDP port {PORT}")
    print(f"gTTS available: ", end="")
    try:
        import gtts  # type: ignore[import-untyped]  # noqa: F401
        print("yes (real speech)")
    except ImportError:
        print("no (will use alert tones — run 'pip install gTTS' for speech)")
    print()

    while True:
        data, addr = sock.recvfrom(4096)
        text = data.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        print(f"[SPEECH from {addr[0]}] {text}")

        mp3 = generate_gtts_mp3(text)
        if mp3:
            ok = play_file(mp3)
            try:
                os.unlink(mp3)
            except OSError:
                pass
            if ok:
                print("  -> played via gTTS")
                continue

        wav = generate_alert_wav(text)
        ok = play_file(wav)
        try:
            os.unlink(wav)
        except OSError:
            pass
        print(f"  -> {'played alert tone' if ok else 'FAILED to play'}")


if __name__ == "__main__":
    main()
