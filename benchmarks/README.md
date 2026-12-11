# Initial placement-decision baseline

Run `uv run python benchmarks/placement.py`. Defaults: fixed seed 2026, 4/16/64 worker snapshots,
2,000 calls per trial, five trials per policy/configuration, 100 warmup calls, rotated policy order.
All 45 records are retained in `results/phase-3-placement.json`. The script records Python, platform,
processor and logical CPU count. The recorded Windows host is an AMD Ryzen 5 8640HS with 6 cores
and 12 logical processors, Python 3.14.4.

This measures a pure `choose_worker` call over fixed heterogeneous capacity/reservation snapshots.
It does not mutate reservations or simulate job completion. It excludes SQL filtering, locks,
snapshot construction, HTTP, queue wait, interpreter startup, PyTorch and execution. The p95 is
per trial; the report summarizes the median of trial-level quantiles, not a pooled p95.

Initial results (microseconds):

| Worker snapshots | Policy | Median of trial medians | Median of trial p95s |
|---:|---|---:|---:|
| 4 | FIFO | 1.2 | 2.1 |
| 4 | Round-robin | 1.3 | 2.6 |
| 4 | Resource-aware | 3.3 | 5.7 |
| 16 | FIFO | 0.9 | 1.6 |
| 16 | Round-robin | 1.9 | 3.3 |
| 16 | Resource-aware | 9.8 | 16.8 |
| 64 | FIFO | 1.0 | 1.9 |
| 64 | Round-robin | 5.1 | 6.5 |
| 64 | Resource-aware | 35.6 | 61.0 |

Best-fit costs more selection CPU on these inputs because it scores every feasible node. FIFO
usually exits early; round-robin builds a UUID list before its scan. OS/interpreter noise and timer
overhead matter at this scale. The data does not show a distributed throughput improvement or
general policy superiority. Full workload distributions, repeated end-to-end experiments, arrival
control, observed utilization and failure recovery remain Phase 5.
