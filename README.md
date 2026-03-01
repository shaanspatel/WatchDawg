# WatchDawg

Fall-detection and emergency response system for elderly residents, powered by the Unitree Go2 robot dog. Detects when a person falls, walks over to check on them, sounds an alarm, and texts their caregiver. No wearable needed. Runs fully on-device for privacy.

## What this includes

- Vision-based fall detection heuristic (bbox shape + drop + dwell time).
- Offline-style voice distress keyword detection from text transcripts.
- Incident state machine with robot approach/check-in flow.
- Rule-based severity routing:
  - serious -> emergency contact SMS
  - non-serious -> caregiver SMS
- ElevenLabs TTS integration with automatic local fallback.
- Manual safe stop and alert cooldown/debounce.
- Optional AMD artifact helper script for local benchmark table generation.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p "test_*.py"
python -m sentinel_dog.main --config config.yaml --scenario live
```

## Live mode (camera + optional robot mic)

`scenario=live` runs from a real camera feed and optional ROS transcript topics:

```bash
python -m sentinel_dog.main --config config.yaml --scenario live
```

Useful flags:

```bash
python -m sentinel_dog.main --config config.yaml --scenario live \
  --camera-index 0 --show-preview --max-seconds 120

python -m sentinel_dog.main --config config.yaml --scenario live \
  --camera-pipeline "nvarguscamerasrc ! video/x-raw(memory:NVMM),width=1280,height=720,framerate=30/1 ! nvvidconv ! video/x-raw,format=BGRx ! videoconvert ! video/x-raw,format=BGR ! appsink"

