# Distributed ML Workload Scheduler

I'm building a scheduler for ML jobs to learn more about distributed systems and ML infrastructure. The idea is to submit inference or training jobs through an API and have a separate scheduler decide which worker should run them based on available resources.

Right now it runs CPU PyTorch workloads across multiple Docker worker containers on one machine. I've added repeated policy and recovery benchmarks, and used those measurements to reduce recovery query overhead.

## What's working

- Job submission, status tracking and cancellation through a FastAPI API
- Persistent job state and resource reservations in PostgreSQL
- Concurrent inference and training jobs across workers
- FIFO, round-robin and resource-aware scheduling, with job priorities
- Worker heartbeats, execution leases and retries with exponential backoff
- Rejection of stale results after a worker loses its lease
- Idempotent job submission and cancellation of running jobs
- Repeated real-worker benchmarks, batched recovery reads and an optional Linux CPU forkserver startup path
- JSON request/worker logs, Prometheus metrics and optional public API authentication
- PostgreSQL and real-worker verification in GitHub Actions, with isolated CI data

## How it works

```mermaid
flowchart LR
    Client --> API[FastAPI]
    API --> DB[(PostgreSQL)]
    Scheduler -->|dispatch| API
    WorkerA[Worker A] -->|claim and report| API
    WorkerB[Worker B] -->|claim and report| API
    WorkerA --> ChildA[PyTorch child processes]
    WorkerB --> ChildB[PyTorch child processes]
```

PostgreSQL is the source of truth for jobs, workers and attempts. The scheduler periodically asks the API to dispatch queued jobs. Assigning a job and reserving its resources happen in the same database transaction.

Workers pull their assignments and spawn separate processes to run PyTorch. This lets a worker run multiple jobs and terminate one without stopping the others. Neither the API nor the scheduler needs PyTorch installed.

If a worker stops responding and its lease expires, its jobs can be retried on another worker. An old worker can't publish a new result using an expired assignment token. This doesn't prevent duplicate computation, but it prevents stale results from overwriting the current job state.

## Running it locally

You'll need Docker Desktop with Linux containers and Docker Compose v2. These examples use PowerShell.

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

The first build downloads the CPU-only PyTorch wheel (around 187 MiB). Allow at least 5 GiB for Docker's VM and images. Each worker has a 2 GiB container memory limit and two CPU slots.

