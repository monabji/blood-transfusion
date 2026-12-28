#!/usr/bin/env python3
"""Split recorded Claude Haiku 5.5 benchmark cost by billing category.

Offline: reads recorded results and the rates in src/metrics/pricing.blood.

A request with a prompt over the model's threshold pays higher rates on all of its
tokens, so only per-request usage can be priced. The cache audit has it, and is
repriced from tokens. The agent eval records totals per task, so its cost is the
recorded one: write cost is the residual recorded_total - (input + read + output),
rejected unless it lies between the all-5m and all-1h price of the write tokens.
"""

import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path

from benchmark_controls import ATTEMPT_USAGE_RULE, attempt_cost

PRICING = Path(__file__).resolve().parents[1] / "src/metrics/pricing.blood"
MODEL = "claude-haiku-5-5"
KINDS = ("input", "read", "write", "output")
TOKENS = ("input", "read", "write_5m", "write_1h", "output")
# Argument order of `rates(...)` in pricing.blood.
ARGS = ("input", "write_5m", "write_1h", "read", "output")
CALL = r"rates\(([\d., ]+)\)"


class BreakdownError(ValueError):
    """Input that cannot be priced or reconciled."""


def parse_rates(args, path):
    values = [float(v) for v in args.split(",")] if args else []
    if len(values) != len(ARGS):
        raise BreakdownError(f"no complete {MODEL} pricing in {path}")
    rates = {kind: values[ARGS.index(kind)] for kind in TOKENS}
    if not 0 < rates["write_5m"] <= rates["write_1h"]:
        raise BreakdownError(f"unusable cache-write rates in {path}")
    return rates


def pricing_blocks(model, path):
    if not re.fullmatch(rf"(anthropic/)?{MODEL}(-\d{{8}})?", model.lower()):
        raise BreakdownError(f"unsupported model {model!r}: only {MODEL} is priced here")
    text = Path(path).read_text(encoding="utf-8")
    return (re.search(rf'"{MODEL}" => \.Some\({CALL}\)', text),
            re.search(rf'if id == "{MODEL}" \{{\s*return \.Some\(LongPromptTier \{{ '
                      rf"above_prompt_tokens: ([\d_]+), pricing: {CALL}", text))


def load_rates(model=MODEL, path=PRICING):
    """Rates for prompts up to the threshold."""
    base, _ = pricing_blocks(model, path)
    return parse_rates(base.group(1) if base else "", path)


def load_tier(model=MODEL, path=PRICING):
    """(threshold, rates for prompts longer than it)."""
    _, tier = pricing_blocks(model, path)
    if not tier:
        raise BreakdownError(f"no {MODEL} long-prompt tier in {path}")
    return int(tier.group(1).replace("_", "")), parse_rates(tier.group(2), path)


def prompt_tokens(req):
    """Input, cache writes and cache reads count toward the threshold. Output does not."""
    return sum(req[k] for k in TOKENS if k != "output")


def request_usd(req, rates, tier=None):
    """USD by kind for one request. Without `tier`, price as if there were no threshold."""
    if tier and prompt_tokens(req) > tier[0]:
        rates = tier[1]
    usd = {k: req[k] * rates[k] / 1e6 for k in TOKENS}
    usd["write"] = usd.pop("write_5m") + usd.pop("write_1h")
    return usd


def request_cost(req, rates, tier=None):
    return sum(request_usd(req, rates, tier).values())


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise BreakdownError(f"{path}: no data rows")
    return rows


