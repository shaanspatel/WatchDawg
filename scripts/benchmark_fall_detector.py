from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sentinel_dog.fall_detection import FallDetector
from sentinel_dog.models import PersonObservation


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Generate simple fall detector benchmark artifact")
    p.add_argument("--input", required=True, help="CSV with timestamp,height,width,centroid_y,motion")
    p.add_argument("--output", required=True, help="Output markdown file")
    return p.parse_args()


def load_observations(path: str) -> list[PersonObservation]:
    rows: list[PersonObservation] = []
    with Path(path).open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(
                PersonObservation(
                    timestamp=float(r["timestamp"]),
                    height=float(r["height"]),
                    width=float(r["width"]),
                    centroid_y=float(r["centroid_y"]),
                    motion=float(r["motion"]),
                )
            )
    return rows


def run_benchmark(observations: list[PersonObservation], iterations: int = 100) -> dict:
    timings_ms = []
    events = 0
    for _ in range(iterations):
        detector = FallDetector(confirm_dwell_sec=30)
        t0 = time.perf_counter()
        for obs in observations:
            events += len(detector.process(obs))
        timings_ms.append((time.perf_counter() - t0) * 1000)

    return {
        "samples": len(observations),
        "iterations": iterations,
        "mean_ms": statistics.mean(timings_ms),
        "p95_ms": sorted(timings_ms)[int(iterations * 0.95) - 1],
        "total_events": events,
    }


def write_markdown(path: str, metrics: dict) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# AMD Benchmark Artifact (Local Proxy)\n",
        "Use this table in slides, and replace with AMD Developer Cloud run numbers if available.\n",
        "\n",
        "| Metric | Value |\n",
        "|---|---:|\n",
        f"| Samples | {metrics['samples']} |\n",
        f"| Iterations | {metrics['iterations']} |\n",
        f"| Mean latency (ms) | {metrics['mean_ms']:.3f} |\n",
        f"| P95 latency (ms) | {metrics['p95_ms']:.3f} |\n",
        f"| Total emitted events | {metrics['total_events']} |\n",
    ]
    out.write_text("".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    obs = load_observations(args.input)
    metrics = run_benchmark(obs)
    write_markdown(args.output, metrics)
    print(f"Wrote benchmark artifact to {args.output}")


if __name__ == "__main__":
    main()