Postgres is exposed locally on port 55432. Alembic runs the migrations before the API starts. You can also try the endpoints in [Swagger UI](http://localhost:8000/docs).

Submit an inference job:

```powershell
$body = '{"kind":"inference","parameters":{"batch_size":32,"iterations":10},"resources":{"cpu":1,"memory_mb":512,"gpu":0},"priority":10}'
$job = Invoke-RestMethod http://localhost:8000/v1/jobs -Method Post -ContentType application/json -Body $body
Invoke-RestMethod "http://localhost:8000/v1/jobs/$($job.id)"
Invoke-RestMethod http://127.0.0.1:8000/v1/workers
```

Keep checking the job URL until it succeeds or fails. Results include the worker hostname, child PID, device, PyTorch version and a checksum or training losses.

For a training job, use this body instead:

```json
{"kind":"training","parameters":{"samples":256,"epochs":20,"seed":3}}
```

To cancel a job, send a POST to `/v1/jobs/{id}/cancel`. Running jobs go through a cancelling state until the worker acknowledges the stop or ownership expires.

Use an optional `Idempotency-Key` header when retrying submissions. Reusing the same key and normalized request returns the original job; using it with a different request returns 409. The default retry budget is three attempts (configurable from 1 to 5). Attempt history is available at `GET /v1/jobs/{id}/attempts`.

To stop everything:

```powershell
docker compose down
```

Don't add `-v` unless you want to delete the database volume.

## Scheduling policies

- **FIFO:** picks the first worker that has enough capacity.
- **Round-robin:** rotates through eligible workers. The cursor is stored in Postgres.
- **Resource-aware:** uses best-fit packing based on remaining CPU and memory reservations.

All three process jobs by descending priority, then FIFO within a priority level. Jobs that can't fit on any worker are filtered before the dispatch batch limit, so they don't block smaller jobs behind them.

To switch policies:

```powershell
$env:MLS_SCHEDULING_STRATEGY = 'round_robin' # fifo, round_robin, resource_aware
docker compose up -d --no-deps --force-recreate --wait api
Invoke-RestMethod http://127.0.0.1:8000/v1/scheduling
```

FIFO is the default.

## Tests and benchmarks

The latest Linux CI run passed 77 tests, including PostgreSQL concurrency tests and real PyTorch execution. CI also checks an authenticated API with two independent workers. See [Phase 6 verification](docs/verification/phase-6.md).

```powershell
docker compose --profile test run --build --rm test
```

There are also two scripts for checking the running system:

```powershell
python scripts/e2e.py
docker compose logs --tail 30 scheduler worker
```

The end-to-end test submits eight ML jobs and checks that execution overlaps across and within workers, and that resource reservations are released. The latest run had four jobs running concurrently at the highest sampled point. [Raw results](docs/verification/phase-4-execution.json).

```powershell
python scripts/faults.py
```

Run the fault script separately, with no unrelated jobs running. It deliberately pauses and kills worker containers. In the latest run, both interrupted jobs succeeded on another worker on their second attempt. Stale completions were rejected and reservations were released. [Raw fault results](docs/verification/phase-4-faults.json).

I've also measured the cost of worker selection for each policy at 4, 16 and 64 workers:

```powershell
uv run python benchmarks/placement.py
```

[Initial benchmark results](benchmarks/results/phase-3-placement.json). These only measure the selection function, not database access, network overhead or job execution. Phase 5 now records finite-batch throughput, queue wait, completion latency, dispatch cost and coarse CPU/memory observations. The [full trial tables and chart](benchmarks/results/phase-5-summary.md) keep all results and explain the limits. These small local trials do not establish a universal policy winner.

## Local development

Install [uv](https://docs.astral.sh/uv/). Python 3.12 is the tested container version. The API supports 3.12–3.14, but the worker extra supports 3.12/3.13.

```powershell
$env:UV_CACHE_DIR = Join-Path $PWD '.uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $PWD '.uv-python'
uv sync --frozen
uv run pytest -q --basetemp=.test-tmp
uv run ruff check .
uv run ruff format --check .
```

For PostgreSQL tests, start the Compose database and set:

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://scheduler:scheduler@localhost:55432/scheduler'
uv run pytest -q --basetemp=.test-tmp
```

Use a development database only. Tests create and clean up temporary schemas. Without this variable, PostgreSQL tests are skipped. For local ML tests, use `uv sync --python 3.12 --extra worker`; otherwise tests requiring torch skip. Docker is the easiest way to run everything.

To run the API on the host:

```powershell
$env:MLS_DATABASE_URL = 'postgresql+psycopg://scheduler:scheduler@localhost:55432/scheduler'
uv run alembic upgrade head
uv run uvicorn mlscheduler.api:create_app --factory --port 8001
```

For the HTTP persistence smoke test, stop the scheduler first and run `uv run python scripts/smoke.py`. After restarting the API, use `uv run python scripts/smoke.py --verify-job <UUID>` with the printed job ID.

Configuration is described in [execution.md](docs/execution.md). Set `MLS_CLUSTER_TOKEN` before starting Compose to override the shared local development token. Python doesn't automatically load .env files. Keep schema changes in Alembic migrations.

If upgrading an existing Phase 3 database, stop the scheduler and let active jobs drain while the old API is still available before stopping workers and upgrading. Migration 0004 refuses active legacy jobs. See [reliability.md](docs/reliability.md) for details.

## Limitations / next steps

This is still a local project, not a production-ready scheduler.

- CPU only. GPU requests currently have no eligible workers.
- One API and database, so both are single points of failure.
- Resource reservations aren't actual utilization measurements, and limits apply to the whole worker container rather than individual jobs.
- Retries don't guarantee exactly-once execution. Old and replacement processes can overlap.
- Priority scheduling can starve jobs, and infeasible jobs can stay queued indefinitely.
- Short leases can cause false failure detection under load. Starting a new Python/PyTorch process for each attempt also has a cost.
- Optional shared bearer authentication protects public routes and metrics. Defaults remain loopback development access; there is no tenant authorization or per-user rate limit.

The policy comparisons and two targeted changes are in Phase 5. Phase 6 adds monitoring, CI and deployment safeguards. Recovery still locks all workers, and process startup still matters. The default worker uses spawn. Final audit and interview preparation are next, pending Phase 7 approval.

## More docs

- [Scheduling](docs/scheduling.md)
- [Execution](docs/execution.md)
- [Failure recovery and guarantees](docs/reliability.md)
- [Initial architecture](docs/architecture.md)
- [Design decisions](docs/decisions.md)
- [Project plan](docs/plan.md)
- [Phase 5 benchmark lab](benchmarks/README.md)
- [Phase 5 study guide](docs/lessons/phase-5.md) and [separate answers](docs/lessons/phase-5-answers.md)
- [Operations, metrics and security limits](docs/operations.md)
- [Phase 6 study guide](docs/lessons/phase-6.md) and [separate answers](docs/lessons/phase-6-answers.md)

For local monitoring, rebuild the API and run `docker compose --profile monitoring up -d prometheus`.
Prometheus binds `127.0.0.1:9090`. If enabling `MLS_PUBLIC_API_TOKEN`, configure the scraper's bearer
token file as described in the runbook. Request bodies are limited to 16 KiB by default.

On this Windows workspace, an older `.venv` has a different filesystem owner. If uv reports access
denied, use `$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.phase6-venv'` before `uv sync --frozen`.
