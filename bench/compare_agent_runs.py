"""Paired comparisons of complete task reports, including failures and all retry costs."""

import argparse
import json
import random
from pathlib import Path

from benchmark_controls import cache_label, per_solved, priced


def paired(rows, baseline, variant, expected):
    def arm(mode):
        selected = [r for r in rows if r["mode"] == mode]
        keyed = {(r["driver"], r["model"], r["task_id"]): r for r in selected}
        if len(keyed) != expected or len(selected) != expected:
            raise ValueError(f"{mode} needs exactly one run per planned task")
        if any(r["transport_error"] or not priced(r) or r["fail_open_count"] for r in selected):
            raise ValueError(f"{mode} has incomplete telemetry or failed transport")
        if len({cache_label(r) for r in selected}) != 1:
            raise ValueError(f"{mode} has mixed cache lifetimes")
        return keyed

    a, b = arm(baseline), arm(variant)
    if not a or a.keys() != b.keys():
        raise ValueError("Arms must use identical tasks, drivers and models")
    keys = sorted(a)

    def change(sample, metric):
        return 100 * (sum(b[k][metric] for k in sample) / sum(a[k][metric] for k in sample) - 1)

    # Resample whole task pairs. This captures variation across this task mix,
    # but cannot quantify stochastic variation within a single task.
    cost = "total_attempt_actual_billed_usd"

    def efficiency(arm):
        rows = arm.values()
        solved = sum(r["passed"] for r in rows)
        return dict(cache_ttl=cache_label(arm[keys[0]]), solved=solved,
                    **per_solved(solved, sum(r[cost] for r in rows),
                                 sum(r["total_attempt_wall_s"] for r in rows)))

    control, treatment = efficiency(a), efficiency(b)
    rng = random.Random(7)
    boot = sorted(change(rng.choices(keys, k=len(keys)), cost) for _ in range(10000))
    return dict(baseline=baseline, variant=variant, pairs=len(keys),
                baseline_metrics=control, variant_metrics=treatment,
                matched_cache_ttl=control["cache_ttl"] == treatment["cache_ttl"] != "default",
                cost_change_pct=round(change(keys, cost), 2),
                cost_change_bootstrap_95_pct=[round(boot[i], 2) for i in (249, 9749)],
                cheaper_tasks=sum(b[k][cost] < a[k][cost] for k in keys),
                wall_change_pct=round(change(keys, "total_attempt_wall_s"), 2),
                lost=[k[2] for k in keys if a[k]["passed"] and not b[k]["passed"]],
                gained=[k[2] for k in keys if b[k]["passed"] and not a[k]["passed"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--baseline", default="passthrough")
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    print(json.dumps([paired(report["runs"], args.baseline, mode, report["planned_tasks"])
                      for mode in report["summary"] if mode != args.baseline], indent=2))
