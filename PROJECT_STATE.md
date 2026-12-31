# Project state

## Resume here

Phases 1-7 are implemented and verified. Phase 7 was approved December 30, 2026.
The written interview package is complete; the interactive mock/learner assessment
is pending user answers. Do not claim the user has passed it.
The user approved Phase 6 on December 19, 2026, with inference server Phase 3.
The user approved Phase 5 on December 15, 2026 (America/New_York), for both projects' next phases.
Repository: https://github.com/yazen-amer/MLTaskScheduler (public when checked December 15);
main tracks origin/main. Repository visibility was not changed by this phase.
Phase 6 source milestone 2efd429; CI/operations follow-ups 25f8af3/b67a309 and DB option fix ff66db1.
Phase 7 source milestone 2eece7c fixes recovery bind exhaustion under worker churn.
CI run 52887761872 passed. See docs/verification/phase-7.md and docs/audit.md.

Read README.md, docs/reliability.md, docs/scheduling.md and docs/decisions.md. Historical execution
and architecture documents are marked with links to superseding contracts. The user studies each
phase at a flexible pace (roughly one to two hours when convenient). Provide feedback on their
explanations; use understanding rather than elapsed study time and do not implement all phases at once.

## Completed work by phase

1. Foundation: persistent typed REST jobs API, migrations, local PostgreSQL/Compose, tests, decisions.
2. Execution: separate scheduler, independent CPU PyTorch workers, resource reservations, real jobs.
3. Placement: FIFO, durable round-robin and resource-aware best-fit, common priorities/backfill,
   infeasible-before-LIMIT fix, concurrency tests and initial pure selection-call baseline.
4. Recovery: durable attempts/leases, sequenced heartbeats, incarnation retirement, bounded retries
   with backoff, stale-result fencing, durable report receipts, submission idempotency, acknowledged
   cancellation, individually terminable children, real pause/kill fault injection and lesson.
5. Measurement: repeated policy and recovery experiments, isolated SQL/startup controls,
   batched recovery reads, optional CPU forkserver, raw results, tables/chart and learning material.
6. Readiness: JSON request/worker logs, per-app Prometheus registry and durable-state gauges,
   optional distinct public bearer token, streamed body limits, bounded database waits,
   hardened containers, pinned images and independent PostgreSQL/CPU end-to-end GitHub CI.
7. Audit/interviews: reproduced/fixed the 66,000-history-worker parameter failure,
   reviewed ownership/security/measurement invariants, documented scaling/SPOFs,
   wrote three supported resume bullets, complete interview prompts/answers and mock.

The user's December 30 request also authorizes inference Phase 4 and one local combined
PDF of all guides. Keep the combined PDF ignored. Both repositories were public when
checked December 30; visibility was not changed by this session. Earlier inference
notes described it as private. Builder: docs/tools/build_study_book.py. Output: output/pdf/.

## Current architecture

