# Phase 5 answers

1. Throughput counts successful work per unit time; latency measures one job's elapsed journey.
   They can move in opposite directions as concurrency and queueing increase.
2. Model duration excludes imports, process creation, queueing, claim and publication. Inspect
   the recorded claim-to-workload-start and end-to-publication intervals as well.
3. The control measures recovery SQL/ORM/transaction cost on idle PostgreSQL fixtures. It excludes
   HTTP, placement under active load and ML execution. All five trial blocks remain available.
4. The legacy idle path grows with workers (128 workers produce 130 SQL statements); the batched
   candidate uses three for a nonempty idle-worker fixture. Active attempt queries can add work.
5. Locks protect coherent ownership/reservations. A retired worker with active ownership still
   requires repair. Omitting it could leak reservations or leave a job stranded.
6. Preparation happens before registration so no leased attempt waits for initial preload.
   It still costs cold-start time and resident memory, so a complete report includes it.
7. Reservation is permission/accounting; actual CPU is executed work. Startup, I/O, polling and
   blocked processes can consume reservation time without using the declared CPUs continuously.
8. Cache warmth, accumulated history, shared VM load, small samples, thermal behavior and repeated
   worker processes remain. Rotation mitigates order effects but does not remove them.
9. Failure detection waits for leases, dispatch must run, retry eligibility includes backoff,
   replacement must claim/start/compute/publish, and the driver must observe completion.
10. Repeat representative workloads, control resources and arrivals, use adequate samples,
    distinguish cold/warm behavior, retain failures, check correctness and uncertainty, and
    reproduce on other environments. This phase supports narrower local findings.

Scenario A: framework startup or compute may dominate the saved recovery time; alternatively
network/locking overhead may dominate remaining dispatch latency. Compare phase timings and
profiles under active jobs rather than extrapolating an idle microbenchmark.

Scenario B: show every trial, median and range, with no universal winner. Add longer representative
arrival tests, repeated independent processes and tail-latency/error measurements before an SLO claim.

Exercise: use `benchmarks/analyze.py` and inspect the raw rows rather than just trusting its table.
Dropping the slowest job changes the sample and hides real experienced waiting. A justified
exclusion needs a predeclared reason and both versions must be reported.

Debugging: compare claim/start timestamps and Docker samples, check child startup, then database
and parent publication paths. High reservations alone do not prove CPU saturation.

Teach-back: SQL count is one component's operation count. Individual operations have different
costs; other components and lock contention remain, and real jobs include startup and compute.
