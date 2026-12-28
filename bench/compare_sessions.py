#!/usr/bin/env python3
"""Compare the arms of paired long sessions (run_long_session.py JSON or run_edit_sessions.py JSONL)."""
from __future__ import annotations

import json
import math
import random
import statistics
import sys
from collections import Counter
from pathlib import Path


def load(path: Path) -> list[dict]:
    text = path.read_text()
    if path.suffix == ".jsonl":
        return [dict(row, key=(row["repo"], row["number"])) for row in map(json.loads, text.splitlines())]
    rows = [dict(row, key=(row["session"],)) for row in json.loads(text)["runs"] if not row.get("error")]
    for turn in (turn for row in rows for turn in row["turns"]):
        turn["requests"] = [dict(api_input=r["input"], api_cache_read=r["read"], api_cache_write=r["write_5m"] + r["write_1h"],
                                 api_output=r["output"], prep_us=r["prep_us"], ttft_ms=r.get("ttft_ms")) for r in turn["requests"]]
    return rows


def requests(row: dict) -> list[dict]:
    return [r for turn in row["turns"] for r in turn["requests"]]


def usd(row: dict) -> float:
    return sum(turn["usd"] if "usd" in turn else sum(r["cost_usd"] for r in turn["requests"]) for turn in row["turns"])


def prompt(r: dict) -> int:
    return r["api_input"] + r["api_cache_read"] + r["api_cache_write"]


def change(pairs: list[tuple[float, float]], rounds: int = 20_000) -> dict | None:
    """Change in the summed total with a 95% interval from resampling whole session pairs."""
    if not pairs or any(a <= 0 for a, _ in pairs):
        return None  # A resample can have a zero denominator (e.g. no explicit cache writes).
    rng, total = random.Random(1), lambda ps: sum(b for _, b in ps) / sum(a for a, _ in ps) - 1
    spread = sorted(total(rng.choices(pairs, k=len(pairs))) for _ in range(rounds))
    return dict(change=round(total(pairs), 4), low=round(spread[int(rounds * .025)], 4), high=round(spread[int(rounds * .975)], 4))


def percentile(values: list[int], share: float) -> int | None:
    return sorted(values)[math.ceil(len(values) * share) - 1] if values else None


def latency(turns: list[dict]) -> dict:
    """Never substitute a turn's sum of waits for time to its first generated output."""
    groups = [t["requests"] for t in turns]
    waits = [r.get("ttft_ms") for group in groups for r in group]
    if not groups or not all(groups) or any(v is None or v <= 0 for v in waits):
        return {}
    first = [group[0]["ttft_ms"] for group in groups]
    return dict(first_request_median_ms=statistics.median(first),
                request_median_ms=statistics.median(waits), cumulative_wait_ms=sum(waits))


def describe(rows: list[dict]) -> dict:
    reqs, turns = [r for row in rows for r in requests(row)], [t for row in rows for t in row["turns"]]
    delays, tools = [r["prep_us"] for r in reqs if r.get("prep_us") is not None], Counter()
    for turn in turns:
        tools.update(turn["tools"])
    return dict(
        sessions=len(rows), turns=len(turns), right=sum(bool(t.get("solved", t.get("correct"))) for t in turns),
        usd=round(sum(map(usd, rows)), 4), requests=len(reqs), over_100k=sum(prompt(r) > 100_000 for r in reqs),
        seconds=round(sum(t["seconds"] for t in turns), 3), latency=latency(turns), output=sum(r["api_output"] for r in reqs),
        input=sum(r["api_input"] for r in reqs), http_errors=sum(r.get("status", 200) != 200 for r in reqs),
        cache_write=sum(r["api_cache_write"] for r in reqs), cache_read=sum(r["api_cache_read"] for r in reqs),
        peak_prompt=round(statistics.mean(max(map(prompt, requests(row))) for row in rows)),
        delay_us={f"p{int(s * 100)}": percentile(delays, s) for s in (.5, .95, .99)},
        damaged=sum(len(row.get("damaged") or []) for row in rows), tests_touched=sum(t.get("tests_touched", 0) for t in turns),
        tokens_match=sum(bool(t["tokens_match"]) for t in turns if "tokens_match" in t), tools=dict(tools.most_common()))


def compare(rows: list[dict], base: str = "passthrough") -> dict:
    arms: dict[str, dict] = {}
    for row in rows:
        bucket = arms.setdefault(row["arm"], {})
        if row["key"] in bucket:
            raise ValueError(f"duplicate {row['arm']} session {row['key']}")
        bucket[row["key"]] = row
    out = {}
    for arm, theirs in arms.items():
        if arm == base:
            continue
        keys = sorted(set(theirs) & set(arms.get(base, {})))
        if not keys:
            continue
        pairs = [(arms[base][k], theirs[k]) for k in keys]
        for a, b in pairs:
            if any(a.get(k) != b.get(k) for k in ("model", "commit", "cache_ttl")) or not a["turns"] or (
                [t.get("fix") for t in a["turns"]] != [t.get("fix") for t in b["turns"]]
            ):
                raise ValueError(f"mismatched sessions {a['key']}")
            if any(t.get("tokens_match") is False for row in (a, b) for t in row["turns"]):
                raise ValueError(f"usage mismatch {a['key']}")
        measures = dict(cost=usd, input=lambda r: sum(q["api_input"] for q in requests(r)),
                        cache_read=lambda r: sum(q["api_cache_read"] for q in requests(r)), seconds=lambda r: sum(t["seconds"] for t in r["turns"]), output=lambda r: sum(q["api_output"] for q in requests(r)),
                        cache_write=lambda r: sum(q["api_cache_write"] for q in requests(r)))
        if all(latency(row["turns"]) for pair in pairs for row in pair):
            measures["first_request_ms"] = lambda row: sum(t["requests"][0]["ttft_ms"] for t in row["turns"])
            measures["cumulative_wait_ms"] = lambda row: sum(q["ttft_ms"] for q in requests(row))
        out[arm] = dict(pairs=len(pairs), unpaired=len(set(theirs) ^ set(arms[base])), base=describe([a for a, _ in pairs]), arm=describe([b for _, b in pairs]),
                        changes={name: change([(f(a), f(b)) for a, b in pairs]) for name, f in measures.items()},
                        per_pair=[dict(key=list(k), usd=[round(usd(a), 4), round(usd(b), 4)]) for k, (a, b) in zip(keys, pairs)])
    return out


if __name__ == "__main__":
    print(json.dumps(compare([row for path in sys.argv[1:] for row in load(Path(path))]), indent=1))