- Python/FastAPI + synchronous SQLAlchemy/psycopg, PostgreSQL 17 and Alembic. No Redis: database is
  the durable authority. Internal HTTP clients need no DB credentials. Shared dev token is not auth
  suitable for production tenants. Public API defaults to unauthenticated localhost development;
  MLS_PUBLIC_API_TOKEN optionally protects /v1/* and /metrics. Health remains public.
- Dispatch runs recovery first. Recovery commits separately before round-robin cursor locking.
  Placement then locks cursor (RR only), accepting workers in UUID order, and feasible queued jobs.
  Priority desc/time/UUID, backfill, LIMIT 64. Assignment/reservation/attempt/cursor commit together.
- Every active execution has an Attempt token/number/deadline. Job attempt_count/max_attempts are
  durable (default budget 3, allowed 1-5). Exponential backoff is stored as next_eligible_at.
- Worker UUID is a parent incarnation; restart uses a new one. Heartbeat sequence rejects old reports.
  Actual DB time after row locks decides leases. Retired or expired ownership cannot be revived.
- If a worker deadline OR one attempt lease expires, retire the entire incarnation. Close/release
  its active attempts once; retry eligible work on another live incarnation or fail at budget limit.
- Current-token/live-lease checks guard new completion effects. Canonical accepted-report hashes
  allow identical request replay across attempt changes without another resource release.
- Cancellation: queued/assigned -> cancelled immediately; running -> cancelling until the child is
  stopped/joined and acknowledged, or expiry finalizes cancellation and retires the old incarnation.
- Dedicated children replace the reusable pool for independent termination. Spawn is default;
  optional Linux CPU forkserver preloads imports before registration. Each child writes isolated
  atomic JSON under a temporary directory; no shared result queue. Phase 5 measures startup
  separately, including broker preparation. Only API-published results are durable.
- Optional Idempotency-Key (ASCII, 1-128 chars) plus canonical normalized request hash and a DB unique
  constraint deduplicates concurrent submissions. Keys are global to the local API and retained.
- No exactly-once execution guarantee: old/replacement computation may overlap. Fencing protects
  authoritative results, not external side effects. Built-in workloads have no external effects.

## Main files

- src/mlscheduler/models.py and migrations/versions/0004_recovery.py: attempts, leases, budgets,
  idempotency and cancelling vocabulary. Status column widened; legacy active work blocks upgrade.
- cluster.py: registration/dispatch/claim/completion/heartbeat; recovery.py: locks/reclaim/cancellation.
- clock.py: clock_timestamp after locking, with SQLite test normalization. errors.py: domain errors.
- service.py: canonical submission key/hash, job reads and cancellation delegation.
- execution.py and worker.py: dedicated child lifecycle, cached report, heartbeat guard and cleanup.
- api.py: /v1/jobs/{id}/attempts, idempotency header, heartbeat/recover endpoints and existing APIs.
- config.py and compose.yaml: server TTL/backoff, worker heartbeat/runtime bounds. PyTorch remains
  worker-only, pinned 2.14.0+cpu, tested Linux/Python 3.12.16. Host 3.14.4 is control-plane-only.
- tests/test_recovery.py and tests/test_execution.py: replay, expiry, budgets, cancellation, races,
  independent child cleanup and PostgreSQL lock-wait clock semantics. Prior tests are retained.
- scripts/faults.py: validates Compose/project labels, pauses/resumes and kills actual worker
  containers, verifies replacement success, stale rejection, cancellation and zero reservations.

## Verification

Read docs/verification/phase-4.md and the two phase-4 JSON files beside it.
- Host: 52 passed, 12 skipped, 1 known dependency warning in 17.19 seconds.
- Full Linux/PyTorch/PostgreSQL suite: 66 passed, 1 known warning in 105.33 seconds.
- Real normal execution: 8 ML jobs succeeded on 2 workers with cross/within-worker overlap;
  peak sampled running count 4. All used reservations released.
- Real pause/resume and kill scenarios: each retried to attempt 2 on a different worker and
  succeeded; histories expired/succeeded. Stale completions/retired heartbeats returned 409.
- Running cancellation finished cancelled on attempt 1 after worker acknowledgement.
- Fault evidence contains 10 retained historical/incarnation worker rows, all reservation counters zero.
- Final lab query: 51 succeeded and 2 cancelled jobs, including historical phases; no queued,
  assigned, running or cancelling jobs remained. No volume/data reset occurred.
- Ruff lint/format and documentation links passed. Migration/model drift and downgrade/upgrade tests pass.
- Initial live verification overlapped the test suite with short 10-second leases and hit control
  timeouts; parents stopped children after missing acknowledgements. DB inspection found no blocked
  queries. Serial verification with normal 30-second defaults passed; this is recorded, not hidden.

## Local state and caveats

- API/PostgreSQL remain running. Workers and scheduler were stopped after verification. Start with
  docker compose --profile execution up --build -d --scale worker=2 --wait.
- API uses default 30-second worker/attempt leases and 1-second retry base. No short-test override
  remains. PostgreSQL host port 55432; API 127.0.0.1:8000. Resource reports are RSS, not CPU utilization.
- Upgrade 0004 requires stopping the scheduler and draining Phase 3 workers with the old API available;
  migration refuses active legacy jobs. Existing queued/results survive; legacy workers retire and
  no attempt history is invented. Downgrade deletes Phase 4 history/idempotency data and needs no
  active work. It is not a safe production rollback.
- False failure suspicions under load/clock changes remain possible. A lease does not physically
  stop a paused/partitioned process; current-token publication is fenced. Retry budgets can exhaust
  before successful computation. Impossible resources remain queued.
- One DB/API control plane, all-worker locks, historical-worker scanning, unbounded retention,
  no per-job OS isolation, no tenant/rate/queue admission controls and unbounded retention remain.
  Core base/dependency images are digest-pinned; local built image tags still need source provenance.
- Priority/backfill can starve some jobs. No aging, preemption, GPU execution or GPU simulation.
- Existing Starlette httpx deprecation remains. Pure-torch workers log optional missing-NumPy warning.
  No phase 5 throughput/recovery-SLO claim is supported by one-off functional timing observations.
- Sandbox uv/temp directories use workspace settings. Elevated Git requires command-scoped
  safe.directory=C:/Users/yazee/OneDrive/Desktop/MLTaskScheduler; no global trust setting was changed.
  Use git log for genuine commits. The personal website repository is separate; no website edits
  were part of Phase 4.

## Phase 5 approved and completed

Approved December 15, 2026 by the request to continue both projects. Source milestone efba7ed.
See docs/verification/phase-5.md and benchmarks/results/phase-5-summary.md for actual repeated
measurements, provenance and limitations. Docker tests: 69 passed, existing deprecation warning.
Recovery now batches reads while keeping worker locks; spawn remains default and forkserver is
an opt-in CPU/Linux path used consistently by the final policy matrix. Startup cost is reported.
Lessons and separate answers are in docs/lessons/phase-5*.md. Its Phase 6 gate was approved December 19.
Finalized December 17. All 18 policy trials completed (108/108 jobs succeeded). Recovery has two
valid kill-to-success observations; further attempts retain a Docker engine setup error and a
warmup timeout across a host pause. Do not present three successful recovery timings. See the
verification report and all resumed/abandoned artifacts. Earlier runner cleanup was stopped
before the final single runner; lab containers were removed without touching development data.

The following objectives are retained as the Phase 5 scope:

1. Define workload manifests, arrivals, hardware/resource controls, warmups and repeated trials.
2. Measure throughput, completion latency, queue wait p50/p95, full dispatch decision latency,
   observed utilization, completion rates and recovery timing under consistent conditions.
3. Compare all policies fairly and include dedicated-child startup cost and centralized DB locking.
4. Preserve every raw trial, report unfavorable results and uncertainty, and generate charts/tables.
5. Optimize only evidenced bottlenecks and compare before/after on the same controlled experiment.
6. Test, review, document, create genuine commits, provide the Phase 5 study material and stop.

Ask the user to explain why an expired but mathematically correct result must be rejected, and why
cancellation requires both database intent and process handling. Also ask why fewer SQL calls
do not establish the same proportional improvement in end-to-end scheduler throughput.

## Phase 6 completion and next gate

Approved December 19 and completed with 77 Linux/PostgreSQL/PyTorch tests passing in CI, 61 host tests
passing and 13 host skips, Prometheus config/three rules validated, and GitHub CI verifying eight
real jobs across two worker containers plus auth/metrics/reservation release. The initial CI run
failed because non-root Ruff could not create /app/.ruff_cache; --no-cache fixed that boundary.
Actual CI records and raw logs/stack JSON are in docs/verification/phase-6*. No production-readiness
or performance improvement is claimed from these functional checks. Default leases remain 30s;
CI uses 120s. Operational/security limitations and safe reproduction are in docs/operations.md.

Host .venv has pre-existing filesystem ownership problems; Phase 6 uses ignored .phase6-venv
(Python 3.13.5, no torch extra). Docker tests complete the real CPU and PostgreSQL coverage.

Next, only after approval: Phase 7 correctness/scaling/SPOF audit, evidence-backed resume bullets,
complete interview materials and mock interview. Do not silently begin that final audit phase.

The Phase 5 lab is separate and cleaned up after measurements. Existing development API/DB
were preserved; rebuild the normal Compose services before expecting Phase 5 API/worker changes
there. Workers/scheduler remain stopped. Never reset that database to reproduce the lab.
