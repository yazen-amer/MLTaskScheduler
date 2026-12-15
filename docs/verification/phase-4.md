# Phase 4 verification — December 14, 2026

Client date is America/New_York; container logs use UTC. These checks establish functional behavior,
not a statistically controlled throughput or recovery-time claim.

## Automated checks

```text
Windows/Python 3.14.4, no worker extra or PostgreSQL test URL:
pytest -q -p no:cacheprovider --basetemp=.test-tmp-p4d --tb=short
52 passed, 12 skipped, 1 warning in 17.19s

Linux/Python 3.12.16, PostgreSQL 17.12, torch 2.14.0+cpu:
docker compose --profile test run --build --rm test
66 passed, 1 warning in 105.33s (0:01:45)
```

Host skips eleven PostgreSQL cases and the unavailable torch module; the full suite has no skips.
The known warning is Starlette's httpx TestClient fallback deprecation. Worker logs also contain
the existing optional NumPy warning; pure-torch computation succeeds. No new dependency was added.
Ruff lint and formatting checks passed, as did migration/model drift and migration roundtrip tests.

Meaningful new coverage:

- Normalized submission keys, conflicting reuse and 24 concurrent duplicate submissions producing
  one job through PostgreSQL uniqueness.
- Heartbeat sequence rejection, expiry without resurrection, worker/attempt lease retirement,
  new-incarnation retry and rejection of a late old result.
- Bounded retry budget, stored backoff, and replay of an already accepted failure while a newer
  attempt owns reservations.
- Queued/assigned cancellation, persistent running intent, acknowledgement/repeated acknowledgement,
  cancellation finalized through expiry without retry, and attempts exposed without tokens.
- Sixteen concurrent recovery calls reclaim one attempt once, with counters conserved.
- Cancel-versus-success concurrency has one valid transaction ordering.
- A completion transaction starts before expiry and waits behind a worker lock until afterward;
  actual database time rejects it, protecting against transaction-start-time validation.
- A spawned stalled child is independently stopped and joined, and worker ownership rejection
  cleans up its child instead of orphaning it.
- Existing scheduling policies, heterogeneous placement, API, stale ORM write and real ML tests pass.

## Real two-worker execution

After the complete suite finished, API default leases were restored to 30 seconds with one-second
retry backoff and workers restarted under fresh incarnations:

```powershell
docker compose up -d --no-deps --force-recreate --wait api
docker compose --profile execution restart worker
python scripts/e2e.py --output docs/verification/phase-4-execution.json
```

Observed PASS: eight real ML jobs succeeded on two workers, with overlapping child compute intervals
across and within workers; all used reservations were released. Highest sampled running count was
four. See [raw execution evidence](phase-4-execution.json). Repeated per-attempt imports are included
in queue-to-completion behavior but excluded from the child's existing compute-only duration field.

## Real fault injection

```powershell
python scripts/faults.py --output docs/verification/phase-4-faults.json
```

The harness validated Compose worker labels and the exact project directory before targeting any
container. It paused one worker, waited for lease recovery, resumed it, then restarted the worker
incarnations and killed the next victim. It submitted real CPU training work rather than replacing
ML execution with sleeps. It also requested cancellation after another real job was claimed.

| Scenario | Verified outcome |
|---|---|
| Pause/resume worker | Replacement succeeded on attempt 2; history expired/succeeded |
| Forced worker kill | Replacement succeeded on attempt 2; history expired/succeeded |
| Old completion after replacement | HTTP 409; current final result/state unchanged |
| Heartbeat from retired incarnation | HTTP 409; no resurrection |
| Running cancellation | Cancelling intent followed by cancelled acknowledgement on attempt 1 |
| Resource accounting after scenarios | CPU, MiB and job-slot counters zero across all ten retained worker rows |

See [raw fault evidence](phase-4-faults.json), including job/attempt records and observed intervals.
The pause and kill runs took about 53.53 and 52.39 seconds respectively from injection through
replacement computation and verification. These each include lease delay, scheduling, child startup,
training and HTTP checks. One observation per scenario does not establish a recovery SLO, percentile,
or optimized performance result.

After the harness, the surviving worker drained and the scheduler stopped while API/PostgreSQL remained
running. The deliberately killed worker remained stopped with exit code 137 and retired ownership.
A final database query reported 51 succeeded and two cancelled jobs including historical phases,
and no nonterminal jobs. The persistent volume was never deleted to make recovery appear successful.

## Incident observed during verification

The first live execution attempt overlapped the full container test suite while using deliberately
short ten-second test leases. HTTP control requests and a monitoring GET timed out. Both parents
stopped children after missing timely heartbeat acknowledgements. Subsequent PostgreSQL inspection
found no blocked queries; the accepted jobs remained durable and eligible for recovery.

Verification was rerun serially using default 30-second leases, and passed. The final lab contained
no stranded accepted jobs. The exact resource contention cause was not isolated, so no claim is made
that a particular optimization fixed it. This demonstrates the false-suspicion/availability trade-off
of short leases under load and is retained as an engineering limitation rather than omitted.

## Reviewed guarantees and remaining limits

Durable job acceptance, attempt budgets, current-live-token publication and replay-safe state
changes are implemented. Duplicate/overlapping computation remains possible. Retiring a worker
does not prove an old process stopped, and expiry-based cancellation is not a physical stop receipt.
All-worker locking, history scanning, retention and public auth/admission remain future hardening
concerns. Dedicated children repeat import costs; Phase 5 must measure them before optimizing.
