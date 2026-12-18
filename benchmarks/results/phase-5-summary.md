# Phase 5: measured observations

All final trials are shown below. Values describe this shared laptop/WSL2 lab,
not a production SLO. See [method and caveats](../../docs/verification/phase-5.md).
The policy matrix uses the same optional CPU forkserver backend for every policy.
Fault trials resumed after interruptions December 16/17; the original 19 completed
records, a Docker startup error and interrupted-lab snapshots remain separate.

## Idle recovery control

Each cell contains the median of ten calls in each of five trial blocks (milliseconds).

| Workers | Version | SQL calls | Five trial medians (ms) |
| --- | --- | --- | --- |
| 0 | reference | [2] | 3.80, 2.99, 2.86, 2.76, 2.77 |
| 0 | candidate | [2] | 3.90, 3.32, 2.91, 2.92, 2.84 |
| 16 | reference | [18] | 33.51, 20.02, 18.29, 20.56, 20.46 |
| 16 | candidate | [3] | 7.95, 5.51, 4.30, 4.35, 5.40 |
| 128 | reference | [130] | 214.87, 170.62, 145.16, 134.36, 221.56 |
| 128 | candidate | [3] | 10.54, 10.30, 8.09, 10.27, 12.57 |

SQL count falls from 130 to three at 128 idle workers. This does not establish
the same proportional gain in distributed job throughput. Worker locks/scans remain.

## Dedicated-child startup

| Backend | One-time preparation (s) | Three pair wall times (s) |
| --- | --- | --- |
| spawn | 0.000 | 26.803, 17.440, 17.106 |
| forkserver | 8.918 | 10.272, 8.812, 7.129 |

Method blocks were sequential; cache/order effects remain. Numerical outputs agree.
The normal worker default remains spawn. Broker memory/preparation is not free.

## Policy trials

Warmup excluded; normal trials reuse workers and retain history.
Queue/terminal p95 describes six jobs. Reserved CPU is accounting occupancy,
not physical CPU utilization. Raw Docker CPU/memory samples are retained.

| Scenario | Policy | Trial | Status | Jobs/s | Queue p50/p95 s | Terminal p95 s | Dispatch p95 ms | Reserved CPU fraction |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| homogeneous | fifo | 0 | {'succeeded': 6} | 0.2190 | 7.450/14.990 | 27.269 | 57.52 | 0.988 |
| homogeneous | round_robin | 0 | {'succeeded': 6} | 0.2837 | 5.187/10.248 | 21.005 | 57.48 | 0.981 |
| homogeneous | resource_aware | 0 | {'succeeded': 6} | 0.3458 | 4.377/8.731 | 17.083 | 36.55 | 0.943 |
| mixed | fifo | 0 | {'succeeded': 6} | 0.1328 | 3.846/30.142 | 41.970 | 59.71 | 0.652 |
| mixed | round_robin | 0 | {'succeeded': 6} | 0.1602 | 7.457/24.013 | 34.415 | 49.37 | 0.875 |
| mixed | resource_aware | 0 | {'succeeded': 6} | 0.1352 | 6.108/33.306 | 41.825 | 49.68 | 0.655 |
| mixed | round_robin | 1 | {'succeeded': 6} | 0.1675 | 5.007/25.718 | 33.305 | 50.80 | 0.686 |
| mixed | resource_aware | 1 | {'succeeded': 6} | 0.2286 | 4.067/16.151 | 23.854 | 39.02 | 0.872 |
| mixed | fifo | 1 | {'succeeded': 6} | 0.1454 | 4.658/30.480 | 38.831 | 44.78 | 0.633 |
| homogeneous | round_robin | 1 | {'succeeded': 6} | 0.2546 | 5.912/12.625 | 23.266 | 70.11 | 0.976 |
| homogeneous | resource_aware | 1 | {'succeeded': 6} | 0.2767 | 5.541/11.088 | 21.399 | 50.53 | 0.983 |
| homogeneous | fifo | 1 | {'succeeded': 6} | 0.2094 | 7.790/15.431 | 28.527 | 75.09 | 0.975 |
| homogeneous | resource_aware | 2 | {'succeeded': 6} | 0.2893 | 5.697/11.166 | 20.565 | 63.31 | 0.985 |
| homogeneous | fifo | 2 | {'succeeded': 6} | 0.2698 | 5.506/10.885 | 22.117 | 53.14 | 0.984 |
| homogeneous | round_robin | 2 | {'succeeded': 6} | 0.2520 | 5.690/11.450 | 23.554 | 56.16 | 0.967 |
| mixed | resource_aware | 2 | {'succeeded': 6} | 0.2074 | 4.227/16.189 | 25.887 | 52.07 | 0.855 |
| mixed | fifo | 2 | {'succeeded': 6} | 0.1327 | 4.618/29.468 | 41.537 | 56.27 | 0.662 |
| mixed | round_robin | 2 | {'succeeded': 6} | 0.1252 | 11.405/33.643 | 44.710 | 80.73 | 0.893 |

### Across-trial throughput

| Scenario | Policy | Median jobs/s | Min–max jobs/s |
| --- | --- | --- | --- |
| homogeneous | fifo | 0.2190 | 0.2094–0.2698 |
| homogeneous | round_robin | 0.2546 | 0.2520–0.2837 |
| homogeneous | resource_aware | 0.2893 | 0.2767–0.3458 |
| mixed | fifo | 0.1328 | 0.1327–0.1454 |
| mixed | round_robin | 0.1602 | 0.1252–0.1675 |
| mixed | resource_aware | 0.2074 | 0.1352–0.2286 |

