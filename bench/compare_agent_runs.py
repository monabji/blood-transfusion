"""Paired comparisons of complete task reports, including failures and all retry costs."""

import argparse
import json
import random
from pathlib import Path


def paired(rows, baseline, variant, expected):
    def arm(mode):
        selected = [r for r in rows if r["mode"] == mode]
        keyed = {(r["driver"], r["model"], r["task_id"]): r for r in selected}
        if len(keyed) != expected or len(selected) != expected:
            raise ValueError(f"{mode} needs exactly one run per planned task")
        if any(r["transport_error"] or r["cost_provenance"] != "proxy_priced"
               or r["tap_ok_count"] != r["turns"] or r["fail_open_count"]
               or r["total_attempt_actual_billed_usd"] <= 0 for r in selected):
            raise ValueError(f"{mode} has incomplete telemetry or failed transport")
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
    rng = random.Random(7)
    boot = sorted(change(rng.choices(keys, k=len(keys)), cost) for _ in range(10000))
    return dict(baseline=baseline, variant=variant, pairs=len(keys),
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
