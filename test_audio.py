#!/usr/bin/env python3
"""
Diagnostic script to find which ALSA device routes to the Go2 speaker.

Run this ON THE ROBOT:
    python3 test_audio.py

It generates a loud test tone (WAV) with pure Python and plays it through
every available ALSA device, pausing between each so you can listen.
When you hear the tone, note the device name and set it in config.yaml:
    alsa_device: "plughw:1,20"   # or whichever worked
"""
from __future__ import annotations

import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave


def generate_test_wav(path: str, freq: float = 880, duration: float = 2.0,
                      sample_rate: int = 16000) -> None:
    n = int(sample_rate * duration)
    with wave.open(path, "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n):
            t = i / sample_rate
            envelope = min(1.0, i / (sample_rate * 0.01)) * min(1.0, (n - i) / (sample_rate * 0.01))
            sample = int(32767 * 0.9 * envelope * math.sin(2 * math.pi * freq * t))
            frames.extend(struct.pack("<h", max(-32768, min(32767, sample))))
        f.writeframes(bytes(frames))


def get_alsa_devices() -> list[str]:
    devices: list[str] = []
    try:
        r = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                m = re.match(r"^card (\d+):.*device (\d+):", line)
                if m:
                    devices.append(f"plughw:{m.group(1)},{m.group(2)}")
    except Exception:
        pass
    for fallback in ("default", "pulse", "sysdefault"):
        if fallback not in devices:
            devices.append(fallback)
    return devices


def try_play(wav_path: str, device: str) -> tuple[bool, str]:
    try:
        r = subprocess.run(
            ["aplay", "-D", device, wav_path],
            capture_output=True, text=True, timeout=10,
        )
        return r.returncode == 0, (r.stderr or "").strip()[:200]
    except Exception as exc:
        return False, str(exc)[:200]


def main() -> None:
    print("=" * 60)
    print("  Unitree Go2 Audio Output Diagnostic")
    print("=" * 60)

    # TTS engines
    print("\n[1] Checking available TTS engines...")
    for name in ("espeak-ng", "espeak", "pico2wave", "flite", "festival", "spd-say"):
        path = shutil.which(name)
        print(f"  {'FOUND' if path else 'not found':>10}: {name}" + (f" -> {path}" if path else ""))

    # PulseAudio
    print("\n[2] PulseAudio status...")
    try:
        r = subprocess.run(["pactl", "info"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                if any(k in line for k in ("Server Name", "Default Sink", "Default Source")):
                    print(f"  {line.strip()}")
        r2 = subprocess.run(["pactl", "list", "sinks", "short"], capture_output=True, text=True, timeout=5)
        if r2.returncode == 0 and r2.stdout.strip():
            print("  Sinks:")
            for line in r2.stdout.strip().splitlines():
                print(f"    {line.strip()}")
        else:
            print("  (no sinks)")
    except Exception as exc:
        print(f"  PulseAudio not available: {exc}")

    # ALSA devices
    print("\n[3] ALSA playback devices...")
    devices = get_alsa_devices()
    ape_first: list[str] = []
    rest: list[str] = []
    for d in devices:
        if d.startswith("plughw:1,2") or d in ("default", "pulse", "sysdefault"):
            ape_first.append(d)
        else:
            rest.append(d)
    ordered = ape_first + rest
    for d in ordered:
        print(f"  {d}")

    # Generate WAV
    wav_path = os.path.join(tempfile.gettempdir(), "sentinel_test_tone.wav")
    generate_test_wav(wav_path)
    print(f"\n[4] Generated test tone: {wav_path}")

    print("\n[5] Playing test tone on each device...")
    print("    LISTEN for a ~2 second beep after each device name.")
    print("    (Non-interactive mode: will try all devices with pauses.)\n")

    working: list[str] = []
    for device in ordered:
        print(f"  >>> Testing: {device} ...", end=" ", flush=True)
        ok, err = try_play(wav_path, device)
        if ok:
            print("aplay OK (returned 0)")
            working.append(device)
        else:
            reason = err.split("\n")[0] if err else "unknown"
            print(f"FAILED ({reason})")
        time.sleep(0.5)

    # Also try paplay
    if shutil.which("paplay"):
        print(f"\n  >>> Testing: paplay (PulseAudio) ...", end=" ", flush=True)
        try:
            r = subprocess.run(["paplay", wav_path], capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                print("paplay OK (returned 0)")
                working.append("__paplay__")
            else:
                print(f"FAILED ({(r.stderr or '').strip()[:100]})")
        except Exception as exc:
            print(f"FAILED ({exc})")

    # Also try speaker-test on APE ADSP front-end devices
    if shutil.which("speaker-test"):
        for dev in ("plughw:1,20", "plughw:1,21"):
            print(f"\n  >>> Testing speaker-test on {dev} ...", end=" ", flush=True)
            try:
                r = subprocess.run(
                    ["speaker-test", "-D", dev, "-t", "sine", "-f", "880", "-l", "1"],
                    capture_output=True, text=True, timeout=8,
                )
                print(f"exit={r.returncode}")
            except Exception as exc:
                print(f"FAILED ({exc})")

    # Summary
    print("\n" + "=" * 60)
    if working:
        print("  Devices where aplay returned success:")
        for d in working:
            print(f"    {d}")
        print(f"\n  If you HEARD a tone from any of these, add to config.yaml:")
        print(f'    alsa_device: "{working[0]}"')
    else:
        print("  No ALSA devices accepted playback.")
        print("  The Go2 speaker may only be accessible through firmware APIs.")

    try:
        os.unlink(wav_path)
    except OSError:
        pass


if __name__ == "__main__":
    main()
