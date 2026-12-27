#!/usr/bin/env python3
"""Split recorded Claude Haiku 5.5 benchmark cost by billing category.

Offline: reads the two result CSVs and the rates in src/metrics/pricing.blood.
The CSVs do not record the 5m/1h cache-write split, so write cost is the residual
recorded_total - (input + read + output), rejected unless it lies between the
all-5m and all-1h price of the recorded write tokens.
"""

import argparse
import csv
import math
import re
import sys
from pathlib import Path

PRICING = Path(__file__).resolve().parents[1] / "src/metrics/pricing.blood"
MODEL = "claude-haiku-5-5"
PRICING_KEY = "claude-haiku-5"
KINDS = ("input", "read", "write", "output")
RATES = {
    "input": "input_per_mtok",
    "read": "cache_read_per_mtok",
    "write_5m": "cache_write_5m_per_mtok",
    "write_1h": "cache_write_1h_per_mtok",
    "output": "output_per_mtok",
}


class BreakdownError(ValueError):
    """Input that cannot be priced or reconciled."""


def load_rates(model=MODEL, path=PRICING):
    if not re.fullmatch(rf"(anthropic/)?{MODEL}(-\d{{8}})?", model.lower()):
        raise BreakdownError(f"unsupported model {model!r}: only {MODEL} is priced here")
    block = re.search(
        rf'if m\.starts_with\("{PRICING_KEY}"\) \{{\s*return \.Some\(ModelPricing \{{(.*?)\}}\)',
        Path(path).read_text(encoding="utf-8"),
        re.S,
    )
    fields = dict(re.findall(r"(\w+):\s*([\d.]+)", block.group(1))) if block else {}
    try:
        rates = {kind: float(fields[field]) for kind, field in RATES.items()}
    except KeyError as exc:
        raise BreakdownError(f"no complete {PRICING_KEY} pricing in {path}") from exc
    if not 0 < rates["write_5m"] <= rates["write_1h"]:
        raise BreakdownError(f"unusable cache-write rates in {path}")
    return rates


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise BreakdownError(f"{path}: no data rows")
    return rows


