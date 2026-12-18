# Phase 5 lab

Run from the repository root with Docker Desktop Linux containers. Finish builds/tests
first. Do not run inference-server benchmarks at the same time. All result paths below
are new paths; retain previous observations, including unfavorable or failed trials.

```powershell
docker compose -f benchmarks/compose.yaml -p mlsbench build api big
python benchmarks/cluster.py --output benchmarks/results/repeat-cluster.json
```

The driver owns only the guarded `mlsbench` project. It starts/cleans that project,
uses the normal API/real workers, and never resets the development database. Defaults
are three repetitions of both scenarios/all three policies plus three worker-kill trials.
It writes after each trial and stops with diagnostics on failure. The optional forkserver
backend is consistent across policies. Worker UUID prefixes make first-fit order reproducible;
the optional explicit UUID is a lab hook, not a production identity-reuse recommendation.

For isolated controls (run separately):

```powershell
$benchRoot = (Resolve-Path benchmarks).Path
docker compose -f benchmarks/compose.yaml -p mlsbench up -d --wait postgres
docker compose -f benchmarks/compose.yaml -p mlsbench run --rm --no-deps --entrypoint python -v "${benchRoot}:/bench" api /bench/control.py --output /bench/results/repeat-control.json
docker compose -f benchmarks/compose.yaml -p mlsbench run --rm --no-deps --entrypoint python -v "${benchRoot}:/bench" big /bench/startup.py --output /bench/results/repeat-startup.json
docker compose -f benchmarks/compose.yaml -p mlsbench down
```

Unset lab UUID warnings during builds/one-off controls are expected; the cluster driver
sets fresh UUIDs for actual workers. No development services need to be stopped or reset.
`resume_faults.py` records the specific interruption in the published experiment and finishes
fault trials 1/2 in a new artifact after verifying unchanged production source hashes. The
original matrix remains untouched. It is not a general automatic crash-resume mechanism.
Controls use an isolated schema or no database, respectively. The reference recovery
function is a frozen Phase 4 comparator, never imported by application code.

`analyze.py` renders the recorded `phase-5-*` artifacts into Markdown/SVG using Matplotlib
(rendered with 3.11.2). Rendering is optional and separate from runtime dependencies.
See [the report](../docs/verification/phase-5.md) for clock boundaries, hardware,
warmup/reuse controls and limitations. Full observations stay in `results/`.

## Historical Phase 3 selection baseline

The original baseline below describes Phase 3; the Phase 5 lab above supersedes its future-work note.

### Initial placement-decision baseline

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
