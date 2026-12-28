"""Summarize paired short jobs, refusing incomplete or duplicate comparisons."""
import json
import sys
from pathlib import Path
from statistics import median


def totals(rows):
    reqs = [r for row in rows for r in row["requests"]]
    return (sum(row["solved"] for row in rows), sum(r["cost_usd"] for r in reqs),
            sum(row["seconds"] for row in rows), len(reqs), sum(r["api_output"] for r in reqs),
            sum(r["api_cache_write"] for r in reqs),
            sum(r["api_input"] + r["api_cache_write"] for r in reqs))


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
    arms = [[pair[q] for pair in pairs.values()] for q in (False, True)]
    a, b = map(totals, arms)
    print(path.name, len(pairs), "pairs")
    for name, x, y in zip(("passed", "USD", "seconds", "requests", "output", "writes", "new input"), a, b):
        print(f"  {name}: {x:.6g} -> {y:.6g}", f"{100*(y/x-1):+.1f}%" if x else "")
    for i, name in [(1, "cost"), (2, "time")]:
        ratios = [totals([p[True]])[i] / totals([p[False]])[i] for p in pairs.values()]
        print(f"  {name} wins {sum(x < 1 for x in ratios)}/{len(pairs)}, median {100*(median(ratios)-1):+.1f}%")
        if a[0] and b[0]:
            print(f"  {name} per solve: {a[i]/a[0]:.6g} -> {b[i]/b[0]:.6g}")


if __name__ == "__main__":
    for filename in sys.argv[1:]:
        report(Path(filename))
