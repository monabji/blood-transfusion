"""Compare complete Claude review runs with the same sources, model and cache policy."""
import argparse
import json
from pathlib import Path
from statistics import median


def measure(report, arm):
    runs = [run for run in report["runs"] if run["arm"] == arm]
    planned = report["planned_turns"]
    if not runs or not planned or any(run["error"] or [t["turn"] for t in run["turns"]] != list(range(1, planned + 1)) for run in runs):
        raise ValueError(f"Incomplete {arm} review")
    turns = [t for run in runs for t in run["turns"]]
    if any(t["http_errors"] or not t["tap_ok"] or not t["requests"] or not t["usd"] for t in turns):
        raise ValueError("Missing usage or unsuccessful HTTP requests")
    reqs = [r for t in turns for r in t["requests"]]
    reads = sum(r["read"] for r in reqs)
    total = reads + sum(r["input"] + r["write_5m"] + r["write_1h"] for r in reqs)
    if not total or any(r["ttft_ms"] <= 0 for r in reqs):
        raise ValueError("Missing input or first output measurements")
    return dict(sessions=len(runs), turns=len(turns), correct=sum(t["correct"] for t in turns),
                usd=sum(t["usd"] for t in turns), ordinary_usd=sum(t["usd_without_tier"] for t in turns),
                seconds=sum(t["seconds"] for t in turns), requests=len(reqs),
                output=sum(r["output"] for r in reqs), input=total, new_input=total - reads,
                cached_pct=100 * reads / total, hits=sum(r["read"] > 0 for r in reqs),
                median_ttft_ms=median(r["ttft_ms"] for r in reqs),
                first_request_ms=median(t["requests"][0]["ttft_ms"] for t in turns),
                bash=sum(t["tools"].get("Bash", 0) for t in turns),
                fail_open=sum(t["fail_open"] for t in turns))


def compare(left, right, before="balanced", after="balanced"):
    for key in ("source_sha256", "planned_turns", "python", "cache_ttl", "model"):
        if left[key] != right[key]:
            raise ValueError(f"Unmatched {key}")
    a, b = measure(left, before), measure(right, after)
    if a["sessions"] != b["sessions"]:
        raise ValueError("Unmatched session counts")
    return a, b


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    parser.add_argument("--before", default="balanced")
    parser.add_argument("--after", default="balanced")
    args = parser.parse_args()
    a, b = compare(json.loads(args.left.read_text()), json.loads(args.right.read_text()), args.before, args.after)
    for key in a:
        print(f"{key:20} {a[key]:10.6g} -> {b[key]:10.6g}")
