"""Summarize paired short jobs, refusing incomplete or duplicate comparisons."""
import json
import argparse
from pathlib import Path
from statistics import median
from math import ceil


def totals(rows):
    reqs = [r for row in rows for r in row["requests"]]
    return (sum(row["solved"] for row in rows), sum(r["cost_usd"] for r in reqs),
            sum(row["seconds"] for row in rows), len(reqs), sum(r["api_output"] for r in reqs),
            sum(r["api_cache_write"] for r in reqs),
            sum(r["api_input"] + r["api_cache_write"] for r in reqs))


def telemetry(rows):
    requests = [r for row in rows for r in row["requests"]]
    # Older captures lack a streaming flag. Do not mix first byte with output events.
    times = sorted(r["ttft_ms"] for r in requests if r.get("stream") and r["ttft_ms"] > 0)
    print(f"  streaming TTFT samples {len(times)}/{len(requests)}", end="")
    if times:
        print(f", p50 {median(times):g} ms, p95 {times[ceil(.95 * len(times)) - 1]} ms")
    else:
        print()
    for label, group in (("all", requests), ("after first", [r for row in rows for r in row["requests"][1:]])):
        reads = sum(r["api_cache_read"] for r in group)
        total = reads + sum(r["api_input"] + r["api_cache_write"] for r in group)
        if total:
            hits = sum(r["api_cache_read"] > 0 for r in group)
            print(f"  {label}: reads on {hits}/{len(group)} requests ({hits / len(group):.1%}), cached input {reads / total:.1%}")


def report(path):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if not rows or len({(r["model"], r["profile"]) for r in rows}) != 1:
        raise ValueError(f"{path} needs one model and profile")
    pairs = {}
    for r in rows:
        pair = pairs.setdefault((r["rep"], r["task"]), {})
        if not r["complete"] or r["quick"] in pair:
            raise ValueError(f"{path} has incomplete usage or duplicate rows")
        pair[r["quick"]] = r
    if any(set(pair) != {False, True} for pair in pairs.values()):
        raise ValueError(f"{path} has unmatched tasks")
    arms = [[pair[q] for pair in pairs.values()] for q in (False, True)]
    a, b = map(totals, arms)
    print(path.name, len(pairs), "pairs")
    for name, x, y in zip(("passed", "USD", "seconds", "requests", "output", "writes", "new input"), a, b):
        print(f"  {name}: {x:.6g} -> {y:.6g}", f"{100*(y/x-1):+.1f}%" if x else "")
    for label, arm in zip(("baseline", "optimized"), arms):
        print(label)
        telemetry(arm)
        if arm[0]["profile"] == "build":
            # The main follow-up reuses the initial system + tools prefix.
            followups = [max(row["requests"], key=lambda r: r["api_cache_read"]) for row in arm]
            if all(r["api_cache_read"] and r.get("stream") and r["ttft_ms"] > 0 for r in followups):
                print("  highest cache-read request per diagnosis, median TTFT",
                      median(r["ttft_ms"] for r in followups), "ms")
    for i, name in [(1, "cost"), (2, "time"), (4, "output")]:
        if any(not totals([p[False]])[i] for p in pairs.values()):
            continue
        ratios = [totals([p[True]])[i] / totals([p[False]])[i] for p in pairs.values()]
        print(f"  {name} wins {sum(x < 1 for x in ratios)}/{len(pairs)}, median {100*(median(ratios)-1):+.1f}%")
        if a[0] and b[0]:
            print(f"  {name} per solve: {a[i]/a[0]:.6g} -> {b[i]/b[0]:.6g}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    for filename in parser.parse_args().files:
        report(filename)
