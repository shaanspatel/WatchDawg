from __future__ import annotations

import unittest
from unittest import mock

from sentinel_dog.config import SentinelConfig
from sentinel_dog.robot import MockGo2Adapter, Ros2Go2Adapter, build_robot_adapter


class RobotAdapterTests(unittest.TestCase):
    def test_build_mock_adapter_by_default(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2")
        adapter = build_robot_adapter(cfg)
        self.assertIsInstance(adapter, MockGo2Adapter)

    def test_build_ros2_adapter(self) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            ros_setup_script="/opt/ros/humble/setup.bash",
            ros_ws_setup_script="~/go2_robot_ws/install/setup.bash",
        )
        adapter = build_robot_adapter(cfg)
        self.assertIsInstance(adapter, Ros2Go2Adapter)

    def test_approach_duration_scales_with_distance(self) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            approach_linear_speed_mps=0.15,
            approach_duration_sec=2.0,
        )
        adapter = Ros2Go2Adapter(cfg)
        duration = adapter._planned_approach_duration(1.3)
        self.assertGreaterEqual(duration, 8.66)

    def test_timed_publish_command_does_not_mask_failures(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2")
        adapter = Ros2Go2Adapter(cfg)
        cmd = adapter._timed_stream_publish_cmd(
            topic="/api/sport/request",
            msg_type="unitree_api/msg/Request",
            payload="{}",
            duration_sec=1.0,
            hz=10,
        )
        self.assertIn("ros2 topic pub -r", cmd)
        self.assertIn("pub_pid=$!", cmd)
        self.assertIn("kill -0 $pub_pid", cmd)
        self.assertIn("exit $?", cmd)

    @mock.patch("time.sleep")
    def test_sport_preflight_uses_supported_ids(self, _mock_sleep: mock.Mock) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            go2_enable_continuous_gait=False,
        )
        adapter = Ros2Go2Adapter(cfg)
        seen = []

        def fake_run(cmd: str, timeout_sec: float) -> tuple[bool, str]:
            seen.append(cmd)
            return True, ""

        adapter._run_ros_cmd = fake_run  # type: ignore[method-assign]
        ok = adapter._preflight_sport_api()
        self.assertTrue(ok)
        self.assertEqual(len(seen), 2)
        self.assertIn("api_id: 1027", seen[0])
        self.assertIn("api_id: 1015", seen[1])

    @mock.patch("time.sleep")
    def test_sport_preflight_enables_continuous_gait_best_effort(self, _mock_sleep: mock.Mock) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            go2_enable_continuous_gait=True,
        )
        adapter = Ros2Go2Adapter(cfg)
        seen = []

        def fake_run(cmd: str, timeout_sec: float) -> tuple[bool, str]:
            seen.append(cmd)
            return True, ""

        adapter._run_ros_cmd = fake_run  # type: ignore[method-assign]
        ok = adapter._preflight_sport_api()
        self.assertTrue(ok)
        self.assertEqual(len(seen), 3)
        self.assertIn("api_id: 1019", seen[2])

    def test_sport_move_cmd_uses_python_publisher(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2")
        adapter = Ros2Go2Adapter(cfg)
        cmd = adapter._sport_move_cmd(speed_mps=0.3, duration_sec=1.2, hz=20)
        self.assertIn("python3 -m sentinel_dog.ros_sport_pub", cmd)
        self.assertIn("--api-id 1008", cmd)
        self.assertIn("--x 0.3", cmd)
        self.assertIn("--duration 1.20", cmd)
        self.assertIn("--rate 20", cmd)
        self.assertIn("--warmup", cmd)

    @mock.patch("time.sleep")
    def test_sport_preflight_logs_settle_time(self, _mock_sleep: mock.Mock) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            approach_settle_sec=2.0,
        )
        adapter = Ros2Go2Adapter(cfg)
        adapter._run_ros_cmd = lambda cmd, timeout_sec: (True, "")  # type: ignore[method-assign]
        adapter._preflight_sport_api()
        settle_entries = [e for e in adapter.action_log if "preflight_gait_settle_sec" in e]
        self.assertEqual(len(settle_entries), 1)
        self.assertIn("2.0", settle_entries[0])

    @mock.patch("sentinel_dog.robot.subprocess.run")
    @mock.patch("sentinel_dog.robot.shutil.which")
    def test_play_audio_uses_available_player(
        self, mock_which: mock.Mock, mock_run: mock.Mock
    ) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2")
        adapter = Ros2Go2Adapter(cfg)
        mock_which.side_effect = lambda name: "/usr/bin/ffplay" if name == "ffplay" else None
        mock_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")

        adapter.play_audio(b"fake-mp3-bytes")
        self.assertTrue(any("play_audio_player_ok player=ffplay" in e for e in adapter.action_log))

    def test_play_audio_no_bytes_is_noop(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2")
        adapter = Ros2Go2Adapter(cfg)
        adapter.play_audio(b"")
        self.assertIn("play_audio bytes=0", adapter.action_log[-1])

    def test_play_alarm_uses_audioreceiver_when_available(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2")
        adapter = Ros2Go2Adapter(cfg)
        adapter._play_alarm_via_audioreceiver = lambda dur: True  # type: ignore[method-assign]
        adapter._play_alarm_via_alsa = lambda dur: False  # type: ignore[method-assign]
        self.assertTrue(adapter.play_alarm(5.0))
        self.assertTrue(any("path=audioreceiver" in e for e in adapter.action_log))

    def test_play_alarm_falls_back_to_alsa(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2")
        adapter = Ros2Go2Adapter(cfg)
        adapter._play_alarm_via_audioreceiver = lambda dur: False  # type: ignore[method-assign]
        adapter._play_alarm_via_alsa = lambda dur: True  # type: ignore[method-assign]
        self.assertTrue(adapter.play_alarm(5.0))
        self.assertTrue(any("path=alsa" in e for e in adapter.action_log))

    def test_play_alarm_succeeds_when_both_paths_succeed(self) -> None:
        cfg = SentinelConfig(caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2")
        adapter = Ros2Go2Adapter(cfg)
        adapter._play_alarm_via_audioreceiver = lambda dur: True  # type: ignore[method-assign]
        adapter._play_alarm_via_alsa = lambda dur: True  # type: ignore[method-assign]
        self.assertTrue(adapter.play_alarm(5.0))
        self.assertTrue(any("path=audioreceiver" in e for e in adapter.action_log))
        self.assertTrue(any("path=alsa" in e for e in adapter.action_log))


class VerifyMotionOutputTests(unittest.TestCase):
    def _make_adapter(self) -> Ros2Go2Adapter:
        cfg = SentinelConfig(
            caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2",
        )
        return Ros2Go2Adapter(cfg)

    def test_good_output(self) -> None:
        adapter = self._make_adapter()
        self.assertTrue(adapter._verify_motion_output(True, "published=100 subscribers=1"))
        self.assertTrue(any("verify_ok" in e for e in adapter.action_log))

    def test_no_subscribers(self) -> None:
        adapter = self._make_adapter()
        self.assertFalse(adapter._verify_motion_output(True, "published=100 subscribers=0"))
        self.assertTrue(any("no_subscribers" in e for e in adapter.action_log))

    def test_low_publish_count(self) -> None:
        adapter = self._make_adapter()
        self.assertFalse(adapter._verify_motion_output(True, "published=2 subscribers=1"))
        self.assertTrue(any("low_publish_count" in e for e in adapter.action_log))

    def test_cmd_failed(self) -> None:
        adapter = self._make_adapter()
        self.assertFalse(adapter._verify_motion_output(False, "published=100 subscribers=1"))
        self.assertTrue(any("cmd_not_ok" in e for e in adapter.action_log))

    def test_unparseable_output_without_keys_fails(self) -> None:
        adapter = self._make_adapter()
        self.assertFalse(
            adapter._verify_motion_output(True, "some random output"),
            "Missing subscriber info should not be trusted",
        )

    def test_garbled_output_falls_back_to_exit_code(self) -> None:
        adapter = self._make_adapter()
        self.assertTrue(
            adapter._verify_motion_output(True, "published=abc subscribers=xyz"),
            "ValueError during int() parse should fall back to cmd_ok",
        )
        self.assertFalse(adapter._verify_motion_output(False, "published=abc subscribers=xyz"))


class VerifyAudioOutputTests(unittest.TestCase):
    def _make_adapter(self) -> Ros2Go2Adapter:
        cfg = SentinelConfig(
            caregiver_phone="+1", emergency_contact_phone="+2", robot_backend="ros2",
        )
        return Ros2Go2Adapter(cfg)

    def test_good_output(self) -> None:
        adapter = self._make_adapter()
        self.assertTrue(adapter._verify_audio_output(True, "published=200 subscribers=1"))
        self.assertTrue(any("alarm_verify_ok" in e for e in adapter.action_log))

    def test_no_subscribers(self) -> None:
        adapter = self._make_adapter()
        self.assertFalse(adapter._verify_audio_output(True, "published=200 subscribers=0"))
        self.assertTrue(any("alarm_verify_fail no_subscribers" in e for e in adapter.action_log))

    def test_low_publish_count(self) -> None:
        adapter = self._make_adapter()
        self.assertFalse(adapter._verify_audio_output(True, "published=3 subscribers=1"))
        self.assertTrue(any("alarm_verify_fail low_publish_count" in e for e in adapter.action_log))

    def test_cmd_failed(self) -> None:
        adapter = self._make_adapter()
        self.assertFalse(adapter._verify_audio_output(False, "published=200 subscribers=1"))
        self.assertTrue(any("alarm_verify_fail cmd_not_ok" in e for e in adapter.action_log))


class ApproachSportApiTests(unittest.TestCase):
    def test_auto_falls_back_to_sport_when_services_fail(self) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            ros2_control_api="auto",
        )
        adapter = Ros2Go2Adapter(cfg)
        adapter._resolve_control_mode = lambda: "services"  # type: ignore[method-assign]
        adapter._approach_services = lambda max_distance_m, mode: False  # type: ignore[method-assign]
        adapter._approach_sport_api = lambda max_distance_m, mode: True  # type: ignore[method-assign]

        ok = adapter.approach_person(max_distance_m=1.3)
        self.assertTrue(ok)
        self.assertTrue(any("approach_mode_fallback services->sport_api" in e for e in adapter.action_log))

    def test_services_mode_does_not_fallback_when_forced(self) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            ros2_control_api="services",
        )
        adapter = Ros2Go2Adapter(cfg)
        adapter._resolve_control_mode = lambda: "services"  # type: ignore[method-assign]
        adapter._approach_services = lambda max_distance_m, mode: False  # type: ignore[method-assign]
        adapter._approach_sport_api = lambda max_distance_m, mode: True  # type: ignore[method-assign]

        ok = adapter.approach_person(max_distance_m=1.3)
        self.assertFalse(ok)
        self.assertFalse(any("approach_mode_fallback services->sport_api" in e for e in adapter.action_log))

    def test_stop_safe_falls_back_to_sport_when_services_fail(self) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            ros2_control_api="auto",
        )
        adapter = Ros2Go2Adapter(cfg)
        adapter._resolve_control_mode = lambda: "services"  # type: ignore[method-assign]
        seen = []

        def fake_run(cmd: str, timeout_sec: float) -> tuple[bool, str]:
            seen.append(cmd)
            if "/api/sport/request" in cmd:
                return True, ""
            return False, "timeout"

        adapter._run_ros_cmd = fake_run  # type: ignore[method-assign]
        adapter.stop_safe(distance_m=1.3)
        self.assertTrue(any("stop_mode_fallback services->sport_api" in e for e in adapter.action_log))
        self.assertTrue(any("/api/sport/request" in c for c in seen))

    @mock.patch("time.sleep")
    def test_single_move_no_preflight_first_attempt(self, _mock_sleep: mock.Mock) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            approach_linear_speed_mps=0.30,
            max_approach_distance_m=1.3,
            go2_enable_continuous_gait=True,
            approach_max_retries=1,
            approach_settle_sec=0.0,
            ros2_pub_warmup_sec=1.5,
        )
        adapter = Ros2Go2Adapter(cfg)
        cmds_run = []

        def fake_run(cmd: str, timeout_sec: float) -> tuple[bool, str]:
            cmds_run.append(cmd)
            if "ros_sport_pub" in cmd:
                return True, "published=100 subscribers=1 topic=/api/sport/request"
            return True, ""

        adapter._run_ros_cmd = fake_run  # type: ignore[method-assign]
        adapter._resolve_control_mode = lambda: "sport_api"  # type: ignore[method-assign]

        ok = adapter.approach_person(max_distance_m=1.3)
        self.assertTrue(ok)

        self.assertEqual(len(cmds_run), 1, "First attempt: only the move, no preflight")
        self.assertIn("ros_sport_pub", cmds_run[0])
        self.assertIn("--warmup", cmds_run[0])
        self.assertTrue(any("verify_ok" in e for e in adapter.action_log))

    @mock.patch("time.sleep")
    def test_retries_with_preflight_on_second_attempt(self, _mock_sleep: mock.Mock) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            approach_max_retries=2,
            approach_settle_sec=0.0,
            ros2_pub_warmup_sec=0.0,
        )
        adapter = Ros2Go2Adapter(cfg)
        move_call_count = [0]
        all_cmds = []

        def fake_run(cmd: str, timeout_sec: float) -> tuple[bool, str]:
            all_cmds.append(cmd)
            if "ros_sport_pub" in cmd:
                move_call_count[0] += 1
                if move_call_count[0] == 1:
                    return True, "published=100 subscribers=0"
                return True, "published=100 subscribers=1"
            return True, ""

        adapter._run_ros_cmd = fake_run  # type: ignore[method-assign]
        adapter._resolve_control_mode = lambda: "sport_api"  # type: ignore[method-assign]

        ok = adapter.approach_person(max_distance_m=1.3)
        self.assertTrue(ok)
        self.assertEqual(move_call_count[0], 2)

        preflight_cmds = [c for c in all_cmds if "topic pub --once" in c]
        self.assertGreater(len(preflight_cmds), 0,
                           "Retry attempt should include preflight recovery commands")

        attempt_entries = [e for e in adapter.action_log if "approach_attempt=" in e]
        self.assertEqual(len(attempt_entries), 2)

    @mock.patch("time.sleep")
    def test_fails_after_all_retries_exhausted(self, _mock_sleep: mock.Mock) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            approach_max_retries=2,
            approach_settle_sec=0.0,
            ros2_pub_warmup_sec=0.0,
        )
        adapter = Ros2Go2Adapter(cfg)

        def fake_run(cmd: str, timeout_sec: float) -> tuple[bool, str]:
            if "ros_sport_pub" in cmd:
                return True, "published=100 subscribers=0"
            return True, ""

        adapter._run_ros_cmd = fake_run  # type: ignore[method-assign]
        adapter._resolve_control_mode = lambda: "sport_api"  # type: ignore[method-assign]

        ok = adapter.approach_person(max_distance_m=1.3)
        self.assertFalse(ok)
        self.assertTrue(any("approach_failed_all_attempts" in e for e in adapter.action_log))

    @mock.patch("time.sleep")
    def test_approach_blocked_by_safe_stop(self, _mock_sleep: mock.Mock) -> None:
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
        )
        adapter = Ros2Go2Adapter(cfg)
        adapter._run_ros_cmd = lambda cmd, timeout_sec: (True, "")  # type: ignore[method-assign]
        adapter._resolve_control_mode = lambda: "sport_api"  # type: ignore[method-assign]
        adapter.status.manual_safe_stop = True

        ok = adapter.approach_person(max_distance_m=1.3)
        self.assertFalse(ok)
        self.assertTrue(any("approach_blocked" in e for e in adapter.action_log))

    @mock.patch("time.sleep")
    def test_approach_plan_log_preserved(self, _mock_sleep: mock.Mock) -> None:
        """The approach_plan log entry format must be preserved for downstream parsing."""
        cfg = SentinelConfig(
            caregiver_phone="+1",
            emergency_contact_phone="+2",
            robot_backend="ros2",
            approach_linear_speed_mps=0.30,
            max_approach_distance_m=1.3,
            approach_max_retries=1,
            approach_settle_sec=0.0,
        )
        adapter = Ros2Go2Adapter(cfg)

        def fake_run(cmd: str, timeout_sec: float) -> tuple[bool, str]:
            if "ros_sport_pub" in cmd:
                return True, "published=80 subscribers=1"
            return True, ""

        adapter._run_ros_cmd = fake_run  # type: ignore[method-assign]
        adapter._resolve_control_mode = lambda: "sport_api"  # type: ignore[method-assign]

        adapter.approach_person(max_distance_m=1.3)
        plan_entries = [e for e in adapter.action_log if e.startswith("approach_plan ")]
        self.assertTrue(len(plan_entries) >= 1)
        self.assertIn("mode=sport_api", plan_entries[0])
        self.assertIn("speed_mps=0.3", plan_entries[0])
        self.assertIn("max_distance=1.3", plan_entries[0])


if __name__ == "__main__":
    unittest.main()
