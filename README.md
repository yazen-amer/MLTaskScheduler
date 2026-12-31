# ML Task Scheduler

A small distributed scheduler for PyTorch inference and training jobs. I started this project to learn how a scheduler assigns work, tracks resources and handles worker failures.

The current setup runs on one machine using Docker. The workers run independently, but share the same API and PostgreSQL database. All ML workloads are CPU-only.

## How it works

```mermaid
flowchart LR
    Client --> API[FastAPI]
    API --> DB[(PostgreSQL)]
    Scheduler -->|dispatch| API
    WorkerA[Worker A] -->|claim and report| API
    WorkerB[Worker B] -->|claim and report| API
    WorkerA --> ChildA[PyTorch processes]
    WorkerB --> ChildB[PyTorch processes]
```

A submitted job is stored in Postgres with its requested CPU and memory. The scheduler polls the API for work to dispatch. Worker selection and resource reservation happen in the same transaction, so two dispatch requests can't reserve the same capacity.

There are three placement policies in [policies.py](src/mlscheduler/policies.py):

- FIFO: use the first worker with enough available capacity.
- Round-robin: rotate through eligible workers.
- Resource-aware: choose a worker where the job leaves the least combined fraction of unused CPU and memory.

Jobs are considered in priority order, then submission order. Jobs that don't fit are skipped so they don't block smaller jobs.

Workers run each attempt in a separate process. This allows a running job to be cancelled without killing the other jobs on that worker. The API and scheduler don't need PyTorch installed.

An attempt has a lease that is renewed through heartbeats. If a worker stops responding, its active jobs can be retried elsewhere. A new attempt gets a new token, so a late result from the old worker can't overwrite the current result. The old process might still be running, though; this is not an exactly-once execution guarantee.

## Run locally

Requires Docker with Linux containers and Compose v2. Commands below use PowerShell.

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

The initial build downloads CPU PyTorch. Allow at least 5 GiB for Docker. The API is at [localhost:8000/docs](http://localhost:8000/docs) and Postgres listens on host port 55432. Migrations run before the API starts.

Submit an inference job and check its status:

```powershell
$body = '{"kind":"inference","parameters":{"batch_size":32,"iterations":10},"resources":{"cpu":1,"memory_mb":512,"gpu":0},"priority":10}'
$job = Invoke-RestMethod http://localhost:8000/v1/jobs -Method Post -ContentType application/json -Body $body
Invoke-RestMethod "http://localhost:8000/v1/jobs/$($job.id)"
Invoke-RestMethod http://localhost:8000/v1/workers
```

Poll the job URL until it finishes. To try training, submit a body such as `{"kind":"training","parameters":{"samples":256,"epochs":20,"seed":3}}`.

Use POST `/v1/jobs/{id}/cancel` to cancel a job and GET `/v1/jobs/{id}/attempts` to inspect its attempts. An optional `Idempotency-Key` header lets a client retry submission without creating another job.

FIFO is the default. To switch policies:

```powershell
$env:MLS_SCHEDULING_STRATEGY = 'resource_aware' # fifo, round_robin, resource_aware
docker compose up -d --no-deps --force-recreate --wait api
```

Stop with `docker compose down`. Don't add `-v` unless you want to delete the database.

## Testing and measurements

```powershell
docker compose --profile test run --build --rm test
python scripts/e2e.py
```

The latest recorded Linux CI run passed 77 tests. In the end-to-end execution test, all eight jobs ran successfully across two workers, with a peak of four simultaneously running jobs observed in the samples.

`python scripts/faults.py` tests recovery by pausing and killing actual worker containers. Run this separately without unrelated jobs running. Both interrupted jobs in the recorded run succeeded on their second attempt and the old results were rejected.

One bottleneck in recovery was querying the database separately for each worker. Grouping those reads reduced the SQL calls from 130 to 3 with 128 idle worker records. Recovery still locks and scans workers, so this is an improvement to one part of the control plane, not a 43x throughput claim.

The placement experiments also compared six-job workloads across two workers. Resource-aware placement had the highest median throughput in the tested homogeneous and mixed workloads, but the trials were small and startup time varied. There isn't enough evidence to say it is always the best policy.

- [Policy and recovery benchmarks (all trials)](benchmarks/results/phase-5-summary.md)
- [End-to-end results](docs/verification/phase-4-execution.json) and [fault results](docs/verification/phase-4-faults.json)
- [Latest CI and verification notes](docs/verification/phase-7.md)

## Where to start in the code

- [cluster.py](src/mlscheduler/cluster.py): registration, dispatch, claims and completion
- [policies.py](src/mlscheduler/policies.py): worker selection
- [recovery.py](src/mlscheduler/recovery.py): expired attempts, retries and cancellation
- [worker.py](src/mlscheduler/worker.py) and [execution.py](src/mlscheduler/execution.py): running and stopping jobs

For development outside Docker, use [uv](https://docs.astral.sh/uv/) (Python 3.12 is the container version).

```powershell
uv sync --frozen
uv run pytest -q
uv run ruff check .
```

Set `TEST_DATABASE_URL` to a development PostgreSQL instance to include database tests. Install the worker extra with `uv sync --python 3.12 --extra worker` for local PyTorch tests. Otherwise some tests are skipped. Docker is the easiest way to run the full suite.

For configuration, see [execution](docs/execution.md), [scheduling](docs/scheduling.md), [recovery](docs/reliability.md) and [operations](docs/operations.md). The operations notes also cover optional API authentication, Prometheus, and database setup/upgrade details.

## Current limitations

- No GPU support or arbitrary user-uploaded workloads.
- CPU and memory reservations are accounting limits, not per-job OS isolation or measurements of actual usage.
- The API and database are single points of failure. This is a local development system, not a multi-tenant deployment.
- Priorities can cause starvation, and jobs that never fit can remain queued indefinitely.
- Lease expiry under heavy load can trigger unnecessary retries. Starting PyTorch in a separate process also takes time.

This is an AI-assisted learning project. The [working notes](PROJECT_STATE.md), [design decisions](docs/decisions.md), [roadmap](docs/plan.md) and [study exercises](docs/lessons/) document the incremental implementation and topics to review. The benchmark results and verification records are kept in the repository, including unsuccessful trials.

The final audit found and fixed a recovery query that could fail after enough worker
churn. The [audit](docs/audit.md) covers that bug, scaling limits and resume evidence.
The [interview guide](docs/lessons/interview-guide.md) and
[mock questions](docs/lessons/mock-interview.md) cover all seven phases.
