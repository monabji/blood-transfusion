"""Summarize paired prefill runs, keeping whole-job costs separate from request timings."""
import argparse
import json
import math
from pathlib import Path
from statistics import median

from benchmark_controls import cache_label, per_solved
from run_prefill import CASES


def prefill(row):
    """Largest growth in raw request bytes, independent of cost, TTFT and compression."""
    streams = row["streams"]
    if len(streams) < 2 or row["reads"] < 3 or len(streams) != len(row["usage"]):
        raise ValueError("Missing reads or provider usage")
    for stream, usage in zip(streams, row["usage"]):
        counts = (usage["input"], usage["read"], usage["write_5m"] + usage["write_1h"], usage["output"])
        if (stream["status"] != 200 or stream["fail_open"] or not stream["tap_ok"]
                or stream["ttft_ms"] <= 0 or counts != (
                    stream["api_input"], stream["api_cache_read"],
                    stream["api_cache_write"], stream["api_output"])):
            raise ValueError("Incomplete or conflicting stream telemetry")
    idx = max(range(1, len(streams)), key=lambda i: streams[i]["req_bytes"] - streams[i-1]["req_bytes"])
    return streams[idx]


def summarize(runs, rounds):
    if len({cache_label(r) for r in runs}) > 1:
        raise ValueError("Prefill arms must request the same cache lifetime")
    summary = {}
    for mode in ("passthrough", "balanced"):
        rows = [r for r in runs if r["mode"] == mode]
        expected = {(i, task) for i in range(rounds) for task in CASES}
        if not expected or len(rows) != len(expected) or {(r["round"], r["task"]) for r in rows} != expected:
            raise ValueError("Need one run per arm, task and round")
        reads = [prefill(r) for r in rows]
        streams = [s for r in rows for s in r["streams"]]
        local = sorted(s["proxy_us"] for s in streams)
        summary[mode] = dict(
            cache_ttl=cache_label(rows[0]), jobs=len(rows), passed=sum(r["passed"] for r in rows),
            calls=sum(r["calls"] for r in rows), streams=len(streams),
            cost_usd=round(sum(r["totals"]["cost_usd"] for r in rows), 8),
            seconds=round(sum(r["seconds"] for r in rows), 3),
            output=sum(r["totals"]["output"] for r in rows),
            initial_write=sum(r["streams"][0]["api_cache_write"] for r in rows),
            prefill_new_input=sum(s["api_input"] + s["api_cache_write"] for s in reads),
            prefill_median_ttft_ms=median(s["ttft_ms"] for s in reads),
            all_median_ttft_ms=median(s["ttft_ms"] for s in streams),
            all_p95_us=local[math.ceil(len(local) * .95) - 1],
        )
        item = summary[mode]
        item.update(per_solved(item["passed"], item["cost_usd"], item["seconds"]))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--rounds", required=True, type=int)
    args = parser.parse_args()
    print(json.dumps(summarize(json.loads(args.report.read_text())["runs"], args.rounds), indent=2))
