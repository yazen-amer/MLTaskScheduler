# Operating the local scheduler

Phase 6 adds observability and deployment safeguards. This remains a single-host laboratory
with one API/database authority. It is not a multi-tenant production service.

## Start and inspect

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
Invoke-RestMethod http://127.0.0.1:8000/health/ready
docker compose logs --tail 30 api scheduler worker
Invoke-WebRequest http://127.0.0.1:8000/metrics
docker compose --profile monitoring up -d prometheus
```

Open Prometheus at `http://127.0.0.1:9090`. Its local data is ephemeral with a 24-hour
retention setting. The optional profile adds no dashboard or external service dependency.
Application containers run non-root with read-only roots, writable temporary storage,
dropped capabilities and no-new-privileges. PostgreSQL retains its writable database volume.
Application Docker logs rotate at `max-size: 10m`, `max-file: 3`; older log records can be lost.
CPU/memory limits cover whole containers; job reservations do not enforce per-job isolation.

## Authentication and configuration

The default is a loopback development API. Set `MLS_PUBLIC_API_TOKEN` to a fresh random secret
of at least 32 characters to protect `/v1/*` and `/metrics` with `Authorization: Bearer ...`.
An unset/empty value disables that optional gate. Health endpoints stay accessible. Internal
routes independently require `X-Cluster-Token`; configure `MLS_CLUSTER_TOKEN` separately and
use distinct secrets. Settings hide sensitive inputs in validation errors and reject API URLs
containing credentials, queries or fragments. Never place tokens in URLs or commit actual secrets.
Secrets in Compose environment variables are still visible to privileged Docker operators.

When enabling the API token, mount a token file into Prometheus and configure its
`authorization.credentials_file` as shown in `monitoring/prometheus.yml`. The default monitoring
profile is for the default local API. A protected API with an unconfigured scraper returns 401;
Prometheus marks the target down. For host scripts send the bearer header explicitly.
Do not expose these HTTP ports to the internet: a real deployment also needs TLS, identity and
tenant authorization, rate/admission limits, secret management and an independent security review.

`MLS_MAX_REQUEST_BYTES` defaults to 16384, bounding both declared and streamed bodies. Oversize
requests return 413. Pagination remains bounded at 200. There is still no bound on durable queue
length or retention; a trusted caller can exhaust database/disk capacity. No request body, token,
query string or raw SQL exception is intentionally emitted by application request logs.

Database connection/pool waits default to three seconds; PostgreSQL statement/lock timeouts default
to 5000/2000 ms. These are per-operation controls, not whole-request deadlines. Configure using
`MLS_DATABASE_POOL_TIMEOUT_SECONDS`, `MLS_DATABASE_STATEMENT_TIMEOUT_MS`, and
`MLS_DATABASE_LOCK_TIMEOUT_MS`. A database error returns sanitized 503 with Retry-After. A lost
commit response has an unknown outcome: retry submissions with the same Idempotency-Key, never
assume 503 means the transaction did not commit. Worker completion replay rules remain unchanged.

## Logs and metrics

API requests have server-generated `X-Request-ID` values, also logged with route template, method,
status and elapsed seconds. JSON worker logs include worker/job IDs and outcomes; those identifiers
belong in logs, not metric labels. Uvicorn access logging is disabled in container commands to avoid
duplicate raw-URL logs. Correlate one API request by ID; worker events use job/worker identity.
This does not implement cross-process distributed tracing or durable audit logging.

`mlscheduler_http_requests_total`, `mlscheduler_http_duration_seconds`,
`mlscheduler_assignments_total` and `mlscheduler_dispatch_duration_seconds` are process-local
counters/histograms. They reset on API restart. Route labels use templates such as
`/v1/jobs/{job_id}`, never actual IDs. Unknown paths share `unmatched`; methods are bounded.
HTTP timing covers the ASGI invocation, including body handling/serialization, not proxy/TCP backlog.

`mlscheduler_jobs` and `mlscheduler_attempts` are database-derived gauges by current state.
`mlscheduler_live_workers` excludes retired/expired incarnations using database time. Reserved slots,
reserved memory bytes and last reported process-tree RSS are separate gauges; none is CPU utilization.
Do not sum these database snapshots across multiple API replicas. This implementation deliberately
uses one Uvicorn process; no Prometheus multiprocess aggregation is configured.
Scrapes query aggregate database state and can contend with application queries. Historical scans
remain unbounded; no monitoring cache or independent metrics database is introduced.

Useful queries:

```promql
sum(rate(mlscheduler_http_requests_total{status=~"5.."}[5m]))
histogram_quantile(0.95, sum by (le, route) (rate(mlscheduler_http_duration_seconds_bucket[5m])))
mlscheduler_jobs{state="queued"}
mlscheduler_live_workers
```

Alerts cover failed scrapes, explicit database scrape failure, and a queue with no live workers.
They are examples without calibrated production thresholds or paging integration. Prometheus `up=1`
means scrape transport worked; `mlscheduler_database_up=0` means its database snapshot failed.

## Failure and maintenance runbook

- Liveness succeeds but readiness fails: check PostgreSQL connectivity and migration 0004. Readiness
  checks schema version and jobs presence; it does not prove usable worker capacity. Run migration
  against the intended database only. Preserve Phase 4's drain-before-upgrade rule for older schemas.
- Queue grows: inspect live workers, declared fit, priorities, retry eligibility and logs. No workers
  after a long host pause is expected: expired incarnations retire. Start new worker processes; do
  not reuse an old worker UUID. Queue capacity metrics do not prove model computation is active.
- 409 completion: current ownership or payload changed. Do not bypass fencing to accept a result.
- 503/database errors: inspect database and bounded wait settings. Increasing timeouts can delay
  failure detection and consume more handler capacity; it is not a substitute for diagnosing locks.
- Planned shutdown: stop the scheduler, drain workers with the API available, then stop workers/API.
  Inspect active jobs and attempts before a schema upgrade. Container stop grace is finite and can
  force termination; leases/retries provide recovery, not guaranteed graceful completion.
- Backup: use PostgreSQL `pg_dump` for the named development database and store the output securely
  outside Git. Test a restore into a separate database before relying on it. Backups, automatic failover,
  disk alerts, retention cleanup and disaster recovery are not implemented or verified by this phase.

## Reproduce verification without modifying development data

```powershell
docker compose -f compose.ci.yaml build api worker test
docker compose -f compose.ci.yaml run --rm test
docker compose -f compose.ci.yaml up -d --wait --scale worker=2 api worker scheduler
docker compose -f compose.ci.yaml run --rm test python scripts/verify_stack.py
docker compose -f compose.ci.yaml down --timeout 30
```

Project `mlsverify` has no host ports and uses a separate tmpfs PostgreSQL database. Tests use unique
schemas. Run full tests before starting execution services so compiler/tests do not starve leases.
CI uses 120-second leases for shared-runner functional checks; ordinary Compose retains 30 seconds.
This is not a recovery benchmark. The GitHub workflow retains logs and raw stack evidence even on failure.

Python/uv/PostgreSQL/Prometheus images are digest-pinned and Python packages use uv.lock.
OS/runtime infrastructure and external package availability can still change;
this is a reproducible build recipe, not a bit-for-bit reproducibility claim.
