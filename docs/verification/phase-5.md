# Phase 5 verification and experiment scope

Approved December 15, 2026 (America/New_York), by the request to continue both projects.
Implementation milestone: `efba7ed`. The final policy experiment records its revision and source
hashes; earlier exploratory artifacts came from the working tree and are explicitly distinguished.
Source hashes refer to mounted Windows working-tree bytes; checkout line endings can differ on
other platforms. Raw Phase 5 JSON disables Git newline conversion so cross-artifact hashes survive commits.
Final measurements/documentation were finished December 17. The original driver stopped after
18 normal trials and fault trial 0. Those 19 records are untouched. The remaining two fault
trials use `resume_faults.py` with the same verified production source hashes and seeds 101/102.
The December 16 [retry artifact](../../benchmarks/results/phase-5-recovery-resumed.json)
retains a Docker Desktop engine HTTP 500 during setup, before a recovery timing existed.
After the session resumed December 17, the old runner was still finishing cleanup; both
overlapping cleanup/retry runners were stopped. That [abandoned retry](../../benchmarks/results/phase-5-recovery-final.json)
has no completed trials. [Final remaining measurements](../../benchmarks/results/phase-5-recovery-complete.json)
include a successful fault trial 1 and a failed trial-2 warmup after a long host pause. Logs jump
from 12:53 to 23:38 UTC; workers lose their leases and retire, leaving warmup jobs queued. No
trial-2 kill-to-success timing exists. There are **two completed recovery observations**, not three.
The planned third observation is invalidated by the host interruption and retained as a timeout.
Snapshots/logs are retained before each lab reset, including
an unavailable API where cleanup had stopped it. No interrupted setup is counted as a pass.
Fault observations span sessions/dates with uncontrolled host differences; no recovery SLO is asserted.

## Correctness

Docker suite, current source/tests mounted into the existing test environment: **69 passed**,
one existing Starlette/httpx deprecation warning, 78.41 seconds. This includes PostgreSQL
transactions/migrations, fencing/recovery/cancellation, the new recovery query-count regression,
retired-worker reconciliation and independent termination of forkserver children. Ruff checks pass.
The tests use isolated database schemas; the development database was not reset.

## Experiments

[Environment snapshot](../../benchmarks/results/phase-5-environment.json): AMD Ryzen 5 8640HS,
six cores/twelve logical processors, roughly 7.3 GiB host RAM; Docker VM roughly 4.8 GiB and
twelve visible CPUs. Container quotas are specified below. API/worker images use editable source
mounts, so recorded source SHA256 values matter alongside image IDs. The workload uses the locked
Python dependencies and CPU PyTorch 2.14.0; no dependency upgrade was part of this phase.

- [Recovery control](../../benchmarks/results/phase-5-control-quiet.json): real PostgreSQL,
  idle fixtures of 0/16/128 workers, half retired, five alternating-order trials with ten calls each.
  The reference is the retained Phase 4 recovery function; candidate batches job/attempt reads while
  preserving worker locks and reconciliation. This isolates SQL/ORM/commit cost, excluding HTTP and ML.
- [Startup study](../../benchmarks/results/phase-5-startup.json): three pairs of dedicated real CPU
  inference/training children per backend. Spawn pair wall times: 26.803, 17.440, 17.106 seconds.
  Forkserver: 10.272, 8.812, 7.129 seconds, plus **8.918 seconds** one-time broker preparation.
  Corresponding checksums/losses agree within 1e-6. Method blocks were sequential, with cache/order
  bias; this is narrower evidence than a randomized production comparison. Portable default stays spawn.
- [Policy/recovery matrix](../../benchmarks/results/phase-5-cluster.json): three warm trials per
  policy/scenario, two seeded six-job manifests, FIFO/round-robin/resource-aware. Same CPU forkserver
  backend, two workers with declared capacities 2 CPU/1024 MiB/two slots and 1 CPU/512 MiB/one slot;
  actual container caps are 2/1 CPU and 1536 MiB each. CPU is genuine execution, never GPU simulation.
  Fault runs kill the large worker after it claims a training attempt, then verify an expired first
  attempt, successful replacement and zero final reservations. Two such observations completed;
  setup/warmup failures are retained separately. The planned third timing is unavailable.

Run `python benchmarks/cluster.py --output benchmarks/results/new-run.json` after building
the isolated images from `benchmarks/compose.yaml`. The guarded `mlsbench` project uses a tmpfs
database, port 18000 and source mounts. It never resets development PostgreSQL. Normal trials reuse
warm workers, preserve terminal history and reset only the round-robin cursor. Warmups occur outside
the timed segments. Policy order and scenario order rotate. These are repeated warm observations,
not independent cold-process replicas. The driver supplies the policy override to the normal internal
dispatch endpoint; placement and job execution use the actual application.

All local builds/tests finish before official performance trials. Background laptop/VM activity
remains uncontrolled. The development API/DB stay running but receive no benchmark workload.
Raw Docker stats are coarse CPU/memory observations; reservation occupancy is a separate accounting
metric. Finite-batch jobs/second is not sustainable capacity. Six-job percentiles are descriptive.
Recovery includes leases, backoff, dispatch, replacement startup/compute/publication and observation;
`running` at kill time establishes claimed ownership, not that model computation had begun.

See [generated tables/charts](../../benchmarks/results/phase-5-summary.md). Every trial, failed
observation if any, job/attempt, dispatch timing, occupancy sample and coarse resource sample is retained.

## Exploratory artifacts and limitations

`phase-5-control-before.json`, `phase-5-control.json` and `phase-5-pilot.json` are preliminary.
Some overlapped C++ builds/tests, so their wall timings are not the final quiet control comparison.
The spawn pilot exposed 29–53-second claim-to-workload-start delays while workloads themselves
took roughly 1–7.5 seconds. It motivated the dedicated startup study, rather than a policy speedup claim.
Those exploratory files predate the source milestone and must not be presented as clean-commit runs.

Recovery still locks/scans all workers and the centralized database remains a bottleneck. Retention
is unbounded. Forkserver adds resident broker memory and CPU/Linux-specific library assumptions.
No GPU, security, production SLO, exactly-once execution or general policy-winner claim is made.

[Python multiprocessing](https://docs.python.org/3.12/library/multiprocessing.html) describes
spawn/forkserver and preload behavior, including import/thread caveats. A dedicated child remains
necessary for independent termination. Preload performs imports, not model operations, before
worker registration; arbitrary imported libraries still require separate safety validation.
