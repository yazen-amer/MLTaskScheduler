# Project state

## Resume here

Phases 1 and 2 are complete and verified. **STOP: Phase 3 requires explicit user approval.**
The user approved Phase 2 and requested a GitHub push plus its study guide on December 3, 2026.
Repository: https://github.com/yazen-amer/MLTaskScheduler (private). `main` tracks `origin/main`.
No phase beyond Phase 2 has been started.

Read `README.md`, `docs/execution.md`, `docs/decisions.md`, and `docs/plan.md` before changing
architecture. `docs/architecture.md` is now labelled as the historical Phase 1 design.
The user reviews and studies each phase for 60-90 minutes; do not implement all remaining phases
in one session. Lessons and separate answers are under `docs/lessons/`.

## Completed phases

- Phase 1: persistent submit/read/list/queued cancellation, database migrations, Compose,
  architecture and API contracts, correctness tests, decision records and lesson.
- Phase 2: worker registration/discovery, separate scheduler and independent worker containers,
  transactional resource reservations, assignment/claim/completion protocol, real CPU PyTorch
  inference and training, bounded child-process concurrency, resource reporting, graceful drain,
  replay-safe live-parent HTTP operations, tests, raw functional evidence and study guide.
- Phases 3-7: not started.

## Architectural decisions

- Python/FastAPI, synchronous SQLAlchemy 2, psycopg, PostgreSQL 17 and Alembic own durable state.
- No Redis yet: polling the database through the API avoids a queue/database dual-write boundary.
- API owns transactions. Scheduler/worker processes communicate through internal HTTP endpoints,
  requiring a shared development token; they need no database credentials.
- Dispatch locks workers in UUID order, then up to 64 oldest queued jobs. It uses basic first-fit
  backfilling within that window. Assignment and CPU/memory/job-slot reservations commit together.
  All-worker locking is intentionally simple and limits scaling. Priority is not used yet.
- Lifecycle: queued -> assigned -> running -> succeeded/failed, or queued -> cancelled.
  Assigned/running cancellation remains 409 until a proper cancellation protocol exists.
- Job ORM version checks remain enabled. Current worker ID and assignment token validate results.
  An identical terminal report has no second capacity-release effect. This is not full lease fencing.
- A fresh worker UUID represents each parent lifetime. The active future map and cached reports
  recover lost HTTP responses while that parent lives. They do not recover parent or machine loss.
- Worker parents use spawned process pools; torch imports only in execution children. CPU threads
  match each job's declared slots. API/scheduler images do not contain torch.
- PyTorch 2.14.0+cpu is locked from the official CPU index. The tested container runtime is Python
  3.12.16. Worker extras install torch for 3.12/3.13; the host 3.14.4 is control-plane-only here.
- CPU inference and full-batch SGD training use bounded seeded generated data. No external dataset,
  model download, persisted model weights, GPU execution or GPU simulation is implemented.

## Current implementation

- `api.py`: public jobs/workers routes and token-protected internal protocol endpoints.
- `cluster.py`: registration, bounded dispatch, claim, completion, reports and drain transactions.
- `models.py`, migration `0002_workers.py`: worker capacity/counters and job execution metadata.
- `scheduler.py`: separate polling entrypoint, `python -m mlscheduler.scheduler`.
- `worker.py`: resource discovery, parent lifecycle, spawned futures, report retries and graceful drain.
- `workloads.py`: CPU MLP inference and training with checksums/loss and actual child execution metadata.
- `client.py`: small internal urllib client with bounded request timeout.
- `Dockerfile`, `compose.yaml`: lightweight runtime, CPU worker and full test targets. The execution
  profile runs a scheduler and supports `--scale worker=2`; workers have 2 CPU/2 GiB container limits.
- `tests/test_cluster.py`: protocol behavior, PostgreSQL concurrent dispatch/completion and upgrade
  from populated Phase 1 schema. `tests/test_workloads.py`: real seeded inference, spawned child,
  real training loss reduction and payload revalidation.
