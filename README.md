# Distributed ML Workload Scheduler

An incremental systems project: a durable control plane for resource-aware ML execution.
**Phase 1 is implemented. Distributed execution and scheduling are planned, not yet available.**
Jobs submitted today remain queued until cancelled. No benchmark or performance claims exist yet.

## Run locally

Requires Docker Desktop with Linux containers and Docker Compose v2:

```powershell
docker compose up --build -d --wait
Invoke-RestMethod http://localhost:8000/health/ready
```

PostgreSQL starts first, a one-shot Alembic container applies migrations, then the API starts.
The database maps host port 55432 to container port 5432 to avoid typical local PostgreSQL conflicts.
Open [Swagger UI](http://localhost:8000/docs) to inspect the generated API contract.
Ports bind to loopback. Database credentials in Compose are for local development only.

```powershell
$body = '{"kind":"inference","parameters":{"batch_size":32,"iterations":10},"resources":{"cpu":1,"memory_mb":512,"gpu":0},"priority":10}'
$job = Invoke-RestMethod http://localhost:8000/v1/jobs -Method Post -ContentType application/json -Body $body
Invoke-RestMethod "http://localhost:8000/v1/jobs/$($job.id)"
Invoke-RestMethod "http://localhost:8000/v1/jobs/$($job.id)/cancel" -Method Post
```

`docker compose down` stops services and preserves the named database volume. Avoid `down -v`
unless you intend to delete the stored jobs. The Docker image runs the API as a non-root user.

## Develop and test

Python 3.12 is the container target; the package currently permits 3.12–3.14. PyTorch compatibility
will be evaluated when workers are introduced. Install [uv](https://docs.astral.sh/uv/), then:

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

Configuration comes from `MLS_DATABASE_URL`; `.env` is not auto-loaded. Schema changes belong in
new migrations, never runtime `create_all`. Dependencies are locked in `uv.lock`; container base
images use version tags, not immutable digests, so complete bit-for-bit reproducibility is not claimed.

## Architecture

```mermaid
flowchart LR
    Client --> API[FastAPI control plane: implemented]
    API --> DB[(PostgreSQL: implemented)]
    Scheduler[Scheduler process: planned] -. claim and reserve .-> DB
    WorkerA[Worker process A: planned] -. pull assignment and report .-> API
    WorkerB[Worker process B: planned] -. pull assignment and report .-> API
```

PostgreSQL owns job state. A later scheduler will place jobs; independent workers will pull their
assignments through internal API endpoints. PyTorch work runs outside the API process. No existing
scheduling framework will implement placement.

| Capability | Status |
|---|---|
| Validated submit, read, paginated list, queued cancellation | Implemented |
| Durable jobs, explicit migrations, local Compose | Implemented |
| Atomic queued cancellation and ORM version checks | Implemented; not a complete worker fencing protocol |
| Worker execution, resource reservations, three strategies | Phases 2–3 |
| Heartbeats, leases, retries, submission idempotency | Phase 4 |
| Benchmarks, Prometheus, CI, operational hardening | Phases 5–6 |
| Final audit, verified resume bullets, mock interview | Phase 7 |

See [architecture and API contracts](docs/architecture.md), [decision log](docs/decisions.md),
[seven-phase plan](docs/plan.md), [Phase 1 lesson](docs/lessons/phase-1.md),
and [current project state](PROJECT_STATE.md).

## Current limits

There is no authentication, queue admission limit, job execution, running-job cancellation,
worker failure recovery, GPU execution, or production readiness. Workload/resource bounds validate
requests; they do not enforce process memory isolation. Priority is stored but not acted on yet.
Repeated submissions create distinct jobs, even if an earlier response was lost. Do not expose
this local teaching deployment to the internet. Seven phases are review gates rather than a
promise of seven calendar days; credible failure testing and benchmarking may take longer.
