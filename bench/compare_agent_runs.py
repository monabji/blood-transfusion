"""Paired comparisons of complete task reports, including failures and all retry costs."""

import argparse
import json
import random
from pathlib import Path

from benchmark_controls import cache_label, per_solved
from run_agent_eval import attempt_cost


def observed_final_attempt_usd(rows):
    costs = []
    for row in rows:
        cost = row.get("actual_billed_usd")
        if (row.get("cost_provenance") != "proxy_priced" or not row.get("usage_complete", True)
                or type(cost) not in (int, float) or not 0 <= cost < float("inf")):
            return None
        costs.append(cost)
    return round(sum(costs), 8)


def paired(rows, baseline, variant, expected):
    def arm(mode):
        selected = [r for r in rows if r["mode"] == mode]
        keyed = {(r["driver"], r["model"], r["task_id"]): r for r in selected}
        if len(keyed) != expected or len(selected) != expected:
            raise ValueError(f"{mode} needs exactly one run per planned task")
        if any(r["transport_error"] or r["fail_open_count"] for r in selected):
            raise ValueError(f"{mode} has incomplete telemetry or failed transport")
        if len({cache_label(r) for r in selected}) != 1:
            raise ValueError(f"{mode} has mixed cache lifetimes")
        return keyed

    a, b = arm(baseline), arm(variant)
    if not a or a.keys() != b.keys():
        raise ValueError("Arms must use identical tasks, drivers and models")
    keys = sorted(a)

    def change(sample, base_values, variant_values):
        return 100 * (sum(variant_values[k] for k in sample) / sum(base_values[k] for k in sample) - 1)

    def efficiency(arm, cost):
        rows = arm.values()
        solved = sum(r["passed"] for r in rows)
        return dict(cache_ttl=cache_label(arm[keys[0]]), solved=solved,
                    total_attempt_actual_billed_usd=cost,
                    observed_final_attempt_usd=observed_final_attempt_usd(rows),
                    **per_solved(solved, cost, sum(r["total_attempt_wall_s"] for r in rows)))

    a_cost = {k: attempt_cost(a[k]) for k in keys}
    b_cost = {k: attempt_cost(b[k]) for k in keys}
    control = efficiency(a, sum(a_cost.values()) if None not in a_cost.values() else None)
    treatment = efficiency(b, sum(b_cost.values()) if None not in b_cost.values() else None)
    cost_change = cost_interval = cheaper_tasks = None
    if all(m["total_attempt_actual_billed_usd"] is not None for m in (control, treatment)):
        # Resample whole task pairs to capture variation across this task mix.
        rng = random.Random(7)
        boot = sorted(change(rng.choices(keys, k=len(keys)), a_cost, b_cost) for _ in range(10000))
        cost_interval = [round(boot[i], 2) for i in (249, 9749)]
        cost_change = round(change(keys, a_cost, b_cost), 2)
        cheaper_tasks = sum(b_cost[k] < a_cost[k] for k in keys)
    a_wall = {k: a[k]["total_attempt_wall_s"] for k in keys}
    b_wall = {k: b[k]["total_attempt_wall_s"] for k in keys}
    return dict(baseline=baseline, variant=variant, pairs=len(keys),
                baseline_metrics=control, variant_metrics=treatment,
                matched_cache_ttl=control["cache_ttl"] == treatment["cache_ttl"] != "default",
                cost_change_pct=cost_change,
                cost_change_bootstrap_95_pct=cost_interval,
                cheaper_tasks=cheaper_tasks,
                wall_change_pct=round(change(keys, a_wall, b_wall), 2),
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
