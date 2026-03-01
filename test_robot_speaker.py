#!/usr/bin/env python3
"""
Test audio playback through the Go2's built-in speaker via /audioreceiver.

Run ON THE ROBOT (with ROS2 environment sourced):
    source /opt/ros/foxy/setup.bash && source ~/go2_ws/install/setup.bash
    python3 test_robot_speaker.py
"""
from __future__ import annotations

import math
import struct
import sys
import time


def main() -> None:
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy

    rclpy.init()
    node = rclpy.create_node("audio_test_node")

    try:
        from unitree_go.msg import AudioData
    except ImportError:
        print("ERROR: unitree_go messages not found. Source the ROS2 workspace first.")
        return

    qos = QoSProfile(
        reliability=ReliabilityPolicy.RELIABLE,
        durability=DurabilityPolicy.VOLATILE,
        depth=10,
    )

    # First, sniff /audiosender to learn the chunk size
    print("[1] Sniffing /audiosender for chunk size...")
    sniffed: list[int] = []

    def on_sender(msg: AudioData) -> None:
        sniffed.append(len(msg.data))

    sub = node.create_subscription(AudioData, "/audiosender", on_sender, qos)
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(sniffed) < 5:
        rclpy.spin_once(node, timeout_sec=0.05)

    node.destroy_subscription(sub)

    if sniffed:
        chunk_size = sniffed[0]
        print(f"  Detected chunk size: {chunk_size} bytes ({len(sniffed)} samples seen)")
    else:
        chunk_size = 640  # 20ms at 16kHz 16-bit mono
        print(f"  No data on /audiosender, using default chunk_size={chunk_size}")

    # Create publisher for /audioreceiver
    pub = node.create_publisher(AudioData, "/audioreceiver", qos)

    print("[2] Waiting for subscriber on /audioreceiver...")
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        rclpy.spin_once(node, timeout_sec=0.1)
        if pub.get_subscription_count() > 0:
            break

    sub_count = pub.get_subscription_count()
    print(f"  Subscribers: {sub_count}")
    if sub_count == 0:
        print("  WARNING: No subscriber found, sending anyway...")

    # Generate a 2-second 880 Hz tone (16-bit PCM, 16kHz, mono)
    sample_rate = 16000
    duration = 2.0
    freq = 880
    n_samples = int(sample_rate * duration)
    audio = bytearray()
    for i in range(n_samples):
        t = i / sample_rate
        sample = int(32767 * 0.8 * math.sin(2 * math.pi * freq * t))
        audio.extend(struct.pack("<h", max(-32768, min(32767, sample))))

    # Calculate timing
    bytes_per_sec = sample_rate * 2  # 16-bit = 2 bytes per sample
    chunk_duration = chunk_size / bytes_per_sec
    n_chunks = (len(audio) + chunk_size - 1) // chunk_size

    print(f"[3] Sending {len(audio)} bytes as {n_chunks} chunks "
          f"({chunk_size}B each, {chunk_duration*1000:.0f}ms per chunk)")
    print("    LISTEN for an 880 Hz tone from the robot speaker!")

    for frame in range(n_chunks):
        offset = frame * chunk_size
        chunk = audio[offset:offset + chunk_size]
        # Pad last chunk if needed
        if len(chunk) < chunk_size:
            chunk.extend(b"\x00" * (chunk_size - len(chunk)))

        msg = AudioData()
        msg.time_frame = frame
        msg.data = list(chunk)
        pub.publish(msg)
        rclpy.spin_once(node, timeout_sec=0.001)
        time.sleep(chunk_duration)

    print(f"  Sent {n_chunks} chunks. Did you hear a tone?")

    time.sleep(0.5)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
