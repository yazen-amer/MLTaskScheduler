# Distributed ML Workload Scheduler

An incremental systems project: a durable control plane for resource-aware ML execution.
**Phases 1-4 are implemented:** persistent job APIs and genuine distributed CPU PyTorch execution.
A separate scheduler places work; independent worker containers run inference and lightweight training.
FIFO, round-robin and resource-aware placement are available with priority ordering. Heartbeat/attempt leases, bounded retries, stale-report fencing, submission idempotency and running cancellation are implemented. Initial selection-call timings are recorded without throughput or speedup claims.

## Run locally

Requires Docker Desktop with Linux containers and Docker Compose v2:

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

PostgreSQL starts first, a one-shot Alembic container applies migrations, then the API starts.
The database maps host port 55432 to container port 5432 to avoid typical local PostgreSQL conflicts.
Open [Swagger UI](http://localhost:8000/docs) to inspect the generated API contract.
Ports bind to loopback. Database credentials in Compose are for local development only.
The first worker build downloads a roughly 187 MiB CPU-only PyTorch wheel. Allow at least 5 GiB
for Docker's VM and images; two workers each have a 2 GiB container memory limit and two CPU slots.

```powershell
$body = '{"kind":"inference","parameters":{"batch_size":32,"iterations":10},"resources":{"cpu":1,"memory_mb":512,"gpu":0},"priority":10}'
$job = Invoke-RestMethod http://localhost:8000/v1/jobs -Method Post -ContentType application/json -Body $body
Invoke-RestMethod "http://localhost:8000/v1/jobs/$($job.id)"
Invoke-RestMethod http://127.0.0.1:8000/v1/workers
```

Poll the job URL until `succeeded` or `failed`; successful jobs contain a result with worker hostname,
child PID, CPU device, PyTorch version, and checksum or training losses. To submit training, use
`{"kind":"training","parameters":{"samples":256,"epochs":20,"seed":3}}`.
Cancellation (`POST /v1/jobs/{id}/cancel`) stops queued/assigned work immediately. Running work becomes `cancelling` until its child is stopped and acknowledged or its ownership expires.

Verify distributed execution, within-worker concurrency, and reservation release:

```powershell
python scripts/e2e.py
docker compose logs --tail 30 scheduler worker
```

The E2E check submits eight genuine ML jobs and saves raw evidence under `.test-tmp-e2e/`.
It checks overlapping child execution intervals both across workers and within one worker;
this is a functional concurrency check, not a scheduler speedup benchmark.

`docker compose down` stops services and preserves the named database volume. Avoid `down -v`
unless you intend to delete the stored jobs. The Docker image runs the API as a non-root user.

## Develop and test

Python 3.12 is the tested container target. The API permits 3.12–3.14; this project's worker extra
installs PyTorch on 3.12/3.13 only. Prefer Docker for all ML tests. Install [uv](https://docs.astral.sh/uv/), then:

```powershell
$env:UV_CACHE_DIR = Join-Path $PWD '.uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $PWD '.uv-python'
uv sync --frozen
uv run pytest -q --basetemp=.test-tmp
uv run ruff check .
uv run ruff format --check .
```

PostgreSQL tests use a uniquely named temporary schema and clean it afterward. Point only at a
development database where the user can create schemas; these tests are never for production.
With Compose's database running:

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://scheduler:scheduler@localhost:55432/scheduler'
uv run pytest -q --basetemp=.test-tmp
```

Without that variable, PostgreSQL tests explicitly skip; SQLite tests do not prove PostgreSQL
locking semantics. To run the API on the host against Compose PostgreSQL:

```powershell
$env:MLS_DATABASE_URL = 'postgresql+psycopg://scheduler:scheduler@localhost:55432/scheduler'
uv run alembic upgrade head
uv run uvicorn mlscheduler.api:create_app --factory --port 8001
```

Alternatively, run the entire test suite in Linux/Python 3.12 with PostgreSQL automatically configured:

```powershell
docker compose --profile test run --build --rm test
```

Run a real HTTP lifecycle check with `uv run python scripts/smoke.py`. Its printed job ID can be
checked after restarting the API using `uv run python scripts/smoke.py --verify-job <UUID>`.
That Phase 1 check expects the scheduler to be stopped so queued cancellation cannot race dispatch.
Host ML tests require `uv sync --python 3.12 --extra worker` and a matching Python installation;
they explicitly skip without torch. The container test target runs them with the CPU worker extra.

Configuration uses `MLS_DATABASE_URL`, `MLS_API_URL`, `MLS_CLUSTER_TOKEN` and worker settings described
in [execution contracts](docs/execution.md). Internal endpoints require a shared development token.
Export `MLS_CLUSTER_TOKEN` before launching Compose to override its known local default on all three
components. Python does not auto-load `.env`; Compose's own variable interpolation does.
Schema changes belong in
new migrations, never runtime `create_all`. Dependencies are locked in `uv.lock`; container base
images use version tags, not immutable digests, so complete bit-for-bit reproducibility is not claimed.

## Architecture

```mermaid
flowchart LR
    Client --> API[FastAPI control plane: implemented]
    API --> DB[(PostgreSQL: implemented)]
    Scheduler[Scheduler process] -->|dispatch tick| API
    WorkerA[Worker parent A] -->|claim and report| API
    WorkerB[Worker parent B] -->|claim and report| API
    WorkerA --> ChildA[Spawned CPU PyTorch children]
    WorkerB --> ChildB[Spawned CPU PyTorch children]
```

PostgreSQL owns state. The scheduler's dispatch tick asks the API to assign jobs and reserve worker
capacity in one transaction. Worker parents pull their assignments and run PyTorch in spawned child
processes. API and scheduler images contain no PyTorch. The scheduling implementation is original.

| Capability | Status |
|---|---|
| Validated submit, read, paginated list, queued cancellation | Implemented |
| Durable jobs, explicit migrations, local Compose | Implemented |
| Atomic queued cancellation and ORM version checks | Implemented; not a complete worker fencing protocol |
| Independent CPU workers, reservations, real inference/training | Implemented in Phase 2 |
| FIFO/round-robin/resource-aware placement and priorities | Implemented in Phase 3 |
| Heartbeats, leases, bounded retries, idempotency and cancellation | Implemented in Phase 4 |
| Benchmarks, Prometheus, CI, operational hardening | Phases 5–6 |
| Final audit, verified resume bullets, mock interview | Phase 7 |

See [reliability and delivery guarantees](docs/reliability.md), [current scheduling contracts](docs/scheduling.md), [execution contracts](docs/execution.md), [Phase 1 architecture](docs/architecture.md),
[decision log](docs/decisions.md), [seven-phase plan](docs/plan.md),
[Phase 1 lesson](docs/lessons/phase-1.md), [Phase 2 study guide](docs/lessons/phase-2.md), [Phase 3 study guide](docs/lessons/phase-3.md), [Phase 4 study guide](docs/lessons/phase-4.md),
and [current project state](PROJECT_STATE.md).

## Current limits

Public APIs remain unauthenticated; the shared internal token is a local development boundary,
not per-worker authorization. Priority/backfill can starve some requests, and GPU requests have
no eligible worker. The database and API are single points of failure. Container limits apply to
whole workers, not individual jobs. Resource reservations are not measured CPU utilization.

Recovery provides durable attempts and bounded retries, not exactly-once execution. Paused or
partitioned old children can overlap replacement computation; current live-token checks fence their
results. Retry budgets can fail a job without successful execution, and infeasible work can stay
queued indefinitely. False suspicions are possible under load. Dedicated children allow independent
cancellation but repeat Python/torch startup; full end-to-end benchmarking remains Phase 5.

## Select a scheduling policy

```powershell
$env:MLS_SCHEDULING_STRATEGY = 'round_robin' # fifo (default), round_robin, resource_aware
docker compose up -d --no-deps --force-recreate --wait api
Invoke-RestMethod http://127.0.0.1:8000/v1/scheduling
uv run python benchmarks/placement.py
```

The API owns policy configuration. All policies use priority descending and FIFO within a priority
class, with the same resource feasibility and backfill rules. Round-robin's cursor persists in
PostgreSQL. Resource-aware placement packs by normalized residual CPU/memory; it uses reservations,
not measured utilization or estimated job duration. Feasibility is filtered before the batch limit.

[Initial raw decision timings](benchmarks/results/phase-3-placement.json) cover five trials at 4/16/64
worker snapshots per policy. Best-fit costs more selection CPU in this baseline. The measurement
excludes SQL, HTTP, queueing and ML execution; throughput benefits have not been established.

## Phase 4: recovery and idempotency

Before upgrading from Phase 3, stop the scheduler and drain old workers while their API is available.
Migration 0004 refuses active legacy work and retires old registrations without inventing attempt history.

```powershell
docker compose --profile execution stop scheduler
docker compose --profile execution stop worker
docker compose --profile execution up --build -d --scale worker=2 --wait
```

Use a stable optional `Idempotency-Key` header when retrying submission. Same normalized request/key
returns the original job; conflicting reuse is 409. Without a key, each submission is distinct.
`max_attempts` defaults to 3 (allowed 1?5). Inspect `GET /v1/jobs/{id}/attempts` for durable history.

```powershell
$headers = @{ 'Idempotency-Key' = 'my-inference-001' }
Invoke-RestMethod http://127.0.0.1:8000/v1/jobs -Method Post -Headers $headers -ContentType application/json -Body '{"kind":"inference","max_attempts":3}'
# Run serially, with no unrelated jobs in this lab. This deliberately pauses/kills its workers:
python scripts/faults.py
```

Read [the full reliability contract](docs/reliability.md) for cancellation acknowledgement, time
semantics, retry/backoff rules, actual guarantees and short-lease false-suspicion limits.
