# Phase 2 verification record

Implemented and reviewed on December 3, 2026 (America/New_York). Container logs and Unix timestamps
use their own UTC representation. These are functional correctness results, not scheduler benchmarks.

## Automated checks

Host CPython 3.14.4, no worker extra installed:

```text
.venv\Scripts\pytest.exe -q --basetemp=.test-tmp-p2c --tb=short
29 passed, 5 skipped, 1 warning in 6.41s
```

Four PostgreSQL tests skipped without `TEST_DATABASE_URL`; the torch test module skipped without
torch. Host-only results therefore do not validate ML execution or PostgreSQL locking.

Complete Linux run, Python 3.12.16, PostgreSQL 17.12, torch 2.14.0+cpu:

```text
docker compose --profile test run --build --rm test
36 passed, 1 warning in 89.47s (0:01:29)
```

Tests include Phase 1 regressions plus:

- Same-ID/same-payload worker registration, changed-payload conflict, missing worker and token rejection.
- Resource reporting and drain admission flag.
- Capacity-bounded dispatch, replayed claim, owner/token checks, successful and failed completion.
- Identical terminal report replay without a second release; changed terminal payload conflict.
- GPU requests remaining queued and drained workers receiving no new work.
- Invalid result/outcome combinations rejected at the API boundary.
- Real PostgreSQL: 12 dispatch calls across six threads place only two jobs on a two-slot worker;
  12 duplicate completion calls release only one job's CPU/memory/slot reservation.
- Populated Phase 1 schema upgrades preserving its queued job; migration/model drift checks pass.
- Real spawned-child CPU inference, deterministic checksum under a fixed seed/runtime, actual
  gradient-based training with lower final loss, and child-side request validation.

Ruff lint and formatting checks pass. Compose builds the frozen lockfile and successfully upgrades
the existing local Phase 1 database to migration 0002 without deleting its jobs.

## Independent-worker end-to-end execution

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
python scripts/e2e.py --output docs/verification/phase-2-run.json
```

Observed output:

```text
PASS: 8 real ML jobs, 2 workers, overlapping computation across and within workers;
reservations released. Evidence: docs\verification\phase-2-run.json
```

See [raw job/worker evidence](phase-2-run.json), containing all eight final job records, worker
registrations, result values, timestamps and identified overlap pairs. This is not a multi-trial
benchmark dataset. The run submitted four training jobs (`samples=8192`, `epochs=100`) and four
inference jobs (`batch_size=1024`, `iterations=1000`) with different fixed seeds.

| Observed property | Result |
|---|---|
| Terminal outcomes | 8 succeeded, 0 failed |
| Distinct workers used | 2 |
| Highest sampled API running count | 4 |
| Cross-worker overlapping child intervals | 9 pairs |
| Within-worker overlapping distinct child intervals | 5 pairs |
| Reported runtime/device | torch 2.14.0+cpu / CPU |
| Worker reservation counters after completion | CPU, MiB and job slots all zero |

| Training seed | Initial loss | Final loss |
|---|---:|---:|
| 0 | 2.103491 | 1.620015 |
| 2 | 2.109119 | 1.617442 |
| 4 | 2.086915 | 1.555113 |
| 6 | 2.099643 | 1.551659 |

Loss reduction proves actual optimization ran on synthetic labels, not model generalization.
Overlap uses each child's model-execution interval, excluding interpreter/torch import time.
All containers share the same host clock. Numeric PIDs can repeat across namespaces, so evidence
compares hostname/PID pairs. Overlap shows concurrent execution intervals, not a measured speedup.

Additional checks:

```text
docker compose exec -T api python -c "import importlib.util; print('torch_in_api=', importlib.util.find_spec('torch') is not None)"
torch_in_api= False
```

After finishing the E2E run, workers were stopped gracefully while the API remained available:

```powershell
docker compose --profile execution stop worker
```

Both worker logs reported `drained`, both containers exited with code zero, and a public worker
query confirmed `accepting=false` and zero reservations for both. The scheduler was then stopped.
This tested idle controlled shutdown; it is not a crash-recovery or in-flight termination test.
API/PostgreSQL remain running. Restart execution with the normal Compose command above.

## Review findings and limits

- A replay test caught SQLite normalizing stored timestamps differently from freshly assigned UTC
  values. Reloading committed claim/completion rows fixed response consistency; the corrected full
  suite passed. The earlier container run had 35 passes and that one failure; no failure was ignored.
- The suite still reports Starlette's deprecated httpx TestClient fallback. Worker logs also warn
  about optional NumPy integration being unavailable; workloads use pure torch and succeeded.
- Reservations enforce declared admission budgets, not per-job OS memory quotas. CPU quotas and
  memory limits apply to whole worker containers. RSS sums can count shared memory repeatedly.
- Resource reports are not a failure detector. Parent loss, forced shutdown and process-pool failure
  can strand work indefinitely; Phase 4 remains responsible for leases, retries and reclamation.
- The current first-fit dispatcher has a bounded-window starvation case and centralized locking.
  Policy comparisons, fairness improvements and performance measurement remain Phases 3 and 5.
- The worker extra is a CPU-only optional dependency. No CUDA libraries or GPU simulation results
  are claimed. API/scheduler images stay lightweight.
