from __future__ import annotations

import math
import os
import re
import shlex
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import wave
from dataclasses import dataclass
from typing import List

from sentinel_dog.config import SentinelConfig


@dataclass
class RobotStatus:
    mode: str = "IDLE"
    manual_safe_stop: bool = False


class BaseGo2Adapter:
    def __init__(self) -> None:
        self.status = RobotStatus()
        self.action_log: List[str] = []

    def set_manual_safe_stop(self, enabled: bool) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def approach_person(self, max_distance_m: float) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def stop_safe(self, distance_m: float) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def play_audio(self, audio_bytes: bytes) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def speak_text(self, text: str) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def play_alarm(self, duration_sec: float) -> bool:  # pragma: no cover - interface
        raise NotImplementedError


class MockGo2Adapter(BaseGo2Adapter):
    """Fallback adapter for local development without robot hardware."""

    def __init__(self) -> None:
        super().__init__()

    def set_manual_safe_stop(self, enabled: bool) -> None:
        self.status.manual_safe_stop = enabled
        self.action_log.append(f"manual_safe_stop={enabled}")

    def approach_person(self, max_distance_m: float) -> bool:
        if self.status.manual_safe_stop:
            self.action_log.append("approach_blocked_manual_safe_stop")
            return False
        self.status.mode = "APPROACHING"
        self.action_log.append(f"approach_person max_distance={max_distance_m}")
        return True

    def stop_safe(self, distance_m: float) -> None:
        self.status.mode = "CHECKING_IN"
        self.action_log.append(f"stop_safe distance={distance_m}")

    def play_audio(self, audio_bytes: bytes) -> bool:
        self.action_log.append(f"play_audio bytes={len(audio_bytes)}")
        return bool(audio_bytes)

    def speak_text(self, text: str) -> bool:
        self.action_log.append(f"speak_text chars={len(text)}")
        return False

    def play_alarm(self, duration_sec: float) -> bool:
        self.action_log.append(f"play_alarm duration_sec={duration_sec:.2f}")
        return True


