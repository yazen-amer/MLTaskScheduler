"""Initial policy-only decision baseline. No simulated or real job throughput is reported."""

import argparse
import json
import os
import platform
import random
import statistics
from pathlib import Path
from time import perf_counter_ns
from uuid import UUID

from mlscheduler.policies import Capacity, Request, Strategy, choose_worker


def run(iterations=2000, trials=5):
    records = []
    for count in (4, 16, 64):
        rng = random.Random(2026 + count)
        workers = [
            Capacity(
                UUID(int=i + 1),
                rng.choice((2, 4, 8)),
                rng.choice((1024, 2048, 4096)),
                4,
                reserved_cpu=rng.choice((0, 1)),
                reserved_jobs=rng.choice((0, 1)),
            )
            for i in range(count)
        ]
        requests = [
            Request(rng.choice((1, 2, 4)), rng.choice((256, 512, 1024))) for _ in range(iterations)
        ]
        # Rotate order between trials to avoid always measuring one strategy first.
        for trial in range(trials):
            strategies = list(Strategy)
            strategies = strategies[trial % 3 :] + strategies[: trial % 3]
            for strategy in strategies:
                cursor = None
                for request in requests[:100]:
                    selected = choose_worker(request, workers, strategy, cursor)
                    cursor = selected.id if selected else cursor
                samples = []
                for request in requests:
                    start = perf_counter_ns()
                    selected = choose_worker(request, workers, strategy, cursor)
                    samples.append(perf_counter_ns() - start)
                    if strategy == Strategy.ROUND_ROBIN and selected:
                        cursor = selected.id
                ordered = sorted(samples)
                records.append(
                    {
                        "workers": count,
                        "trial": trial,
                        "strategy": strategy.value,
                        "median_ns": statistics.median(samples),
                        "p95_ns": ordered[int(0.95 * (len(ordered) - 1))],
                        "mean_ns": statistics.mean(samples),
                    }
                )
    return {
        "scope": "pure worker-selection call; excludes SQL, HTTP, queueing and execution",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "logical_cpu_count": os.cpu_count(),
        "seed": 2026,
        "iterations_per_trial": iterations,
        "trials_per_configuration": trials,
        "records": records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("benchmarks/results/phase-3-placement.json")
    )
    parser.add_argument("--iterations", type=int, default=2000)
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    if args.iterations < 100 or args.trials < 3:
        parser.error("Use at least 100 iterations and 3 trials")
    evidence = run(args.iterations, args.trials)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"Saved all {len(evidence['records'])} trials to {args.output}")


if __name__ == "__main__":
    main()
