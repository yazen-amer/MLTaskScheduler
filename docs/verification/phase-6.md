# Phase 6 verification

Approved December 19, 2026, alongside inference Phase 3. Source milestone `2efd429`, followed
by CI/operations fixes `25f8af3`, `b67a309` and PostgreSQL option preservation `ff66db1`.
No Phase 7 milestone has started.

Implemented: JSON application logs and generated request IDs; bounded-label Prometheus telemetry;
durable-state gauges; optional public bearer authentication distinct from internal credentials;
declared/streamed body limits; sanitized database errors; bounded database waits; migration-aware
readiness; hardened application containers, log rotation and pinned base/database/monitoring images.
See [the runbook](../operations.md) for behavior, reproduction and remaining security/HA limits.

## Actual checks

- [Final CI at ff66db1](https://github.com/yazen-amer/MLTaskScheduler/actions/runs/50521295624)
  passed all stages, including **77 tests**. [Final raw stack](phase-6-final-artifacts/phase-6-stack.json),
  [final service logs](phase-6-final-artifacts/phase-6-services.log),
  [test-count excerpt](phase-6-final-tests.txt) and [run metadata](phase-6-final-ci.json) are retained.

- Host Python 3.13.5: 61 passed, 13 skipped, one existing Starlette/httpx warning, 17.51 seconds.
  This precedes the final additional PostgreSQL case. Skips are not passes.
- Linux/PostgreSQL/PyTorch suite, current source/tests mounted into the dependency image:
  76 passed, one known warning, 110.36 seconds. The later database-option case and seven other
  new checks passed together in Linux: 8 passed, 6.60 seconds.
- The extra PostgreSQL case preserves a temporary search_path while applying server timeouts,
  holds an exclusive table lock, verifies sanitized 503/Retry-After and database_up=0 exposition,
  distinguishes readiness/liveness, then checks recovery after rollback.
- Local Promtool validated the pinned v3.17.0 configuration and three alert rules. Compose/CI
  record its image digest. No calibrated alert thresholds or paging integration are claimed.
- [CI at 25f8af3](https://github.com/yazen-amer/MLTaskScheduler/actions/runs/50519931113)
  passed every stage. [Raw stack evidence](phase-6-artifacts/phase-6-stack.json) contains eight
  successful CPU jobs across two worker hostnames, attempt histories, released reservations and
  authenticated metrics. [Service logs](phase-6-artifacts/phase-6-services.log) are retained.
  These are functional checks, not benchmarks; CI uses 120-second leases, ordinary Compose 30.

The [initial CI run](https://github.com/yazen-amer/MLTaskScheduler/actions/runs/50519596013)
failed because non-root Ruff could not create `/app/.ruff_cache`. CI now disables that cache.
The failed run record remains alongside later passes.

An existing Windows `.venv` denied metadata removal due to filesystem ownership. A fresh ignored
`.phase6-venv` provided host checks without ACL changes. A subsequent native PostgreSQL attempt
stalled before a visible server connection; it was terminated and rerun successfully in Linux.
No test schemas remained in development PostgreSQL afterward. The native connection cause is
undiagnosed; there is no native-PostgreSQL pass claim.

CI uses an isolated `mlsverify` tmpfs database, without development ports/volumes. Development
API/PostgreSQL were preserved. Metrics query the control-plane DB and can contend with it. The
deployment supports one API process; state gauges must not be summed across replicas. Retention,
durable queue size, public rate/tenant controls, TLS, HA, tested backup/restore and per-job isolation
remain limitations. Passing tests does not certify production readiness or race freedom.
