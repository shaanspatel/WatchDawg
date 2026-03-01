from __future__ import annotations

import argparse
import sys
import time


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Publish unitree_api/msg/Request via rclpy (shell-quote safe)"
    )
    parser.add_argument("--topic", default="/api/sport/request")
    parser.add_argument("--api-id", type=int, required=True)
    parser.add_argument("--request-id", type=int, required=True)
    parser.add_argument("--parameter", default="")
    parser.add_argument("--duration", type=float, default=0.2)
    parser.add_argument("--rate", type=int, default=10)
    parser.add_argument("--priority", type=int, default=0)
    parser.add_argument("--noreply", action="store_true")
    parser.add_argument("--warmup", type=float, default=0.0)
    parser.add_argument(
        "--qos-reliability",
        choices=["reliable", "best_effort"],
        default="reliable",
    )
    return parser


def main() -> int:
    args = _build_arg_parser().parse_args()
    try:
        import rclpy
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
        from unitree_api.msg import Request
    except Exception as exc:
        print(f"ros_request_pub import error: {exc}", file=sys.stderr)
        return 2

    qos = QoSProfile(depth=10)
    qos.durability = DurabilityPolicy.VOLATILE
    qos.reliability = (
        ReliabilityPolicy.BEST_EFFORT
        if args.qos_reliability == "best_effort"
        else ReliabilityPolicy.RELIABLE
    )

    rclpy.init(args=None)
    node = rclpy.create_node("sentinel_request_pub")
    pub = node.create_publisher(Request, args.topic, qos)

    sub_count = 0
    if args.warmup > 0:
        deadline = time.monotonic() + args.warmup
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.01)
            sub_count = pub.get_subscription_count()
            if sub_count > 0:
                break
            time.sleep(0.03)
    sub_count = pub.get_subscription_count()

    msg = Request()
    msg.header.identity.id = int(args.request_id)
    msg.header.identity.api_id = int(args.api_id)
    msg.header.lease.id = 0
    msg.header.policy.priority = int(args.priority)
    msg.header.policy.noreply = bool(args.noreply)
    msg.parameter = str(args.parameter)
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
        f"published={count} subscribers={sub_count} topic={args.topic} "
        f"api_id={args.api_id} request_id={args.request_id}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

