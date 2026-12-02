# Phase 1 verification record

These are actual observed checks from implementation, not scheduler benchmarks. Test runtimes
are recorded only as execution evidence. No throughput or latency improvements are claimed.

## Automated checks

Windows host, CPython 3.14.4:

```text
.venv\Scripts\pytest.exe -q --basetemp=.test-tmp --tb=short
22 passed, 2 skipped, 1 warning in 2.16s
```

The skipped tests require `TEST_DATABASE_URL`. They were subsequently run in Linux against real
PostgreSQL using the complete container suite:

```text
docker compose --profile test run --build --rm test
24 passed, 1 warning in 4.53s
```

Environment: Linux Docker containers, Python 3.12.16, PostgreSQL 17.12. Dependencies are in `uv.lock`.
The warning is Starlette's deprecated `httpx` TestClient fallback. It does not indicate a failing
assertion; migrating the dev dependency to `httpx2` remains a minor maintenance item.

Covered behaviors:

- Durable submit/read/list, pagination and status filtering, correct response codes and Location.
- Valid inference/training contracts; malformed kinds, wrong parameters, out-of-bounds requests,
  unknown fields and non-integer inputs rejected without creating jobs.
- Idempotent queued cancellation, missing jobs, conflicts for other lifecycle states.
- Persistence across application instances; liveness and missing-schema readiness behavior.
- Migration upgrade/downgrade/re-upgrade and schema/model drift comparison.
- Database resource constraints and stale ORM updates following cancellation.
- Real PostgreSQL: 16 cancellation calls across eight threads produce one version increment;
  a stale ORM writer cannot overwrite cancellation.

```text
.venv\Scripts\ruff.exe check .
All checks passed!

.venv\Scripts\ruff.exe format --check .
19 files already formatted

docker compose config --quiet
exit code 0
```

## Deployment and HTTP checks

`docker compose up --build -d --wait` built the frozen Linux runtime, applied migration 0001, and
reported PostgreSQL/API healthy. API port: 127.0.0.1:8000. Database host port: 127.0.0.1:55432.

```text
python scripts\smoke.py --base-url http://127.0.0.1:8000
HTTP lifecycle check passed; persisted job: 8f212708-4ee7-4253-a6a1-0a05eeae157c

docker compose restart api
docker compose up -d --wait
python scripts\smoke.py --base-url http://127.0.0.1:8000 --verify-job 8f212708-4ee7-4253-a6a1-0a05eeae157c
Persistence check passed: 8f212708-4ee7-4253-a6a1-0a05eeae157c
```

The UUID identifies local smoke-test data, not a portable fixture. Rerun the first command to
generate a new job ID on a new installation. This verifies API-restart persistence, not disk-loss
recovery or database failover.

## Problems encountered and disposition

- Default uv cache and pytest temp directories were inaccessible in the sandbox. Workspace uv
  cache settings and an explicit pytest base directory enabled host checks. Running elevated tests
  against sandbox-created temp directories then hit ACL conflicts; the Linux test image avoids this.
- Docker daemon was initially unavailable. Started Docker Desktop; image build/deployment succeeded.
- Host port 5432 had an existing listener and host credentials failed. Project container authentication
  worked directly. Remapped project host access to 55432 without modifying that existing service.
- Initial localhost smoke run stalled; a concurrent restart reset its connection. Explicit IPv4 smoke
  and restart verification passed; the script now defaults to 127.0.0.1.

No critical unresolved Phase 1 implementation issue was identified in the final review. Distributed
execution and recovery are explicitly future phases and were not tested or claimed here.
