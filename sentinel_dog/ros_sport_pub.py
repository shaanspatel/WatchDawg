from __future__ import annotations

import argparse
import json
import sys
import time


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Publish Go2 sport API move commands via rclpy")
    parser.add_argument("--topic", default="/api/sport/request")
    parser.add_argument("--api-id", type=int, default=1008)
    parser.add_argument("--request-id", type=int, required=True)
    parser.add_argument("--x", type=float, required=True)
    parser.add_argument("--y", type=float, default=0.0)
    parser.add_argument("--z", type=float, default=0.0)
    parser.add_argument("--duration", type=float, default=1.0)
    parser.add_argument("--rate", type=int, default=20)
    parser.add_argument(
        "--warmup", type=float, default=0.0,
        help="Max seconds to wait for subscriber discovery before motion timer starts",
    )
    return parser


def main() -> int:
    args = _build_arg_parser().parse_args()

    try:
        import rclpy
        from rclpy.qos import QoSProfile
        from unitree_api.msg import Request
    except Exception as exc:
        print(f"ros_sport_pub import error: {exc}", file=sys.stderr)
        return 2

    rclpy.init(args=None)
    node = rclpy.create_node("sentinel_sport_pub")
    qos = QoSProfile(depth=10)
    pub = node.create_publisher(Request, args.topic, qos)

    # Block until at least one subscriber is matched so early publishes aren't dropped.
    sub_count = 0
    if args.warmup > 0:
        warmup_deadline = time.monotonic() + args.warmup
        while time.monotonic() < warmup_deadline:
            rclpy.spin_once(node, timeout_sec=0.01)
            sub_count = pub.get_subscription_count()
            if sub_count > 0:
                break
            time.sleep(0.05)
    sub_count = pub.get_subscription_count()

    msg = Request()
    msg.header.identity.id = int(args.request_id)
    msg.header.identity.api_id = int(args.api_id)
    msg.header.lease.id = 0
    msg.header.policy.priority = 0
    msg.header.policy.noreply = False
    msg.parameter = json.dumps({"x": args.x, "y": args.y, "z": args.z}, separators=(",", ":"))
    msg.binary = []

    period = 1.0 / float(max(1, args.rate))
    end_t = time.monotonic() + max(0.05, args.duration)
    count = 0

    try:
        while rclpy.ok() and time.monotonic() < end_t:
            pub.publish(msg)
            count += 1
            rclpy.spin_once(node, timeout_sec=0.0)
            time.sleep(period)
    finally:
        node.destroy_node()
        rclpy.shutdown()

    print(
        f"published={count} subscribers={sub_count} topic={args.topic} api_id={args.api_id} "
        f"request_id={args.request_id} parameter={msg.parameter}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

