#!/usr/bin/env python3
"""Stream raw PCM audio to the Go2 speaker via /audioreceiver.

Usage (must source ROS2 env first):
    python3 -m sentinel_dog.ros_audio_pub --pcm-file path/to/audio.pcm

The PCM file must be 16-bit signed LE, 16 kHz, mono (raw, no WAV header).
"""
from __future__ import annotations

import argparse
import sys
import time


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Publish raw PCM audio to /audioreceiver")
    p.add_argument("--pcm-file", required=True, help="Path to raw PCM file (S16LE, 16kHz, mono)")
    p.add_argument("--chunk-size", type=int, default=640, help="Bytes per AudioData message (640 = 20ms at 16kHz S16LE)")
    p.add_argument("--sample-rate", type=int, default=16000, help="Sample rate in Hz")
    p.add_argument("--topic", default="/audioreceiver", help="ROS2 topic")
    p.add_argument("--warmup", type=float, default=2.0, help="Max seconds to wait for subscriber")
    p.add_argument(
        "--frame-start",
        type=int,
        default=-1,
        help="Starting frame number; defaults to time-based value to avoid duplicate streams",
    )
    return p


def main() -> int:
    args = build_parser().parse_args()

    with open(args.pcm_file, "rb") as f:
        pcm_data = f.read()

    if not pcm_data:
        print("error: empty PCM file")
        return 1

    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy

    rclpy.init()
    node = rclpy.create_node("sentinel_audio_pub")

    try:
        from unitree_go.msg import AudioData
    except ImportError:
        print("error: unitree_go messages not available")
        rclpy.shutdown()
        return 1

    qos = QoSProfile(
        reliability=ReliabilityPolicy.RELIABLE,
        durability=DurabilityPolicy.VOLATILE,
        depth=10,
    )

    pub = node.create_publisher(AudioData, args.topic, qos)

    deadline = time.monotonic() + args.warmup
    sub_count = 0
    while time.monotonic() < deadline:
        rclpy.spin_once(node, timeout_sec=0.05)
        sub_count = pub.get_subscription_count()
        if sub_count > 0:
            break

    chunk_size = args.chunk_size
    bytes_per_sec = args.sample_rate * 2  # 16-bit = 2 bytes/sample
    chunk_duration = chunk_size / bytes_per_sec
    n_chunks = (len(pcm_data) + chunk_size - 1) // chunk_size
    frame_start = args.frame_start
    if frame_start < 0:
        frame_start = int(time.time() * 1000) % 2_000_000_000

    for frame in range(n_chunks):
        offset = frame * chunk_size
        chunk = pcm_data[offset:offset + chunk_size]
        if len(chunk) < chunk_size:
            chunk = chunk + b"\x00" * (chunk_size - len(chunk))

        msg = AudioData()
        msg.time_frame = frame_start + frame
        msg.data = list(chunk)
        pub.publish(msg)
        rclpy.spin_once(node, timeout_sec=0.001)
        time.sleep(chunk_duration)

    print(f"published={n_chunks} subscribers={sub_count} "
          f"topic={args.topic} bytes={len(pcm_data)} "
          f"chunk_size={chunk_size} frame_start={frame_start}")

    time.sleep(0.1)
    node.destroy_node()
    rclpy.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