- `scripts/e2e.py`: eight-job real HTTP execution check with raw JSON evidence and overlap assertions.

## Verification

Details: `docs/verification/phase-2.md`; raw results: `docs/verification/phase-2-run.json`.

- Windows/Python 3.14.4: 29 passed, 5 skipped (four PostgreSQL tests and the torch test module).
- Linux/Python 3.12.16 with PostgreSQL 17.12 and torch 2.14.0+cpu: 36 passed, 1 warning.
- Concurrent dispatch from independent PostgreSQL sessions did not overbook worker capacity.
  Twelve repeated completion requests released a reservation only once.
- Existing Phase 1 rows survived the Phase 2 migration; schema drift and migration roundtrip pass.
- Eight real ML jobs succeeded on two independent worker containers. Peak sampled running count
  was four. Raw child intervals show nine cross-worker and five within-worker overlapping pairs.
  All four training jobs reduced loss; all used reservations returned to zero.
- Both workers drained registrations and exited with code zero on controlled SIGTERM while API
  remained running. The scheduler was stopped afterward. API/PostgreSQL remain running locally.
- API dependency inspection returned `torch_in_api=False`. Ruff lint/format checks passed.
- These are functional checks, not a benchmark, speedup, throughput or production reliability claim.

## Known limits and environment notes

- No heartbeat expiry, leases, failure detection, job retries, submission idempotency, capacity
  reclamation after crashes, per-job memory isolation or running cancellation exists yet.
  Abrupt parent loss can strand assigned/running jobs and reservations indefinitely.
- Graceful shutdown needs a reachable API and finite work; Compose allows 90 seconds. Forced kill
  or unexpected process-pool failure can still strand work. Old worker registrations are retained.
- Resource reports contain process-tree RSS and receipt time, not measured CPU utilization or
  per-job peak RAM. RSS may double-count shared pages. cgroup v2 discovery has a documented v1 limit.
- Basic dispatch can starve feasible jobs behind 64 infeasible queued jobs; it locks all workers.
  Phase 3 must define queue fairness/backfill policy and compare strategies without confounding them.
- Public API is unauthenticated. Shared internal token is a known local default, not per-worker
  authorization. Export MLS_CLUSTER_TOKEN before Compose to change it across components.
- GPU requests remain queued. No exactly-once or crash-resilient delivery guarantee is claimed.
- Starlette's httpx TestClient fallback emits one deprecation warning. Worker logs emit an optional
  NumPy initialization warning because pure-torch workloads do not install/use NumPy. Actual tensor
  execution succeeds; reconsider the dependency when NumPy integration is needed.
- PostgreSQL binds host port 55432, container port 5432. API uses 127.0.0.1:8000. The smoke script
  from Phase 1 expects the scheduler stopped to make queued cancellation deterministic.
- Workspace uv caches and explicit pytest temp directories avoid sandbox permissions issues.
  Elevated Git requires command-scoped trust:
  `git -c safe.directory=C:/Users/yazee/OneDrive/Desktop/MLTaskScheduler ...`.
  No global Git trust setting was changed. Use `git log` for genuine incremental history.
- Base images use mutable version tags. Local containers share one physical host; no multi-machine
  scalability claim is supported. No raw Phase 5 benchmark data or resume performance metrics exist.

## Next phase objectives - only after explicit approval

1. Define separate queue ordering and worker-selection interfaces; document baseline/backfill rules.
2. Implement FIFO, round-robin and resource-aware placement with priorities and resource constraints.
3. Test heterogeneous capacity, resource exhaustion, concurrent submissions and fairness edge cases.
4. Resolve or explicitly bound the infeasible-window starvation issue in the policy design.
5. Establish initial reproducible baselines without making unmeasured performance claims.
6. Review, test, document, commit, push if authorized, produce the Phase 3 lesson and stop for approval.

Before advancing, invite the user to explain why assignment/reservation share a transaction, how a
live-parent HTTP replay differs from crash recovery, and why more concurrency may hurt throughput.