python -m sentinel_dog.main --config config.yaml --scenario live --no-mic
```

Configured by:
- `live_camera_index`
- `live_camera_pipeline`
- `live_camera_auto_scan`
- `live_detection_fps`
- `live_show_preview`
- `live_enable_mic`
- `live_transcript_topics`
- `fall_flat_dwell_trigger_sec` (fallback trigger when transition frame is missed)
- `checkin_enabled` (set `false` for mic-less demo: skip "Are you okay?" check-in)
- `alert_both_when_checkin_disabled` (send caregiver + emergency immediately)
- `post_approach_alarm_sec` (optional alarm tone after robot reaches resident)

## Scripted demo scenarios

These are synthetic test inputs. They will trigger incidents even if nobody is in front of camera.
Use `--scenario live` for real camera behavior.

```bash
python -m sentinel_dog.main --config config.yaml --scenario fall_no_response
python -m sentinel_dog.main --config config.yaml --scenario fall_recovery
python -m sentinel_dog.main --config config.yaml --scenario voice_chest_pain
```

## Interactive Operator Console

Run an interactive loop to inject live observations/transcripts during demos:

```bash
python -m sentinel_dog.console --config config.yaml
```

Useful commands:

- `obs <height> <width> <centroid_y> <motion> [timestamp]`
- `say <transcript>`
- `resp yes|no`
- `safe on|off`
- `status`
- `quit`

While the robot is checking in, transcripts like `I am okay` or `please help` are now
automatically treated as check-in responses.

## Real robot backend (Go2 via ROS2)

This project supports two robot backends:

- `mock` (default): no hardware required.
- `ros2`: sends commands through ROS2 services/topics on Go2.

Set these fields in `config.yaml`:

```yaml
robot_backend: "ros2"
ros_setup_script: "/opt/ros/foxy/setup.bash"         # robot shell
ros_ws_setup_script: "~/go2_ws/install/setup.bash"   # robot shell
approach_linear_speed_mps: 0.15
approach_duration_sec: 2.0
go2_speed_level: 1
go2_enable_continuous_gait: true
ros2_control_api: "auto"                               # auto | services | sport_api
```

`ros2_control_api` behavior:
- `services`: uses `/mode`, `/switch_joystick`, `/speed_level`, `/cmd_vel`.
- `sport_api`: publishes directly to `/api/sport/request` (best when services are missing on robot image).
- `auto`: picks `services` if available, otherwise uses `sport_api`.

If you run from your laptop instead of robot shell, use your laptop ROS paths, for example:

```yaml
ros_setup_script: "/opt/ros/humble/setup.bash"
ros_ws_setup_script: "~/go2_robot_ws/install/setup.bash"
```

## Deploy this folder to robot

From this repo root:

```bash
./scripts/deploy_to_robot.sh unitree@192.168.123.18 ~/H4H
```

Important:
- If you change code on your laptop, you must run deploy again before testing on robot.
- If you edited files directly on robot (`~/H4H`), no deploy is needed.

Then SSH into robot and run:

```bash
cd ~/H4H
python3 -m sentinel_dog.main --config config.yaml --scenario live
```

## SSH-only demo runbook (recommended)

On robot:

```bash
source /opt/ros/foxy/setup.bash
source ~/go2_ws/install/setup.bash
cd ~/H4H
python3 -m sentinel_dog.main --config config.yaml --scenario live
```

Force sport API mode if services are flaky:

```yaml
ros2_control_api: "sport_api"
```

## Twilio alert test

Validate Twilio wiring before full incident runs:

```bash
python3 -m sentinel_dog.main --config config.yaml --test-alert caregiver
python3 -m sentinel_dog.main --config config.yaml --test-alert emergency
```

If Twilio/network fails, the process stays alive and reports failure in:
- `alert_last_error` (debug snapshot)
- `error` field of `alert_sent` events

## SMS relay mode (robot offline, laptop online)

If the robot has no internet, run a relay on your laptop and let robot send alerts locally:

Laptop:

```bash
cd /home/shaan/Desktop/H4H
python3 -m sentinel_dog.sms_relay_server --config config.yaml --host 0.0.0.0 --port 8787
```

Find laptop ethernet IP (on laptop):

```bash
ip -4 addr show enp1s0 | rg "inet "
```

Robot setup (replace `192.168.123.50` if your laptop IP differs):

```bash
cd ~/H4H
sed -i 's|^sms_relay_url:.*|sms_relay_url: "http://192.168.123.50:8787/alert"|' config.yaml
sed -i 's|^sms_relay_preferred:.*|sms_relay_preferred: true|' config.yaml
sudo ip route replace 192.168.123.0/24 dev eth0 src 192.168.123.18
ping -c2 192.168.123.50
python3 -m sentinel_dog.main --config config.yaml --test-alert caregiver
python3 -m sentinel_dog.main --config config.yaml --test-alert emergency
```

With `sms_relay_preferred: true`, robot uses relay first (best for offline robot demos).
If set to `false`, robot tries direct Twilio first and falls back to relay on failure.

If you see `No route to host`:
- confirm laptop relay process is still running
- confirm robot can `ping` laptop IP
- confirm `sms_relay_url` in `~/H4H/config.yaml` points to current laptop IP

## Alarm verification

Post-approach alarm is controlled by:

```yaml
post_approach_alarm_sec: 5.0
```

In the final JSON snapshot, verify alarm delivery from `robot_action_log`:
- `alarm_verify_ok ...`
- `alarm_play ok=True duration_sec=5.00`

## Speech / audio notes

- ElevenLabs success path now plays returned MP3 bytes on robot speaker if one of these players exists:
  - `ffplay`
  - `mpg123`
  - `mpv`
  - `cvlc`
  - `play`
- If ElevenLabs call fails, local TTS fallback tries:
  - `spd-say`
  - `espeak-ng`
  - `espeak`
- If none are installed, it logs/prints `[LOCAL_TTS] ...`.
- `audioreceiver_tts_fallback_enabled` defaults to `false` to avoid noisy PCM fallback.

## Robot ROS smoke check

On robot:

```bash
cd ~/H4H
./scripts/robot_ros_smoke_check.sh
```

This verifies `/lowstate`, `/api/sport/request`, and `/api/sport/response` connectivity before demo runs.

## Privacy model

- No raw video/audio is sent by default.
- Cloud calls are limited to generated TTS text (if `tts_provider=elevenlabs`).
- SMS payload only includes incident metadata.

## Optional AMD track artifact

Generate a benchmark markdown table from observation CSV:

```bash
python scripts/benchmark_fall_detector.py \
  --input scripts/sample_observations.csv \
  --output artifacts/amd_benchmark.md
```
