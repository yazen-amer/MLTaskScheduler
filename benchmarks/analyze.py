"""Render all recorded Phase 5 observations; requires matplotlib for SVG charts."""

import json
from collections import defaultdict
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).parent / "results"


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def main():
    control = load("phase-5-control-quiet.json")
    cluster = load("phase-5-cluster.json")
    resumed = load("phase-5-recovery-resumed.json")
    cluster["trials"].extend(resumed["trials"])
    completed = load("phase-5-recovery-complete.json")
    cluster["trials"].extend(completed["trials"])
    startup = load("phase-5-startup.json")
    outputs = defaultdict(list)
    for row in cluster["trials"]:
        if row["status"] != "complete":
            continue
        for job in row["run"]["jobs"]:
            if job["result"]:
                key = json.dumps([job["kind"], job["parameters"], job["cpu"]], sort_keys=True)
                outputs[key].append(job["result"])
    max_delta = 0.0
    for values in outputs.values():
        for field in ("checksum", "initial_loss", "final_loss"):
            numeric = [r[field] for r in values if r[field] is not None]
            if numeric:
                max_delta = max(max_delta, max(numeric) - min(numeric))
    assert max_delta < 1e-6, f"Corresponding workload output mismatch: {max_delta}"
    lines = [
        "# Phase 5: measured observations",
        "",
        "All final trials are shown below. Values describe this shared laptop/WSL2 lab,",
        "not a production SLO. See [method and caveats](../../docs/verification/phase-5.md).",
        "The policy matrix uses the same optional CPU forkserver backend for every policy.",
        "Fault trials resumed after interruptions December 16/17; the original 19 completed",
        "records, a Docker startup error and interrupted-lab snapshots remain separate.",
        "",
        "## Idle recovery control",
        "",
        "Each cell contains the median of ten calls in each of five trial blocks (milliseconds).",
        "",
        "| Workers | Version | SQL calls | Five trial medians (ms) |",
        "| --- | --- | --- | --- |",
    ]
    for workers in (0, 16, 128):
        for version in ("reference", "candidate"):
            rows = [
                r for r in control["records"] if r["workers"] == workers and r["version"] == version
            ]
            counts = sorted({s["sql_statements"] for r in rows for s in r["samples"]})
            values = ", ".join(f"{median(s['elapsed_ms'] for s in r['samples']):.2f}" for r in rows)
            lines.append(f"| {workers} | {version} | {counts} | {values} |")
    lines += [
        "",
        "SQL count falls from 130 to three at 128 idle workers. This does not establish",
        "the same proportional gain in distributed job throughput. Worker locks/scans remain.",
        "",
        "## Dedicated-child startup",
        "",
        "| Backend | One-time preparation (s) | Three pair wall times (s) |",
        "| --- | --- | --- |",
    ]
    for method in startup["methods"]:
        values = ", ".join(f"{r['pair_wall_seconds']:.3f}" for r in method["trials"])
        lines.append(
            f"| {method['method']} | {method['worker_preparation_seconds']:.3f} | {values} |"
        )
    lines += [
        "",
        "Method blocks were sequential; cache/order effects remain. Numerical outputs agree.",
        "The normal worker default remains spawn. Broker memory/preparation is not free.",
        "",
        "## Policy trials",
        "",
        "Warmup excluded; normal trials reuse workers and retain history.",
        "Queue/terminal p95 describes six jobs. Reserved CPU is accounting occupancy,",
        "not physical CPU utilization. Raw Docker CPU/memory samples are retained.",
        "",
        "| Scenario | Policy | Trial | Status | Jobs/s | Queue p50/p95 s | "
        "Terminal p95 s | Dispatch p95 ms | Reserved CPU fraction |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    groups = defaultdict(list)
    for row in cluster["trials"]:
        if row["scenario"] == "worker_kill":
            continue
        if row["status"] != "complete":
            lines.append(
                f"| {row['scenario']} | {row['policy']} | {row['trial']} | "
                f"ERROR: {row.get('error')} | | | | | |"
            )
            continue
        m = row["run"]["metrics"]
        q = m["first_assignment_queue_seconds"]
        rate = m["successful_jobs_per_second"]
        groups[row["scenario"], row["policy"]].append(rate)
        lines.append(
            f"| {row['scenario']} | {row['policy']} | {row['trial']} | {m['completion_counts']} | "
            f"{rate:.4f} | {q['p50']:.3f}/{q['p95']:.3f} | "
            f"{m['terminal_latency_seconds']['p95']:.3f} | {m['dispatch_server_ms']['p95']:.2f} | "
            f"{m['sampled_reserved_cpu_fraction_of_initial_capacity']:.3f} |"
        )
    lines += [
        "",
        "### Across-trial throughput",
        "",
        "| Scenario | Policy | Median jobs/s | Min–max jobs/s |",
        "| --- | --- | --- | --- |",
    ]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), layout="constrained")
    for ax, scenario in zip(axes, ("homogeneous", "mixed"), strict=True):
        for x, policy in enumerate(("fifo", "round_robin", "resource_aware")):
            values = groups[scenario, policy]
            if not values:
                continue
            lines.append(
                f"| {scenario} | {policy} | {median(values):.4f} | "
                f"{min(values):.4f}–{max(values):.4f} |"
            )
            ax.scatter([x] * len(values), values, color="navy", alpha=0.7)
            ax.plot([x - 0.2, x + 0.2], [median(values)] * 2, color="black")
        ax.set(
            xticks=range(3),
            xticklabels=["FIFO", "Round robin", "Resource aware"],
            title=scenario,
            ylabel="Successful jobs / finite-batch second",
            ylim=(0, None),
        )
        ax.grid(axis="y", alpha=0.2)
    fig.suptitle("Three warm observations per policy; dots = all trials, line = median")
    fig.savefig(ROOT / "phase-5-throughput.svg")
    plt.close(fig)
    lines += [
        "",
        "![All throughput trials](phase-5-throughput.svg)",
        "",
        "These small local samples do not establish a universal policy winner. Differences include",
        "placement, startup and host variability. Fixed priority does not test starvation.",
        f"Corresponding seeded workload results agree within 1e-6 (max delta {max_delta:.9g}).",
        "This checks consistency across placement/trials, not ML dataset accuracy.",
        "",
        "### Coarse observed worker CPU and memory",
        "",
        "Docker CPU percent uses 100% per core; big/small quotas are 200%/100%.",
        "Medians below summarize snapshots, not integrated CPU work; memory is Docker",
        "container usage (including broker/children), not the declared admission request.",
        "",
        "| Scenario | Policy | Trial | Worker | Samples | Median CPU % | Peak sampled MiB |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in cluster["trials"]:
        for worker in ("big", "small"):
            snapshots = [
                r
                for sample in row.get("resource_samples", [])
                for r in sample.get("rows", [])
                if r["Name"] == f"mlsbench-{worker}-1"
            ]
            if not snapshots:
                continue
            cpu = [float(r["CPUPerc"].rstrip("%")) for r in snapshots]
            memory = []
            units = {"B": 1 / 1048576, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}
            for snapshot in snapshots:
                used = snapshot["MemUsage"].split("/")[0].strip()
                unit = next(u for u in ("GiB", "MiB", "KiB", "B") if used.endswith(u))
                memory.append(float(used.removesuffix(unit)) * units[unit])
            lines.append(
                f"| {row['scenario']} | {row['policy']} | {row['trial']} | {worker} | "
                f"{len(cpu)} | {median(cpu):.2f} | {max(memory):.2f} |"
            )
    lines += [
        "",
        "## Worker termination trials",
        "",
        "| Trial | Status | Observed kill-to-success s | First/second attempt |",
        "| --- | --- | --- | --- |",
    ]
    for row in cluster["trials"]:
        if row["scenario"] != "worker_kill":
            continue
        recovery = row.get("run", {}).get("recovery")
        if recovery:
            statuses = "/".join(a["status"] for a in recovery["attempt_history"])
            lines.append(
                f"| {row['trial']} | {row['status']} | "
                f"{recovery['completion_observed_seconds_after_kill']:.3f} | {statuses} |"
            )
        else:
            lines.append(f"| {row['trial']} | {row['status']} in setup/warmup; see raw logs | | |")
    lines += [
        "",
        "Kill follows claimed ownership and may occur during framework startup.",
        "Timing includes detection, backoff, dispatch, execution/publication and observation.",
        "No recovery SLO is claimed.",
        "",
        "Raw: [matrix](phase-5-cluster.json), [quiet control](phase-5-control-quiet.json),",
        "[resumed fault trials and interrupted snapshot](phase-5-recovery-resumed.json),",
        "[resumed outcomes including warmup timeout](phase-5-recovery-complete.json),",
        "[abandoned retry snapshot](phase-5-recovery-final.json),",
        "[startup](phase-5-startup.json). Preliminary artifacts are labeled in the report.",
        "",
    ]
    (ROOT / "phase-5-summary.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