def num(row, key):
    try:
        value = float(row[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise BreakdownError(f"missing or non-numeric {key}") from exc
    if not math.isfinite(value) or value < 0:
        raise BreakdownError(f"invalid {key}: {value}")
    return value


def optional_num(row, key):
    """None when an older CSV lacks the column or the runner left it blank."""
    return num(row, key) if row.get(key) not in (None, "") else None


def split_cost(tokens, total, rates, tolerance, label):
    """Return USD by kind; `total` is the recorded cost being explained."""
    if total <= 0:
        raise BreakdownError(f"{label}: unpriced (recorded cost is zero)")
    usd = {k: tokens[k] * rates[k] / 1e6 for k in ("input", "read", "output")}
    usd["write"] = total - sum(usd.values())
    low, high = (tokens["write"] * rates[k] / 1e6 for k in ("write_5m", "write_1h"))
    if not low - tolerance <= usd["write"] <= high + tolerance:
        raise BreakdownError(
            f"{label}: write residual ${usd['write']:.8f} outside "
            f"[${low:.8f}, ${high:.8f}]; wrong model/rates, unpriced rows or bad usage"
        )
    return usd


def summarize_turns(rows, rates):
    modes, seen = {}, set()
    for row in rows:
        label = f"turns {row.get('mode')}/{row.get('turn')}"
        if row.get("driver") != "claude":
            raise BreakdownError(f"{label}: driver {row.get('driver')!r} is not claude")
        if (row["mode"], row["turn"]) in seen:
            raise BreakdownError(f"{label}: duplicate row")
        seen.add((row["mode"], row["turn"]))
        if num(row, "tap_ok") != 1:
            raise BreakdownError(f"{label}: usage tap incomplete")
        tokens = {k: num(row, c) for k, c in zip(
            KINDS, ("api_input", "api_cache_read", "api_cache_write", "api_output"))}
        total = num(row, "cost_usd")
        usd = split_cost(tokens, total, rates, 1e-9, label)
        mode = modes.setdefault(row["mode"], {
            "tokens": dict.fromkeys(KINDS, 0.0), "usd": dict.fromkeys(KINDS, 0.0),
            "total": 0.0, "turns": 0, "requests": 0.0, "ttft_ms": 0.0,
            "total_ms": 0.0, "http_errors": 0.0, "wall_ms": 0.0})
        for kind in KINDS:
            mode["tokens"][kind] += tokens[kind]
            mode["usd"][kind] += usd[kind]
        mode["total"] += total
        mode["turns"] += 1
        for key in ("requests", "ttft_ms", "total_ms", "http_errors"):
            mode[key] += num(row, key)
        wall = optional_num(row, "wall_ms")
        mode["wall_ms"] = None if None in (wall, mode["wall_ms"]) else mode["wall_ms"] + wall
    return modes


def summarize_eval(rows, rates):
    modes = {}
    for row in rows:
        name = row.get("mode")
        label = f"eval {name}"
        if name in modes:
            raise BreakdownError(f"{label}: duplicate row")
        if row.get("cost_provenance") != "proxy_priced":
            raise BreakdownError(f"{label}: unpriced ({row.get('cost_provenance')!r})")
        if num(row, "tap_ok_rate_pct") != 100:
            raise BreakdownError(f"{label}: usage tap incomplete")
        tokens = {k: num(row, c) for k, c in zip(KINDS, (
            "total_api_input", "total_api_cache_read",
            "total_api_cache_write", "total_api_output"))}
        total = num(row, "actual_billed_usd")
        # The runner rounds each attempt, task and mode total to 8 decimals.
        tolerance = 2e-8 * (num(row, "tasks_total") + 1)
        usd = split_cost(tokens, total, rates, tolerance, label)

        attempt_total = num(row, "total_attempt_actual_billed_usd")
        attempts = {k: num(row, f"total_attempt_api_{c}") for k, c in (
            ("input", "input"), ("read", "cache_read"), ("output", "output"))}
        # Older CSVs lack attempt cache writes; evaluated writes are their floor.
        floor = sum(attempts[k] * rates[k] for k in attempts) / 1e6 + usd["write"]
        if attempt_total < floor - 2 * tolerance or any(
                attempts[k] < tokens[k] for k in attempts):
            raise BreakdownError(f"{label}: all-attempt totals below evaluated usage")
        modes[name] = {
            "tokens": tokens, "usd": usd, "total": total,
            "attempt_total": attempt_total,
            **{k: num(row, k) for k in (
                "tasks_total", "tasks_evaluated", "transport_excluded", "tasks_passed",
                "avg_turns", "avg_wall_time_s", "median_ttft_ms")},
            "retries": optional_num(row, "retries"),
            "attempt_wall_s": optional_num(row, "total_attempt_wall_s"),
        }
    return modes


def cost_table(modes, rates):
    lines = ["| Mode | " + " | ".join(k.title() for k in KINDS)
             + " | Total USD | Writes at 1h |", "|:--|" + "--:|" * 6]
    for name, mode in modes.items():
        cells = [f"{mode['usd'][k]:.6f} ({mode['usd'][k] / mode['total']:.1%})"
                 for k in KINDS]
        writes = mode["tokens"]["write"]
        spread = writes * (rates["write_1h"] - rates["write_5m"]) / 1e6
        share = (mode["usd"]["write"] - writes * rates["write_5m"] / 1e6) / spread \
            if spread else None
        ttl = "n/a" if share is None else f"{min(max(share, 0), 1):.1%}"
        lines.append(f"| {name} | " + " | ".join(cells)
                     + f" | {mode['total']:.6f} | {ttl} |")
    return lines


def render(turns, evals, rates):
    out = [f"# Cost breakdown: {MODEL}", "",
           "USD per MTok (src/metrics/pricing.blood): "
           + ", ".join(f"{k} {v:g}" for k, v in rates.items()), "",
           "## Cache audit (all requests)", "", *cost_table(turns, rates), "",
           "| Mode | Turns | Requests | Mean TTFT/request | Summed request time "
           "| Summed command wall | HTTP errors |",
           "|:--|" + "--:|" * 6]
    for name, m in turns.items():
        ttft = f"{m['ttft_ms'] / m['requests']:.0f} ms" if m["requests"] else "n/a"
        wall = "n/a" if m["wall_ms"] is None else f"{m['wall_ms'] / 1000:.1f} s"
        out.append(f"| {name} | {m['turns']} | {m['requests']:.0f} | {ttft} | "
                   f"{m['total_ms'] / 1000:.1f} s | {wall} | {m['http_errors']:.0f} |")
    out += ["", "## Agent eval (final attempt of evaluated tasks)", "",
            *cost_table(evals, rates), "",
            "| Mode | Passed | Avg turns | Avg wall | Median TTFT | All-attempt USD "
            "| Extra attempt USD | Retries | All-attempt wall | Transport-excluded |",
            "|:--|" + "--:|" * 9]
    for name, m in evals.items():
        extra = m["attempt_total"] - m["total"]
        retries = "n/a" if m["retries"] is None else f"{m['retries']:.0f}"
        wall = "n/a" if m["attempt_wall_s"] is None else f"{m['attempt_wall_s']:.1f} s"
        out.append(
            f"| {name} | {m['tasks_passed']:.0f}/{m['tasks_evaluated']:.0f} | "
            f"{m['avg_turns']:.2f} | {m['avg_wall_time_s']:.2f} s | "
            f"{m['median_ttft_ms']:.0f} ms | {m['attempt_total']:.6f} | "
            f"{extra:.6f} | {retries} | {wall} | {m['transport_excluded']:.0f} |")
    out += ["", "## Caveats", "",
            "- Costs are proxy-priced from API usage at list rates, not taken from an invoice.",
            "- Write cost is the recorded total minus the other categories, so categories sum "
            "to the total by construction. The independent check is that this residual falls "
            "within the 5m-to-1h price range (each turn; each eval mode).",
            "- The CSVs name no model. The rate check rejects totals that do not fit "
            f"{MODEL} rates, but cannot prove which model ran.",
            "- All-attempt cost adds discarded transport retries and excluded tasks "
            "and is not split by category here. $0 extra does not prove zero retries; use "
            "the Retries column.",
            "- n/a means the CSV does not record that value (older runner versions), not zero.",
            "- Extra agent turns are normal billed requests, not transport retries.",
            "- Avg wall covers the final attempt's agent command only. All-attempt wall sums "
            "every task, including excluded ones, with setup, verification, cleanup, retries "
            "and backoff; tasks may run concurrently, so it is not elapsed suite time. Median TTFT is the median of per-run medians.",
            "- Cache-audit request time sums proxy requests. Command wall sums each "
            "turn's full command, including proxy and agent startup.",
            "- Agent paths and server cache state vary, so small differences between modes "
            "are not evidence of savings or speedup."]
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--turns", required=True, help="cache-audit per-turn CSV")
    parser.add_argument("--eval", required=True, help="agent-eval per-mode CSV")
    parser.add_argument("--model", default=MODEL, help="model that produced both CSVs")
    args = parser.parse_args(argv)
    try:
        rates = load_rates(args.model)
        print(render(summarize_turns(read_rows(args.turns), rates),
                     summarize_eval(read_rows(args.eval), rates), rates))
    except (BreakdownError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
