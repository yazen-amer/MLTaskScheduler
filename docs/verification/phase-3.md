# Phase 3 verification — December 11, 2026

## Automated checks

```text
Host Python 3.14.4:
.venv\Scripts\pytest.exe -q --basetemp=.test-tmp-p3b --tb=short
42 passed, 8 skipped, 2 warnings in 11.86s

Linux Python 3.12.16 / PostgreSQL 17.12 / PyTorch 2.14.0+cpu:
docker compose --profile test run --build --rm test
52 passed, 1 warning in 57.92s
```

The host skips seven PostgreSQL parametrized test cases and the unavailable torch module.
Its warnings are the existing Starlette httpx deprecation and a sandbox-created pytest cache ACL.
The complete Linux suite has no skips and retains only the dependency deprecation warning.
Ruff lint/format checks pass. Migration/model comparison and upgrade/downgrade regressions pass.

New coverage includes:

- All policies respect CPU, memory, concurrency slots, draining and unsupported GPU requirements.
- Best-fit preserves a large node for a large request on a constructed heterogeneous workload.
- Round-robin wraps, handles a removed cursor node, and persists its position across DB sessions.
- Priorities are honored among feasible work; equal-priority arrival order is preserved.
- Seventy impossible high-priority requests cannot hide a later feasible request before LIMIT 64.
- Each policy handles 24 concurrent submissions/dispatch calls on independent PostgreSQL sessions
  without oversubscribing two heterogeneous workers; counters equal the committed assignments.
- Invalid configuration is rejected and `/v1/scheduling` exposes the active queue contract.
- Previous API, cancellation, result replay, ML execution and resource-release tests still pass.

## Real distributed execution under each policy

Built the Phase 3 execution images and upgraded the existing database to migration 0003. Two
independent CPU worker containers were retained across all policy runs. The scheduler tick rate,
worker capacities, seeded job parameters and queue rules were the same.

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
python scripts/e2e.py --output docs/verification/phase-3-fifo.json

$env:MLS_SCHEDULING_STRATEGY = 'round_robin'
docker compose up -d --no-deps --force-recreate --wait api
python scripts/e2e.py --output docs/verification/phase-3-round-robin.json

$env:MLS_SCHEDULING_STRATEGY = 'resource_aware'
docker compose up -d --no-deps --force-recreate --wait api
Invoke-RestMethod http://127.0.0.1:8000/v1/scheduling
python scripts/e2e.py --output docs/verification/phase-3-resource-aware.json
```

Every E2E run reported PASS: eight real ML jobs, two workers, overlapping child execution across
and within workers, successful training loss reduction, and all used reservations released.
Each run observed a maximum of four API-running jobs. Raw data is retained in the three named JSON
files: [FIFO](phase-3-fifo.json), [round-robin](phase-3-round-robin.json),
[resource-aware](phase-3-resource-aware.json).

These are functional checks, one run per policy, not controlled throughput trials. Initial process
warming differs between runs; API timestamps and raw results must not be cherry-picked into a
speedup comparison. All jobs had the same default priority, and workers had equal declared capacity.
Heterogeneous placement and priority behavior were separately tested against PostgreSQL.

Workers were gracefully stopped after the runs while the API remained available, followed by the
scheduler. No database volume was deleted. The locally running API was last configured resource-aware;
the checked-in Compose default remains FIFO. Recreate it with an explicit policy to reproduce a run.

## Initial decision baseline

`uv run python benchmarks/placement.py` recorded all 45 trial/configuration records with seeds and
host metadata. See [scope, table and reproduction](../../benchmarks/README.md) and
[raw data](../../benchmarks/results/phase-3-placement.json). No SQL/HTTP/queueing/ML execution is
inside this timer. Best-fit is measurably more expensive as a selection function on these snapshots;
end-to-end benefits are unmeasured. The tested packing example is a correctness illustration,
not a throughput experiment.

## Review and remaining limits

The strategy functions return proposals; they do not own state. Dispatch retains worker-before-job
locks, rechecks current reservations, and commits assignment/cursor movement together. All-worker
locks and an O(W) SQL predicate remain scalability limits. The priority index does not prove every
mixed-direction query ordering avoids sorting; EXPLAIN work belongs to later measurement.

Feasibility-before-LIMIT fixes the specific hidden-feasible-row defect, but backfill and strict
priorities can still starve large/low-priority jobs. No aging, preemption, duration estimation,
heartbeat expiry, lease recovery, retries or exactly-once execution was added. Phase 4 remains gated.