def read_requests(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {arm: {t["turn"]: t for t in turns} for arm, turns in data["arms"].items()}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BreakdownError(f"{path}: not a per-request usage file") from exc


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


def summarize_turns(rows, requests, rates, tier):
    """Price each request, after checking that the requests add up to the recorded turns."""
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
        turn = requests.get(row["mode"], {}).get(int(num(row, "turn")))
        if not turn:
            raise BreakdownError(f"{label}: not recomputable, no per-request usage")
        reqs = turn["requests"]
        got = {k: sum(q[k] for q in reqs) for k in ("input", "read", "output")}
        got["write"] = sum(q["write_5m"] + q["write_1h"] for q in reqs)
        if got != tokens or len(reqs) != num(row, "requests"):
            raise BreakdownError(f"{label}: per-request usage does not add up to the turn")
        costs = [request_usd(q, rates, tier) for q in reqs]
        usd = {k: sum(c[k] for c in costs) for k in KINDS}
        total = sum(usd.values())
        mode = modes.setdefault(row["mode"], {
            "tokens": dict.fromkeys(KINDS, 0.0), "usd": dict.fromkeys(KINDS, 0.0),
            "total": 0.0, "recorded": 0.0, "untiered": 0.0, "reported": 0.0, "over": 0,
            "write_1h": 0, "largest": 0, "turns": 0, "requests": 0.0, "ttft_ms": 0.0,
            "total_ms": 0.0, "http_errors": 0.0, "wall_ms": 0.0})
        for kind in KINDS:
            mode["tokens"][kind] += tokens[kind]
            mode["usd"][kind] += usd[kind]
        mode["total"] += total
        mode["recorded"] += num(row, "cost_usd")
        mode["untiered"] += sum(request_cost(q, rates) for q in reqs)
        said = turn.get("claude_reported_usd")
        mode["reported"] = None if None in (said, mode["reported"]) else mode["reported"] + said
        mode["over"] += sum(prompt_tokens(q) > tier[0] for q in reqs)
        mode["largest"] = max(mode["largest"], *map(prompt_tokens, reqs))
        mode["write_1h"] += sum(q["write_1h"] for q in reqs)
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

        attempt_total = None
        if (row.get("attempt_usage_rule") == ATTEMPT_USAGE_RULE
                and str(row.get("attempt_usage_complete", "")).strip().lower() == "true"):
            attempt_total = attempt_cost({
                **row,
                "attempt_usage_complete": True,
                "total_attempt_actual_billed_usd": optional_num(row, "total_attempt_actual_billed_usd"),
            })
        if attempt_total is not None:
            attempts = {k: num(row, f"total_attempt_api_{c}") for k, c in (
                ("input", "input"), ("read", "cache_read"), ("output", "output"))}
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


def eval_prompt_bounds(path):
    """Upper bound on any single prompt per mode, from per-task totals.

    Cached prefixes only grow within a session, so the first main request read at most the
    average of the task's reads. Later prompts add at most all of the task's writes and input.
    One request per task is assumed to be a background request with no cache read.
    """
    bounds = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            r = json.loads(line)
            if r["turns"] < 2:
                raise BreakdownError(f"{path}: cannot bound a one-request task")
            bound = r["api_cache_read"] / (r["turns"] - 1) + r["api_cache_write"] + r["api_input"]
            bounds[r["mode"]] = max(bounds.get(r["mode"], 0), math.ceil(bound))
    return bounds


def reprice_table(modes):
    """Recorded and recomputed totals. Deliberately has no savings column."""
    usd = lambda v: "n/a" if v is None else f"${v:.4f}"
    return ["| Mode | Requests | Over threshold | Largest prompt | Recorded USD | Without tier "
            "| Recomputed USD | Claude Code reported |", "|:--|" + "--:|" * 7,
            *(f"| {name} | {m['requests']:.0f} | {m['over']} | {m['largest']:,} | "
              f"{usd(m['recorded'])} | {usd(m['untiered'])} | {usd(m['total'])} | "
              f"{usd(m['reported'])} |" for name, m in modes.items())]


def cost_table(modes, rates):
    lines = ["| Mode | " + " | ".join(k.title() for k in KINDS)
             + " | Total USD | Writes at 1h |", "|:--|" + "--:|" * 6]
    for name, mode in modes.items():
        cells = [f"{mode['usd'][k]:.6f} ({mode['usd'][k] / mode['total']:.1%})"
                 for k in KINDS]
        writes = mode["tokens"]["write"]
        spread = writes * (rates["write_1h"] - rates["write_5m"]) / 1e6
        if "write_1h" in mode:
            share = mode["write_1h"] / writes if writes else None
        else:
            share = (mode["usd"]["write"] - writes * rates["write_5m"] / 1e6) / spread \
                if spread else None
        ttl = "n/a" if share is None else f"{min(max(share, 0), 1):.1%}"
        lines.append(f"| {name} | " + " | ".join(cells)
                     + f" | {mode['total']:.6f} | {ttl} |")
    return lines


def render(turns, evals, rates, tier):
    out = [f"# Cost breakdown: {MODEL}", "",
           "USD per MTok (src/metrics/pricing.blood): "
           + ", ".join(f"{k} {v:g}" for k, v in rates.items()),
           f"Prompts over {tier[0]:,} tokens: "
           + ", ".join(f"{k} {v:g}" for k, v in tier[1].items()), "",
           "## Cache audit (all requests, repriced)", "", *reprice_table(turns), "",
           *cost_table(turns, rates), "",
           "| Mode | Turns | Requests | Mean TTFT/request | Summed request time "
           "| Summed command wall | HTTP errors |",
           "|:--|" + "--:|" * 6]
    for name, m in turns.items():
        ttft = f"{m['ttft_ms'] / m['requests']:.0f} ms" if m["requests"] else "n/a"
        wall = "n/a" if m["wall_ms"] is None else f"{m['wall_ms'] / 1000:.1f} s"
        out.append(f"| {name} | {m['turns']} | {m['requests']:.0f} | {ttft} | "
                   f"{m['total_ms'] / 1000:.1f} s | {wall} | {m['http_errors']:.0f} |")
    out += ["", "## Agent eval (observed final-attempt cost of evaluated tasks)", "",
            *cost_table(evals, rates), "",
            "| Mode | Passed | Avg turns | Avg wall | Median TTFT | All-attempt USD "
            "| Extra attempt USD | Retries | All-attempt wall | Transport-excluded |",
            "|:--|" + "--:|" * 9]
    for name, m in evals.items():
        total = m["attempt_total"]
        attempt_usd = "n/a" if total is None else f"{total:.6f}"
        extra_usd = "n/a" if total is None else f"{total - m['total']:.6f}"
        retries = "n/a" if m["retries"] is None else f"{m['retries']:.0f}"
        wall = "n/a" if m["attempt_wall_s"] is None else f"{m['attempt_wall_s']:.1f} s"
        out.append(
            f"| {name} | {m['tasks_passed']:.0f}/{m['tasks_evaluated']:.0f} | "
            f"{m['avg_turns']:.2f} | {m['avg_wall_time_s']:.2f} s | "
            f"{m['median_ttft_ms']:.0f} ms | {attempt_usd} | "
            f"{extra_usd} | {retries} | {wall} | {m['transport_excluded']:.0f} |")
    out += ["", "## Caveats", "",
            "- Costs are proxy-priced from API usage at list rates, not taken from an invoice.",
            "- Cache audit costs are recomputed from each request's tokens. Recorded USD is what "
            "the proxy stored at the time.",
            "- Agent eval costs are the recorded ones, priced without the long-prompt tier. Its "
            "write cost is the recorded total minus the other categories, checked against the "
            "5m-to-1h price range.",
            "- The eval CSV names no model. The rate check rejects totals that do not fit "
            f"{MODEL} rates, but cannot prove which model ran.",
            "- All-attempt USD includes discarded transport retries and excluded tasks. It requires "
            "versioned coverage confirming priced usage for every inference request. The Retries "
            "column counts discarded transport retries independently of cost.",
            "- n/a indicates missing data or unproven billing coverage.",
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
    parser.add_argument("--requests", required=True, help="cache-audit per-request usage JSON")
    parser.add_argument("--eval", required=True, help="agent-eval per-mode CSV")
    parser.add_argument("--model", default=MODEL, help="model that produced both CSVs")
    args = parser.parse_args(argv)
    try:
        rates, tier = load_rates(args.model), load_tier(args.model)
        turns = summarize_turns(read_rows(args.turns), read_requests(args.requests), rates, tier)
        print(render(turns, summarize_eval(read_rows(args.eval), rates), rates, tier))
    except (BreakdownError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