class Ros2Go2Adapter(BaseGo2Adapter):
    """ROS2-backed adapter that sends Go2 commands through ros2 CLI."""

    def __init__(self, config: SentinelConfig) -> None:
        super().__init__()
        self.config = config
        self.ros_setup_script = os.path.expanduser(config.ros_setup_script)
        self.ros_ws_setup_script = os.path.expanduser(config.ros_ws_setup_script)
        self.speed_mps = config.approach_linear_speed_mps
        self.approach_duration_sec = config.approach_duration_sec
        self.service_timeout_sec = config.robot_service_timeout_sec
        self.control_api = (config.ros2_control_api or "auto").strip().lower()
        # Avoid reusing low request IDs across separate runs; some robot apps appear
        # to behave inconsistently when IDs repeat quickly.
        self._request_id = int(time.time() * 1000) % 1_000_000
        self._alsa_device: str | None = config.alsa_device.strip() or None
        self._alsa_probed = bool(config.alsa_device.strip())
        self._tts_bin: str | None = None
        self._tts_probed = False

    def set_manual_safe_stop(self, enabled: bool) -> None:
        self.status.manual_safe_stop = enabled
        self.action_log.append(f"manual_safe_stop={enabled}")
        if enabled:
            self.stop_safe(distance_m=self.config.max_approach_distance_m)

    def approach_person(self, max_distance_m: float) -> bool:
        if self.status.manual_safe_stop:
            self.action_log.append("approach_blocked_manual_safe_stop")
            return False

        self.status.mode = "APPROACHING"
        mode = self._resolve_control_mode()
        if mode == "services":
            ok = self._approach_services(max_distance_m, mode)
            if ok:
                return True
            # In auto mode, service discovery can be positive while calls are not usable.
            # Fall back to sport_api path instead of failing hard.
            if self.control_api == "auto":
                self.action_log.append("approach_mode_fallback services->sport_api")
                return self._approach_sport_api(max_distance_m, "sport_api")
            return False
        return self._approach_sport_api(max_distance_m, mode)

    def _approach_services(self, max_distance_m: float, mode: str) -> bool:
        preflight_ok = self._preflight_services()
        if not preflight_ok:
            return False
        planned_duration_sec = self._planned_approach_duration(max_distance_m)
        stream_duration_sec = planned_duration_sec
        self.action_log.append(
            "approach_plan "
            f"mode={mode} speed_mps={self.speed_mps} "
            f"duration_sec={planned_duration_sec:.2f} max_distance={max_distance_m}"
        )
        move_cmd = self._timed_stream_publish_cmd(
            topic="/cmd_vel",
            msg_type="geometry_msgs/msg/Twist",
            payload=(
                "{linear: "
                f"{{x: {self.speed_mps}, y: 0.0, z: 0.0}}, "
                "angular: {x: 0.0, y: 0.0, z: 0.0}}"
            ),
            duration_sec=stream_duration_sec,
            hz=20,
        )
        self.action_log.append(
            f"approach_stream duration_sec={stream_duration_sec:.2f} hz=20 mode={mode}"
        )
        ok, output = self._run_ros_cmd(
            move_cmd,
            timeout_sec=max(stream_duration_sec + 8.0, 10.0),
        )
        self.action_log.append(
            f"approach_move ok={ok} mode={mode} max_distance={max_distance_m}"
        )
        if not ok:
            self.action_log.append(f"approach_move_error={output.strip()[:1200]}")
            return False
        return True

    def _approach_sport_api(self, max_distance_m: float, mode: str) -> bool:
        max_attempts = max(1, self.config.approach_max_retries)

        for attempt in range(1, max_attempts + 1):
            self.action_log.append(f"approach_attempt={attempt}/{max_attempts}")

            if attempt > 1:
                self._preflight_sport_api()

            planned_duration_sec = self._planned_approach_duration(max_distance_m)
            stream_duration_sec = planned_duration_sec + 1.0
            self.action_log.append(
                "approach_plan "
                f"mode={mode} speed_mps={self.speed_mps} "
                f"duration_sec={planned_duration_sec:.2f} max_distance={max_distance_m}"
            )

            move_cmd = self._sport_move_cmd(
                speed_mps=self.speed_mps,
                duration_sec=stream_duration_sec,
                hz=20,
            )
            self.action_log.append(
                f"approach_stream duration_sec={stream_duration_sec:.2f} hz=20 mode={mode}"
            )
            ok, output = self._run_ros_cmd(
                move_cmd,
                timeout_sec=max(stream_duration_sec + 10.0, 15.0),
            )

            verified = self._verify_motion_output(ok, output)
            self.action_log.append(
                f"approach_move ok={ok} verified={verified} mode={mode} "
                f"max_distance={max_distance_m}"
            )
            if not ok:
                self.action_log.append(f"approach_move_error={output.strip()[:1200]}")

            if verified:
                return True

            if attempt < max_attempts:
                self.action_log.append("approach_retry_backoff_sec=1.5")
                time.sleep(1.5)

        self.action_log.append(f"approach_failed_all_attempts={max_attempts}")
        return False

    def _verify_motion_output(self, cmd_ok: bool, output: str) -> bool:
        """Parse ros_sport_pub stdout to confirm messages reached a subscriber."""
        if not cmd_ok:
            self.action_log.append("verify_fail cmd_not_ok")
            return False
        try:
            info = {}
            for token in output.strip().split():
                if "=" in token:
                    k, v = token.split("=", 1)
                    info[k] = v
            published = int(info.get("published", "0"))
            subscribers = int(info.get("subscribers", "0"))

            if subscribers < 1:
                self.action_log.append(
                    f"verify_fail no_subscribers published={published}"
                )
                return False
            min_expected = 5
            if published < min_expected:
                self.action_log.append(
                    f"verify_fail low_publish_count={published} min={min_expected}"
                )
                return False
            self.action_log.append(
                f"verify_ok published={published} subscribers={subscribers}"
            )
            return True
        except (ValueError, KeyError, AttributeError):
            self.action_log.append("verify_parse_error fallback_to_exit_code")
            return cmd_ok

    def _verify_audio_output(self, cmd_ok: bool, output: str) -> bool:
        """Parse ros_audio_pub stdout to confirm /audioreceiver delivery."""
        if not cmd_ok:
            self.action_log.append("alarm_verify_fail cmd_not_ok")
            return False
        try:
            info = {}
            for token in output.strip().split():
                if "=" in token:
                    k, v = token.split("=", 1)
                    info[k] = v
            published = int(info.get("published", "0"))
            subscribers = int(info.get("subscribers", "0"))
            if subscribers < 1:
                self.action_log.append(
                    f"alarm_verify_fail no_subscribers published={published}"
                )
                return False
            if published < 8:
                self.action_log.append(f"alarm_verify_fail low_publish_count={published}")
                return False
            self.action_log.append(
                f"alarm_verify_ok published={published} subscribers={subscribers}"
            )
            return True
        except (ValueError, KeyError, AttributeError):
            self.action_log.append("alarm_verify_parse_error")
            return False

    def stop_safe(self, distance_m: float) -> None:
        self.status.mode = "CHECKING_IN"
        self.action_log.append(f"stop_safe distance={distance_m}")
        mode = self._resolve_control_mode()
        if mode == "services":
            ok_mode, _ = self._run_ros_cmd(
                "ros2 service call /mode go2_interfaces/srv/Mode \"{mode: 'stop_move'}\"",
                timeout_sec=self.service_timeout_sec,
            )
            ok_zero, _ = self._run_ros_cmd(
                "ros2 topic pub --once /cmd_vel geometry_msgs/msg/Twist "
                "'{linear: {x: 0.0, y: 0.0, z: 0.0}, angular: {x: 0.0, y: 0.0, z: 0.0}}'",
                timeout_sec=self.service_timeout_sec,
            )
            if ok_mode and ok_zero:
                return
            if self.control_api == "auto":
                self.action_log.append("stop_mode_fallback services->sport_api")
                self._run_ros_cmd(
                    "ros2 topic pub --once /api/sport/request unitree_api/msg/Request "
                    f"\"{self._sport_request_msg(1003)}\"",
                    timeout_sec=self.service_timeout_sec,
                )
                return
        else:
            self._run_ros_cmd(
                "ros2 topic pub --once /api/sport/request unitree_api/msg/Request "
                f"\"{self._sport_request_msg(1003)}\"",
                timeout_sec=self.service_timeout_sec,
            )

    def play_audio(self, audio_bytes: bytes) -> bool:
        self.action_log.append(f"play_audio bytes={len(audio_bytes)}")
        if not audio_bytes:
            return False

        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as f:
                f.write(audio_bytes)
                tmp_path = f.name

            candidates = [
                ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", tmp_path],
                ["mpg123", "-q", tmp_path],
                ["mpv", "--no-video", "--really-quiet", tmp_path],
                ["cvlc", "--play-and-exit", "--quiet", tmp_path],
                ["play", "-q", tmp_path],
            ]
            for cmd in candidates:
                if not shutil.which(cmd[0]):
                    continue
                try:
                    proc = subprocess.run(
                        cmd,
                        check=False,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self.action_log.append(
                        f"play_audio_player_error player={cmd[0]} err={exc.__class__.__name__}"
                    )
                    continue
                if proc.returncode == 0:
                    self.action_log.append(f"play_audio_player_ok player={cmd[0]}")
                    return True
                self.action_log.append(
                    f"play_audio_player_fail player={cmd[0]} rc={proc.returncode}"
                )

            self.action_log.append("play_audio_no_supported_player")
            return False
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def speak_text(self, text: str) -> bool:
        """Produce audible output.

        Strategy priority:
        1. Pre-generated speech PCM → /audioreceiver (optional; disabled by default).
        2. UDP relay to laptop (speech_relay_host config).
        """
        if not text.strip():
            return False

        if self.config.audioreceiver_tts_fallback_enabled:
            if self._speak_via_audioreceiver(text):
                return True
        else:
            self.action_log.append("speak_audioreceiver skipped=disabled")

        if self._speak_via_relay(text):
            return True

        return False

    def play_alarm(self, duration_sec: float) -> bool:
        """Play a short repeating alarm tone through /audioreceiver."""
        dur = max(0.5, min(float(duration_sec), 15.0))
        self.action_log.append(f"alarm_start duration_sec={dur:.2f}")

        # Primary path: robot MCU speaker through /audioreceiver.
        audioreceiver_ok = self._play_alarm_via_audioreceiver(dur)

        # Redundant local chirp backup: helps when /audioreceiver reports success
        # but no audible output occurs on some robot software stacks.
        alsa_dur = min(dur, 1.2)
        alsa_ok = self._play_alarm_via_alsa(alsa_dur)

        if audioreceiver_ok:
            self.action_log.append(
                f"alarm_play ok=True path=audioreceiver duration_sec={dur:.2f}"
            )
        if alsa_ok:
            self.action_log.append(
                f"alarm_play ok=True path=alsa duration_sec={alsa_dur:.2f}"
            )

        overall_ok = audioreceiver_ok or alsa_ok
        if not overall_ok:
            self.action_log.append(f"alarm_play ok=False duration_sec={dur:.2f}")
        return overall_ok

    def _play_alarm_via_audioreceiver(self, duration_sec: float) -> bool:
        pcm_path = self._generate_alarm_pcm(duration_sec)
        try:
            attempts = (
                (1, 0.8, 640),
                (2, 1.6, 640),
                (3, 2.2, 640),
            )
            for attempt, warmup, chunk_size in attempts:
                cmd = (
                    "python3 -m sentinel_dog.ros_audio_pub "
                    f"--pcm-file {shlex.quote(pcm_path)} "
                    f"--chunk-size {chunk_size} --warmup {warmup:.1f}"
                )
                ok, output = self._run_ros_cmd(
                    cmd, timeout_sec=duration_sec + warmup + 10.0
                )
                verified = self._verify_audio_output(ok, output)
                self.action_log.append(
                    "alarm_attempt "
                    f"path=audioreceiver n={attempt} ok={ok} verified={verified} "
                    f"warmup={warmup:.1f} chunk={chunk_size}"
                )
                if verified:
                    return True
                if output.strip():
                    self.action_log.append(f"alarm_attempt_output={output.strip()[:300]}")
            return False
        finally:
            try:
                os.unlink(pcm_path)
            except OSError:
                pass

    def _play_alarm_via_alsa(self, duration_sec: float) -> bool:
        explicit_device = (self.config.alsa_device or "").strip()
        if explicit_device:
            candidates = [explicit_device]
        else:
            # Try all discovered candidates; Jetson/Go2 images often expose many
            # virtual devices and the real speaker can be outside a short prefix.
            candidates = self._get_alsa_candidates()
        if not candidates:
            self.action_log.append("alarm_alsa_skip no_device_candidates")
            return False

        self.action_log.append(f"alarm_alsa_candidates={len(candidates)}")

        # Split alarm window across candidates. Keep each chirp short so we can
        # probe many routes without blocking the incident flow for too long.
        per_device_sec = max(0.25, min(0.6, duration_sec / max(1, len(candidates))))
        wav_path = self._generate_alarm_wav(per_device_sec)
        try:
            ok_devices: list[str] = []
            for idx, device in enumerate(candidates, start=1):
                proc = subprocess.run(
                    ["aplay", "-D", device, wav_path],
                    capture_output=True,
                    text=True,
                    timeout=max(5.0, per_device_sec + 2.5),
                )
                ok = proc.returncode == 0
                if ok:
                    ok_devices.append(device)
                self.action_log.append(
                    "alarm_attempt "
                    f"path=alsa ok={ok} device={device} rc={proc.returncode} "
                    f"candidate={idx}/{len(candidates)}"
                )
                if not ok:
                    err = ((proc.stderr or "") + (proc.stdout or "")).strip()
                    if err:
                        self.action_log.append(f"alarm_alsa_output={err[:220]}")
                # If operator pinned a specific device, do not spray others.
                if explicit_device:
                    break

            if not ok_devices:
                return False

            # Choose a stable device for a full-length replay.
            chosen = ok_devices[0]
            for pref in ("plughw:1,0", "default", "pulse"):
                if pref in ok_devices:
                    chosen = pref
                    break
            self._alsa_device = chosen

            long_wav = self._generate_alarm_wav(max(0.5, duration_sec))
            try:
                proc = subprocess.run(
                    ["aplay", "-D", chosen, long_wav],
                    capture_output=True,
                    text=True,
                    timeout=max(8.0, duration_sec + 4.0),
                )
                final_ok = proc.returncode == 0
                self.action_log.append(
                    f"alarm_alsa_final ok={final_ok} device={chosen} rc={proc.returncode}"
                )
                if not final_ok:
                    err = ((proc.stderr or "") + (proc.stdout or "")).strip()
                    if err:
                        self.action_log.append(f"alarm_alsa_final_output={err[:220]}")
                return final_ok
            finally:
                try:
                    os.unlink(long_wav)
                except OSError:
                    pass
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.action_log.append(f"alarm_attempt path=alsa ok=False err={exc.__class__.__name__}")
            return False
        finally:
            try:
                os.unlink(wav_path)
            except OSError:
                pass

    def _speak_via_audioreceiver(self, text: str) -> bool:
        """Play pre-generated speech (or alert tone) through the Go2 MCU speaker."""
        pcm_path = self._resolve_speech_pcm(text)
        if not pcm_path:
            return False
        cmd = (
            "python3 -m sentinel_dog.ros_audio_pub "
            f"--pcm-file {shlex.quote(pcm_path)} "
            "--chunk-size 640 --warmup 2.0"
        )
        ok, output = self._run_ros_cmd(cmd, timeout_sec=15.0)
        self.action_log.append(
            f"speak_audioreceiver ok={ok} pcm={os.path.basename(pcm_path)}"
        )
        return ok

    def _resolve_speech_pcm(self, text: str) -> str | None:
        """Map text to a pre-generated .pcm file, or generate an alert tone."""
        audio_dir = os.path.join(os.path.dirname(__file__), "audio")
        lower = text.lower()
        if "fall" in lower or "coming" in lower:
            candidate = os.path.join(audio_dir, "fall_detected.pcm")
        elif "okay" in lower or "help" in lower:
            candidate = os.path.join(audio_dir, "check_in.pcm")
        elif "contact" in lower or "caregiver" in lower:
            candidate = os.path.join(audio_dir, "contacting_help.pcm")
        else:
            candidate = None

        if candidate and os.path.isfile(candidate):
            return candidate

        return self._generate_alert_pcm(text)

    @staticmethod
    def _generate_alert_pcm(text: str) -> str:
        """Generate an alert-tone as raw PCM (S16LE, 16kHz, mono)."""
        lower = text.lower()
        if "fall" in lower or "coming" in lower:
            tones = [(523, 0.25), (659, 0.25), (784, 0.4)]
        elif "okay" in lower or "help" in lower:
            tones = [(440, 0.35), (523, 0.35)]
        elif "contact" in lower or "caregiver" in lower:
            tones = [(659, 0.2), (0, 0.1), (659, 0.2), (0, 0.1), (784, 0.3)]
        else:
            tones = [(880, 0.5)]

        sample_rate = 16000
        fd, pcm_path = tempfile.mkstemp(suffix=".pcm")
        os.close(fd)
        data = bytearray()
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
                data.extend(struct.pack("<h", max(-32768, min(32767, sample))))
        with open(pcm_path, "wb") as f:
            f.write(data)
        return pcm_path

    @staticmethod
    def _generate_alarm_pcm(duration_sec: float) -> str:
        """Generate repeating 1kHz alarm beeps as raw PCM (S16LE 16kHz mono)."""
        sample_rate = 16000
        fd, pcm_path = tempfile.mkstemp(suffix=".pcm")
        os.close(fd)
        data = bytearray()

        total_samples = int(sample_rate * duration_sec)
        on_samples = int(sample_rate * 0.14)
        off_samples = int(sample_rate * 0.08)
        cycle = max(1, on_samples + off_samples)

        for i in range(total_samples):
            in_on = (i % cycle) < on_samples
            if in_on:
                t = i / sample_rate
                # Slightly louder dual-tone for better audibility on small speakers.
                tone = (
                    0.65 * math.sin(2 * math.pi * 1000 * t)
                    + 0.35 * math.sin(2 * math.pi * 1400 * t)
                )
                sample = int(32767 * 0.72 * tone)
            else:
                sample = 0
            data.extend(struct.pack("<h", max(-32768, min(32767, sample))))

        with open(pcm_path, "wb") as f:
            f.write(data)
        return pcm_path

    @staticmethod
    def _generate_alarm_wav(duration_sec: float) -> str:
        """Generate WAV alarm tone for ALSA fallback."""
        sample_rate = 16000
        fd, wav_path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)

        total_samples = int(sample_rate * duration_sec)
        on_samples = int(sample_rate * 0.14)
        off_samples = int(sample_rate * 0.08)
        cycle = max(1, on_samples + off_samples)

        with wave.open(wav_path, "w") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            frames = bytearray()
            for i in range(total_samples):
                in_on = (i % cycle) < on_samples
                if in_on:
                    t = i / sample_rate
                    tone = (
                        0.65 * math.sin(2 * math.pi * 1000 * t)
                        + 0.35 * math.sin(2 * math.pi * 1400 * t)
                    )
                    sample = int(32767 * 0.72 * tone)
                else:
                    sample = 0
                frames.extend(struct.pack("<h", max(-32768, min(32767, sample))))
            wf.writeframes(bytes(frames))
        return wav_path

    def _speak_via_relay(self, text: str) -> bool:
        host = (self.config.speech_relay_host or "").strip()
        if not host:
            return False
        port = self.config.speech_relay_port or 9999
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.sendto(text.encode("utf-8")[:4096], (host, port))
            sock.close()
            self.action_log.append(f"speak_relay ok=True host={host}:{port}")
            return True
        except OSError as exc:
            self.action_log.append(f"speak_relay ok=False err={exc}")
            return False

    def _ensure_alsa_device(self) -> str | None:
        """Return a working ALSA device name, probing once if needed."""
        if self._alsa_device:
            return self._alsa_device
        if self._alsa_probed:
            return None

        self._alsa_probed = True
        wav = self._generate_probe_wav()
        try:
            for device in self._get_alsa_candidates():
                try:
                    proc = subprocess.run(
                        ["aplay", "-D", device, wav],
                        capture_output=True, text=True, timeout=5,
                    )
                    if proc.returncode == 0:
                        self._alsa_device = device
                        self.action_log.append(f"alsa_device_found={device}")
                        return device
                except (OSError, subprocess.TimeoutExpired):
                    continue
        finally:
            try:
                os.unlink(wav)
            except OSError:
                pass

        self.action_log.append("alsa_no_working_device")
        return None

    def _ensure_tts_bin(self) -> str | None:
        if self._tts_probed:
            return self._tts_bin
        self._tts_probed = True
        for name in ("espeak-ng", "espeak", "pico2wave", "flite"):
            path = shutil.which(name)
            if path:
                self._tts_bin = path
                self.action_log.append(f"tts_binary={name}")
                return path
        self.action_log.append("tts_no_binary_found")
        return None

    def _speak_tts(self, text: str, device: str) -> bool:
        """Generate speech with an available TTS engine and play via ALSA."""
        safe = text.replace("'", "'\\''")
        bin_name = os.path.basename(self._tts_bin or "")

        if bin_name in ("espeak", "espeak-ng"):
            cmd = f"{self._tts_bin} '{safe}' --stdout 2>/dev/null | aplay -D '{device}' 2>/dev/null"
        elif bin_name == "pico2wave":
            tmp = tempfile.mktemp(suffix=".wav")
            cmd = f"{self._tts_bin} -w {tmp} '{safe}' && aplay -D '{device}' {tmp}; rm -f {tmp}"
        elif bin_name == "flite":
            tmp = tempfile.mktemp(suffix=".wav")
            cmd = f"{self._tts_bin} -t '{safe}' -o {tmp} && aplay -D '{device}' {tmp}; rm -f {tmp}"
        else:
            return False

        try:
            proc = subprocess.run(
                ["bash", "-c", cmd], check=False,
                capture_output=True, text=True, timeout=15,
            )
            ok = proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        self.action_log.append(f"speak_tts ok={ok} bin={bin_name} device={device}")
        return ok

    def _speak_tone(self, text: str, device: str) -> bool:
        """Generate an alert-tone WAV matching the message intent and play it."""
        wav_path = self._generate_alert_wav(text)
        try:
            proc = subprocess.run(
                ["aplay", "-D", device, wav_path],
                capture_output=True, text=True, timeout=10,
            )
            ok = proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        finally:
            try:
                os.unlink(wav_path)
            except OSError:
                pass
        self.action_log.append(f"speak_tone ok={ok} device={device}")
        return ok

    @staticmethod
    def _generate_alert_wav(text: str) -> str:
        """Create a WAV alert tone whose pattern hints at the message intent."""
        lower = text.lower()
        if "fall" in lower or "coming" in lower:
            tones = [(523, 0.25), (659, 0.25), (784, 0.4)]  # rising C-E-G
        elif "okay" in lower or "help" in lower:
            tones = [(440, 0.35), (523, 0.35)]  # gentle A-C
        elif "contact" in lower or "caregiver" in lower:
            tones = [(659, 0.2), (0, 0.1), (659, 0.2), (0, 0.1), (784, 0.3)]
        else:
            tones = [(880, 0.5)]

        sample_rate = 16000
        fd, wav_path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        with wave.open(wav_path, "w") as wf:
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
        return wav_path

    @staticmethod
    def _generate_probe_wav() -> str:
        """1-second 880 Hz sine for device probing."""
        sample_rate = 16000
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        n = sample_rate
        with wave.open(path, "w") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            frames = bytearray()
            for i in range(n):
                s = int(32767 * 0.8 * math.sin(2 * math.pi * 880 * i / sample_rate))
                frames.extend(struct.pack("<h", s))
            wf.writeframes(bytes(frames))
        return path

    def _run_ros_cmd(self, command: str, timeout_sec: float) -> tuple[bool, str]:
        shell_cmd = (
            "set -e;"
            f" source {shlex.quote(self.ros_setup_script)};"
            f" source {shlex.quote(self.ros_ws_setup_script)};"
            f" {command}"
        )
        try:
            proc = subprocess.run(
                ["bash", "-lc", shell_cmd],
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, str(exc)
        combined = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0 and not combined.strip():
            combined = f"exit_code={proc.returncode}"
        return proc.returncode == 0, combined

    def _resolve_control_mode(self) -> str:
        if self.control_api in {"services", "sport_api"}:
            return self.control_api
        ok, output = self._run_ros_cmd("ros2 service list", timeout_sec=self.service_timeout_sec)
        if ok and "/mode" in output and "/switch_joystick" in output:
            return "services"
        return "sport_api"

    @staticmethod
    def _get_alsa_candidates() -> list[str]:
        """ALSA devices ordered by likelihood of being the Go2 speaker.

        ADSP front-end channels (plughw:1,20/21) are tried first because
        on the Jetson Orin NX the speaker codec is typically behind the
        audio DSP, not on a raw ADMAIF DMA channel.
        """
        devices: list[str] = []
        try:
            proc = subprocess.run(
                ["aplay", "-l"], check=False,
                capture_output=True, text=True, timeout=5,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    m = re.match(r"^card (\d+):.*device (\d+):", line)
                    if m:
                        devices.append(f"plughw:{m.group(1)},{m.group(2)}")
        except (OSError, subprocess.TimeoutExpired):
            pass

        priority = ["plughw:1,20", "plughw:1,21"]
        for i in range(20):
            d = f"plughw:1,{i}"
            if d not in priority:
                priority.append(d)
        for fb in ("default", "pulse", "sysdefault"):
            priority.append(fb)

        ordered: list[str] = []
        for d in priority:
            if d in devices or d in ("default", "pulse", "sysdefault"):
                if d not in ordered:
                    ordered.append(d)
        for d in devices:
            if d not in ordered:
                ordered.append(d)
        return ordered

    def _preflight_services(self) -> bool:
        preflight = [
            "ros2 service call /switch_joystick go2_interfaces/srv/SwitchJoystick \"{flag: false}\"",
            "ros2 service call /mode go2_interfaces/srv/Mode \"{mode: 'stand_up'}\"",
            "ros2 service call /mode go2_interfaces/srv/Mode \"{mode: 'balance_stand'}\"",
            (
                "ros2 service call /speed_level go2_interfaces/srv/SpeedLevel "
                f"\"{{level: {self.config.go2_speed_level}}}\""
            ),
        ]
        for cmd in preflight:
            ok, output = self._run_ros_cmd(cmd, timeout_sec=self.service_timeout_sec)
            self.action_log.append(f"preflight_service ok={ok} cmd={cmd}")
            if not ok:
                self.action_log.append(f"preflight_service_error={output.strip()[:300]}")
                return False
        if self.config.go2_enable_continuous_gait:
            self._run_ros_cmd(
                "ros2 service call /continuous_gait go2_interfaces/srv/ContinuousGait "
                "\"{flag: true}\"",
                timeout_sec=self.service_timeout_sec,
            )
        return True

    def _preflight_sport_api(self) -> bool:
        self._sport_best_effort(1027, '{"data":false}')  # joystick handover
        time.sleep(0.3)
        self._sport_best_effort(1015, f'{{"data":{self.config.go2_speed_level}}}')  # speed level
        time.sleep(0.3)
        if self.config.go2_enable_continuous_gait:
            self._sport_best_effort(1019, '{"data":true}')  # enable walking gait
            settle = self.config.approach_settle_sec
            self.action_log.append(f"preflight_gait_settle_sec={settle:.1f}")
            time.sleep(settle)
        return True

    def _sport_best_effort(self, api_id: int, parameter_json: str = "") -> None:
        ok, output = self._run_ros_cmd(
            self._sport_request_cmd(api_id, parameter_json),
            timeout_sec=self.service_timeout_sec,
        )
        self.action_log.append(f"preflight_sport api_id={api_id} ok={ok} best_effort=True")
        if not ok:
            self.action_log.append(f"preflight_sport_best_effort_error={output.strip()[:300]}")

    def _sport_request_cmd(self, api_id: int, parameter_json: str = "") -> str:
        return (
            "ros2 topic pub --once /api/sport/request unitree_api/msg/Request "
            f"\"{self._sport_request_msg(api_id, parameter_json)}\""
        )

    def _sport_request_msg(self, api_id: int, parameter: str = "") -> str:
        request_id = self._next_request_id()
        # Use a double-quoted YAML string for `parameter` to avoid shell quoting artifacts.
        param_field = parameter if parameter else ""
        param_field = param_field.replace("\\", "\\\\").replace('"', '\\"')
        return (
            "{header: {identity: {id: "
            f"{request_id}, api_id: {api_id}"
            "}, lease: {id: 0}, policy: {priority: 0, noreply: false}}, "
            f'parameter: "{param_field}", binary: []}}'
        )

    def _move_param(self, speed_mps: float | None = None) -> str:
        speed = self.speed_mps if speed_mps is None else speed_mps
        return f'{{"x":{speed},"y":0.0,"z":0.0}}'

    def _sport_move_cmd(self, speed_mps: float, duration_sec: float, hz: int) -> str:
        request_id = self._next_request_id()
        warmup = self.config.ros2_pub_warmup_sec
        self.action_log.append(f"approach_move_request_id={request_id}")
        return (
            "python3 -m sentinel_dog.ros_sport_pub "
            f"--api-id 1008 --request-id {request_id} "
            f"--x {speed_mps} --y 0.0 --z 0.0 "
            f"--duration {max(0.1, duration_sec):.2f} --rate {max(1, hz)} "
            f"--warmup {warmup:.2f}"
        )

    def _planned_approach_duration(self, max_distance_m: float) -> float:
        speed = abs(self.speed_mps)
        if speed < 1e-6:
            return max(1.0, self.approach_duration_sec)
        distance_duration = max(0.0, max_distance_m) / speed
        return max(1.0, self.approach_duration_sec, distance_duration)

    def _next_request_id(self) -> int:
        current = self._request_id
        self._request_id += 1
        return current

    def _timed_stream_publish_cmd(
        self,
        topic: str,
        msg_type: str,
        payload: str,
        duration_sec: float,
        hz: int = 10,
    ) -> str:
        payload_q = shlex.quote(payload)
        dur = max(1, int(round(duration_sec)))
        rate = max(1, hz)
        return (
            f"ros2 topic pub -r {rate} {topic} {msg_type} {payload_q} 1>/dev/null & "
            "pub_pid=$!; "
            "sleep 0.4; "
            "if ! kill -0 $pub_pid >/dev/null 2>&1; then "
            "  wait $pub_pid; "
            "  exit $?; "
            "fi; "
            f"sleep {dur}; "
            "kill -INT $pub_pid >/dev/null 2>&1 || true; "
            "sleep 0.3; "
            "kill -TERM $pub_pid >/dev/null 2>&1 || true; "
            "sleep 0.3; "
            "kill -KILL $pub_pid >/dev/null 2>&1 || true; "
            "wait $pub_pid >/dev/null 2>&1 || true"
        )


def build_robot_adapter(config: SentinelConfig) -> BaseGo2Adapter:
    backend = (config.robot_backend or "mock").strip().lower()
    if backend == "ros2":
        return Ros2Go2Adapter(config)
    return MockGo2Adapter()