![All throughput trials](phase-5-throughput.svg)

These small local samples do not establish a universal policy winner. Differences include
placement, startup and host variability. Fixed priority does not test starvation.
Corresponding seeded workload results agree within 1e-6 (max delta 0).
This checks consistency across placement/trials, not ML dataset accuracy.

### Coarse observed worker CPU and memory

Docker CPU percent uses 100% per core; big/small quotas are 200%/100%.
Medians below summarize snapshots, not integrated CPU work; memory is Docker
container usage (including broker/children), not the declared admission request.

| Scenario | Policy | Trial | Worker | Samples | Median CPU % | Peak sampled MiB |
| --- | --- | --- | --- | --- | --- | --- |
| homogeneous | fifo | 0 | big | 9 | 199.33 | 536.30 |
| homogeneous | fifo | 0 | small | 9 | 99.53 | 396.60 |
| homogeneous | round_robin | 0 | big | 7 | 199.73 | 548.10 |
| homogeneous | round_robin | 0 | small | 7 | 98.92 | 395.90 |
| homogeneous | resource_aware | 0 | big | 6 | 197.25 | 558.80 |
| homogeneous | resource_aware | 0 | small | 6 | 95.44 | 386.00 |
| mixed | fifo | 0 | big | 15 | 102.42 | 567.50 |
| mixed | fifo | 0 | small | 15 | 1.95 | 378.20 |
| mixed | round_robin | 0 | big | 12 | 103.18 | 486.10 |
| mixed | round_robin | 0 | small | 12 | 96.47 | 395.80 |
| mixed | resource_aware | 0 | big | 15 | 101.70 | 563.50 |
| mixed | resource_aware | 0 | small | 15 | 1.88 | 394.40 |
| mixed | round_robin | 1 | big | 12 | 101.65 | 522.60 |
| mixed | round_robin | 1 | small | 12 | 1.75 | 396.00 |
| mixed | resource_aware | 1 | big | 9 | 94.48 | 552.20 |
| mixed | resource_aware | 1 | small | 9 | 93.80 | 402.70 |
| mixed | fifo | 1 | big | 14 | 102.09 | 525.10 |
| mixed | fifo | 1 | small | 14 | 1.96 | 377.30 |
| homogeneous | round_robin | 1 | big | 8 | 198.97 | 555.40 |
| homogeneous | round_robin | 1 | small | 8 | 96.49 | 395.00 |
| homogeneous | resource_aware | 1 | big | 7 | 197.86 | 526.00 |
| homogeneous | resource_aware | 1 | small | 7 | 99.56 | 396.50 |
| homogeneous | fifo | 1 | big | 9 | 198.89 | 563.70 |
| homogeneous | fifo | 1 | small | 9 | 99.75 | 396.30 |
| homogeneous | resource_aware | 2 | big | 7 | 195.92 | 521.90 |
| homogeneous | resource_aware | 2 | small | 7 | 99.37 | 396.30 |
| homogeneous | fifo | 2 | big | 8 | 195.97 | 562.90 |
| homogeneous | fifo | 2 | small | 8 | 98.96 | 396.40 |
| homogeneous | round_robin | 2 | big | 8 | 198.24 | 541.70 |
| homogeneous | round_robin | 2 | small | 8 | 99.28 | 396.90 |
| mixed | resource_aware | 2 | big | 10 | 101.87 | 555.10 |
| mixed | resource_aware | 2 | small | 10 | 92.75 | 395.80 |
| mixed | fifo | 2 | big | 15 | 102.07 | 543.90 |
| mixed | fifo | 2 | small | 15 | 1.99 | 355.90 |
| mixed | round_robin | 2 | big | 15 | 102.18 | 563.80 |
| mixed | round_robin | 2 | small | 15 | 99.25 | 403.50 |
| worker_kill | fifo | 0 | big | 17 | 0.00 | 261.30 |
| worker_kill | fifo | 0 | small | 17 | 2.21 | 400.10 |
| worker_kill | fifo | 1 | big | 16 | 0.00 | 3.84 |
| worker_kill | fifo | 1 | small | 16 | 2.54 | 398.10 |

## Worker termination trials

| Trial | Status | Observed kill-to-success s | First/second attempt |
| --- | --- | --- | --- |
| 0 | complete | 48.502 | expired/succeeded |
| 1 | error in setup/warmup; see raw logs | | |
| 1 | complete | 45.329 | expired/succeeded |
| 2 | error in setup/warmup; see raw logs | | |

Kill follows claimed ownership and may occur during framework startup.
Timing includes detection, backoff, dispatch, execution/publication and observation.
No recovery SLO is claimed.

Raw: [matrix](phase-5-cluster.json), [quiet control](phase-5-control-quiet.json),
[resumed fault trials and interrupted snapshot](phase-5-recovery-resumed.json),
[resumed outcomes including warmup timeout](phase-5-recovery-complete.json),
[abandoned retry snapshot](phase-5-recovery-final.json),
[startup](phase-5-startup.json). Preliminary artifacts are labeled in the report.
