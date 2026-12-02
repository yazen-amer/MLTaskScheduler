# Project state

## Resume here

Phase 1 implementation and verification are complete. **STOP: Phase 2 requires explicit user
approval.** The initial workspace was empty and was not a Git repository. A local `main` repository
has been initialized. At the user's subsequent request, the private GitHub repository
https://github.com/yazen-amer/MLTaskScheduler was created and Phase 1 was pushed to `main`.
`origin` points to that repository and local `main` tracks `origin/main`.

Read `README.md`, `docs/architecture.md`, `docs/decisions.md`, and `docs/plan.md` before changing
architecture. The phase lesson is `docs/lessons/phase-1.md`, with separate answers beside it.
The user wants to review and understand the system; do not implement all phases in one session.

## Completed phases

- Phase 1: architecture, realistic scope, technology evaluation, API and lifecycle design,
  persistent submit/read/list/queued cancellation, migrations, Docker Compose, architecture and
  sequence diagrams, correctness tests, local HTTP verification, and a 75–85 minute lesson.
- Phases 2–7: not started.

## Architectural decisions

- Python/FastAPI control plane, SQLAlchemy 2 synchronous sessions, psycopg, PostgreSQL 17, Alembic.
- PostgreSQL owns durable state. Defer Redis pending measured need; avoid dual-write complexity.
- One transaction per service write. Cancellation checks queued status atomically and increments
  version. ORM flushes use optimistic version checks; bulk SQL must enforce predicates explicitly.
- Independent scheduler and worker processes are planned, not implemented. No existing scheduling
  framework. Built-in bounded PyTorch CPU workloads begin in Phase 2.
- Container target Python 3.12; current local host is Python 3.14.4. GPU simulation will be explicitly
  labelled; there is no GPU execution today.
- Future leases and attempt tokens target bounded at-least-once delivery; exactly-once execution
  is not claimed. Current submission retries can create duplicate jobs.

## Current implementation

- `src/mlscheduler/api.py`: app factory, validated public routes, health probes, per-request sessions.
- `schemas.py`: strict bounded inference/training submissions, declared resources and priority.
- `models.py`: jobs table, checks, queue index, version counter. Other lifecycle states are vocabulary
  only; no public transition to running/succeeded/failed exists yet.
- `service.py`: commit-before-success submission, reads, bounded listing, atomic queued cancellation.
- `migrations/`: frozen initial schema and explicit upgrade/downgrade.
- `Dockerfile`, `compose.yaml`: PostgreSQL, one-shot migration, non-root API, optional test image.
- `tests/`: API behavior, migrations/drift, persistence, stale ORM writes, PostgreSQL contention.
- `scripts/smoke.py`: real HTTP lifecycle and post-restart persistence check.

## Verification

See `docs/verification/phase-1.md` for commands and recorded results.

- Windows/Python 3.14.4: **22 passed, 2 PostgreSQL tests explicitly skipped** without database URL.
- Linux/Python 3.12.16 and PostgreSQL 17.12: **24 passed**, including 16 concurrent cancellation
  requests from eight threads and stale ORM protection against cancellation.
- Ruff lint and formatting checks passed for all 19 Python files.
- Compose configuration validated. Both API and PostgreSQL containers reported healthy; migration
  container exited successfully. Frozen dependency installation succeeded in the Linux image.
- Real HTTP submit/read/cancel/repeated-cancel check passed. The cancelled job remained readable
  with version 2 after restarting the API. No scheduler performance measurements were made.

## Environment and unresolved issues

- Docker Desktop initially was stopped; it was started for verification. Local project containers
  remain running. Stop with `docker compose down` to preserve the database volume.
- An existing host listener interfered with port 5432. Project PostgreSQL now binds
  `127.0.0.1:55432`; container connections continue to use `postgres:5432`.
- The smoke script defaults to IPv4 loopback. An earlier localhost run stalled and was interrupted
  by the API restart; the explicit IPv4 lifecycle and restart checks passed.
- Sandbox caches/temp directory permissions differ between ordinary and elevated host runs. Use
  workspace uv cache settings from README; the container test runner avoids host temp ACL conflicts.
- Git metadata was initialized by the sandbox account. Elevated Git commands required the
  command-scoped setting `git -c safe.directory=C:/Users/yazee/OneDrive/Desktop/MLTaskScheduler ...`.
  No global trust configuration was changed. Implementation commit: `6b8b013`; use `git log` for
  the complete genuine history including the subsequent lesson/state commit.
- One dependency warning remains: Starlette deprecates its `httpx` TestClient fallback in favor of
  `httpx2`. Current tests pass; update the test dependency after checking its supported versions.
- No workers, scheduling, runtime resource enforcement, retries, submission idempotency,
  authentication, queue admission control, metrics, CI, or benchmark results exist yet.
- Base images use mutable version tags. SQLite does not prove PostgreSQL concurrency semantics.
- Running-job cancellation intentionally returns 409 until an execution cancellation protocol exists.

## Next phase objectives — only after explicit approval

1. Confirm PyTorch CPU dependency and container compatibility without adding it to the lightweight API.
2. Add worker model, registration, resource discovery, and internal assignment/reporting contracts.
3. Implement separate scheduler and independent worker entrypoints with basic safe capacity accounting.
4. Execute bounded seeded inference and lightweight training in worker child processes.
5. Run two independent worker containers, demonstrate parallel end-to-end completion, test meaningful
   behavior, and document the temporary pre-Phase-4 recovery limitations.
6. Review, commit genuine work, write the Phase 2 lesson and separate answers, and stop for approval.

Before advancing, invite the user to explain PostgreSQL authority, atomic cancellation, and the
commit/response failure window in their own words. Provide feedback on their understanding.
