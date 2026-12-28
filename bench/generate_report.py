#!/usr/bin/env python3
"""Deterministic Markdown benchmark report generator for TRANSFUSION.

Zero external dependencies (Python 3 stdlib only). Reads raw JSON/CSV artifacts
from --results-dir and emits a reproducible, honest report (default:
bench/RESULTS.md) with zero hardcoded benchmark numbers.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import bill_breakdown
from benchmark_controls import priced

BUCKET_ORDER = [
    "10kb-25kb",
    "25kb-100kb",
    "100kb-250kb",
    "250kb-500kb",
    "500kb-1mb",
    "1mb-2mb",
]
TARGET_1MS_BUCKETS = ("10kb-25kb", "25kb-100kb", "100kb-250kb")

MODES = ("passthrough", "safe", "balanced", "aggressive")

# The cache audit can also have an arm that ran Claude Code with no proxy.
ARMS = ("direct", *MODES)

MODE_LABELS = {
    "direct": "No proxy",
    "passthrough": "Passthrough",
    "safe": "Safe",
    "balanced": "Balanced",
    "aggressive": "Aggressive",
}


def load_json_optional(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_csv_optional(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except (OSError, csv.Error):
        return []


def safe_float(val: Any, default: Optional[float] = 0.0) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        out = float(val)
        if math.isnan(out) or math.isinf(out):
            return default
        return out
    except (ValueError, TypeError):
        return default


def safe_int(val: Any, default: int = 0) -> int:
    f = safe_float(val, None)
    if f is None:
        return default
    return int(round(f))


def md_cell(val: Any) -> str:
    """Escape pipes, backticks, and newlines in dynamic Markdown table cells."""
    s = str(val) if val is not None else ""
    s = s.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    s = s.replace("|", "\\|").replace("`", "\\`")
    return s


def fmt_int(v: Any) -> str:
    f = safe_float(v, None)
    if f is None:
        return "n/a"
    return f"{int(round(f)):,}"


def fmt_us(v: Any) -> str:
    us = safe_float(v, None)
    if us is None:
        return "n/a"
    if us >= 1000:
        return f"{us:,.0f} µs ({us / 1000.0:.2f} ms)"
    return f"{us:,.0f} µs"


def fmt_bytes(b: Any) -> str:
    n = safe_float(b, None)
    if n is None:
        return "n/a"
    if n >= 1_073_741_824:
        return f"{n / 1_073_741_824.0:.2f} GiB"
    if n >= 1_048_576:
        return f"{n / 1_048_576.0:.2f} MiB"
    if n >= 1_024:
        return f"{n / 1_024.0:.1f} KiB"
    return f"{int(round(n)):,} B"


def fmt_pct(num: float, den: float) -> str:
    if den <= 0:
        return "n/a"
    return f"{(num / den) * 100.0:.1f}%"


def _rss_with_source(entry: Dict[str, Any]) -> Tuple[Optional[float], str]:
    explicit = entry.get("rss_source")
    if entry.get("peak_rss_kib") is not None:
        val = safe_float(entry.get("peak_rss_kib"), None)
        if val is not None:
            return val / 1024.0, str(explicit) if explicit else "VmHWM"
    if entry.get("external_peak_rss_kib") is not None:
        val = safe_float(entry.get("external_peak_rss_kib"), None)
        if val is not None:
            return val / 1024.0, str(explicit) if explicit else "ru_maxrss"
    return None, "n/a"


def _resolve_cost_provenance(bench3: Dict[str, Any], summary: Dict[str, Any], modes: Sequence[str]) -> str:
    top = bench3.get("cost_provenance")
    if isinstance(top, str) and top.strip():
        return top.strip()
    for m in modes:
        entry = summary.get(m)
        if isinstance(entry, dict):
            val = entry.get("cost_provenance")
            if isinstance(val, str) and val.strip():
                return val.strip()
    return "unpriced_or_free_tier"


def _rel_link(target: Path, base_dir: Path) -> str:
    try:
        return os.path.relpath(target, base_dir).replace(os.sep, "/")
    except ValueError:
        return str(target)


def _power_state_str(meta: Dict[str, Any]) -> str:
    bits: List[str] = []
    if meta.get("power_profile"):
        bits.append(f"power profile: `{md_cell(meta['power_profile'])}`")
    governor = meta.get("cpu_governor") or meta.get("governor")
    if governor:
        bits.append(f"governor: `{md_cell(governor)}`")
    if meta.get("cpu_freq_ghz"):
        bits.append(f"freq: `{md_cell(meta['cpu_freq_ghz'])} GHz`")
    elif meta.get("cpu_freq_khz"):
        khz = safe_float(meta.get("cpu_freq_khz"), None)
        if khz is not None:
            bits.append(f"freq: `{khz / 1_000_000.0:.2f} GHz`")
    elif meta.get("cpu_mhz"):
        mhz = safe_float(meta.get("cpu_mhz"), None)
        if mhz is not None:
            bits.append(f"freq: `{mhz / 1000.0:.2f} GHz`")
    return ", ".join(bits) if bits else "not recorded in `bench1_microbench.json` metadata"


def _change(new: Optional[float], base: Optional[float]) -> str:
    if new is None or not base:
        return "n/a"
    return f"{(new / base - 1) * 100:+.1f}%"


def _audit_totals(part_b: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out = {}
    for m in ARMS:
        entry = part_b.get(m)
        if isinstance(entry, dict) and isinstance(entry.get("totals"), dict):
            out[m] = entry["totals"]
    return out


def _audit_base(rows: Dict[str, Any]) -> str:
    return "direct" if "direct" in rows else "passthrough"


def _audit_problem(part_b: Dict[str, Any]) -> Optional[str]:
    """Why a live Claude Code audit cannot support a savings claim, or None if it can."""
    if part_b.get("driver") != "claude":
        return None
    setup = part_b.get("setup") if isinstance(part_b.get("setup"), dict) else {}
    if setup.get("tool_loading") != "default":
        return (
            "it ran Claude Code with `--tools Read`. That removes ToolSearch, so every request carried all "
            "MCP tool schemas, which a normal session defers. The baseline is inflated, and most of what "
            "`aggressive` removed was schemas that normal users never send"
        )
    if not setup.get("comparable"):
        return "its arms started with different cache warmth"
    return None


def _attempt_cost(s: Dict[str, Any]) -> Optional[float]:
    """Cost of every recorded attempt, including discarded transport retries."""
    if s.get("attempt_usage_complete") is not True:
        return None
    return safe_float(s.get("total_attempt_actual_billed_usd"), None)


def _attempt_wall(s: Dict[str, Any]) -> Optional[float]:
    return safe_float(s.get("total_attempt_wall_s"), None)


def _audit_wall(t: Dict[str, Any]) -> Optional[float]:
    ms = safe_float(t.get("wall_ms"), None)
    return ms / 1000.0 if ms is not None else None


def _per_mode(values: Dict[str, str]) -> str:
    return " · ".join(f"`{m}` {values[m]}" for m in ARMS if m in values)


def _cost_time_summary(
    rows: Dict[str, Dict[str, Any]],
    cost: Callable[[Dict[str, Any]], Optional[float]],
    wall: Callable[[Dict[str, Any]], Optional[float]],
) -> str:
    base_name = _audit_base(rows)
    base = rows.get(base_name, {})
    out = {}
    for m, row in rows.items():
        c, w = cost(row), wall(row)
        if c is None:
            continue
        w_str = f"{w:.1f} s" if w is not None else "n/a"
        if m == base_name:
            out[m] = f"**${c:.4f}** / {w_str}"
        else:
            out[m] = f"**{_change(c, cost(base))}** / {_change(w, wall(base))}"
    return _per_mode(out)


def _reprice_audit(turns: Path, requests: Path) -> Tuple[Dict[str, Any], str]:
    """Audit cost recomputed from per-request tokens, or the reason it cannot be."""
    try:
        return bill_breakdown.summarize_turns(
            bill_breakdown.read_rows(turns), bill_breakdown.read_requests(requests),
            bill_breakdown.load_rates(), bill_breakdown.load_tier()), ""
    except (bill_breakdown.BreakdownError, OSError, KeyError) as exc:
        return {}, str(exc)


def _eval_tier_note(runs: Path) -> str:
    try:
        bounds = bill_breakdown.eval_prompt_bounds(runs)
        limit = bill_breakdown.load_tier()[0]
    except (bill_breakdown.BreakdownError, OSError, KeyError, ValueError) as exc:
        return f"**Price tier not checked:** {md_cell(exc)}. These costs may be too low."
    if max(bounds.values()) > limit:
        return (f"**Price tier not recomputable:** some prompts may exceed {limit:,} tokens and only per-task "
                "totals were recorded, so these costs may be too low.")
    return (f"**Price tier:** these costs use the rates for prompts up to {limit:,} tokens. Only per-task totals "
            f"were recorded, but they bound the largest possible prompt at about {max(bounds.values()):,} tokens "
            "(assuming cached prefixes only grow within a session and one background request per task), so no "
            "recomputation was needed. These runs did not restrict `--tools`.")


def _eval_bill_table(path: Path) -> List[str]:
    """Token-type cost split, or the reason it cannot be reconciled."""
    try:
        rates = bill_breakdown.load_rates()
        return bill_breakdown.cost_table(
            bill_breakdown.summarize_eval(bill_breakdown.read_rows(path), rates), rates)
    except (bill_breakdown.BreakdownError, OSError, KeyError) as exc:
        return [f"*Breakdown not available from `{md_cell(path.name)}`: {md_cell(exc)}.*"]


def _render_live_audit_section(
    title: str,
    part_b: Dict[str, Any],
    turns_csv: Optional[List[Dict[str, str]]] = None,
    cost_col_header: str = "Usage-priced USD",
    cost_note: Optional[str] = None,
    quotable: bool = True,
) -> List[str]:
    out: List[str] = [f"### {title}", ""]
    driver = md_cell(part_b.get("driver", "unknown"))
    skipped = bool(part_b.get("skipped", False))
    out.append(f"- **Driver:** `{driver}`")
    out.append(f"- **Skipped:** `{skipped}`")
    out.append("")
    if skipped:
        out.append("*Live audit was skipped.*")
        out.append("")
        return out

    mode_entries = [
        (m, part_b[m])
        for m in ARMS
        if isinstance(part_b.get(m), dict)
    ]
    if not mode_entries:
        out.append("*No mode telemetry rows recorded.*")
        out.append("")
        return out

    out.append(f"| Mode | Reqs | API Input | Cache Read | Cache Write | Output | Cache Hit % | Proxy Total | New Stripped | Replayed Stripped | {cost_col_header} | Fail-Open | HTTP Err |")
    out.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for m, entry in mode_entries:
        t = entry.get("totals", {}) if isinstance(entry.get("totals"), dict) else {}
        ai = safe_int(t.get("api_input", 0))
        cr = safe_int(t.get("api_cache_read", 0))
        cw = safe_int(t.get("api_cache_write", 0))
        ao = safe_int(t.get("api_output", 0))
        den = ai + cr + cw
        cost = safe_float(t.get("cost_usd"), None)
        cost_str = f"${cost:.4f}" if cost is not None else "n/a"
        out.append(
            f"| {md_cell(MODE_LABELS.get(m, m))} | {fmt_int(t.get('requests', 0))} | {fmt_int(ai)} | "
            f"{fmt_int(cr)} | {fmt_int(cw)} | {fmt_int(ao)} | {fmt_pct(cr, den)} | "
            f"{fmt_us(t.get('proxy_us'))} | {fmt_bytes(t.get('new_stripped_bytes'))} | "
            f"{fmt_bytes(t.get('replayed_stripped_bytes'))} | {cost_str} | "
            f"{fmt_int(t.get('fail_open', 0))} | {fmt_int(t.get('http_errors', 0))} |"
        )
    out.append("")
    if cost_note:
        out.append(cost_note)
        out.append("")

    totals = _audit_totals(part_b)
    base_name = _audit_base(totals)
    base = totals.get(base_name, {})
    base_cost, base_wall = safe_float(base.get("cost_usd"), None), _audit_wall(base)
    out.append(f"| Mode | Cost vs {base_name} | Command wall | Wall vs {base_name} | Summed request time | Mean TTFT/request | First-turn cache read |")
    out.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for m, t in totals.items():
        reqs = safe_float(t.get("requests"), None)
        ttft = safe_float(t.get("ttft_ms"), None)
        req_ms = safe_float(t.get("total_ms"), None)
        wall = _audit_wall(t)
        ttft_str = f"{ttft / reqs:,.0f} ms" if reqs and ttft is not None else "n/a"
        req_str = f"{req_ms / 1000.0:.1f} s" if req_ms is not None else "n/a"
        wall_str = f"{wall:.1f} s" if wall is not None else "n/a"
        is_base = m == base_name
        cost_change = _change(safe_float(t.get("cost_usd"), None), base_cost) if quotable else "not valid"
        out.append(
            f"| {md_cell(MODE_LABELS.get(m, m))} | "
            f"{'baseline' if is_base else cost_change} | {wall_str} | "
            f"{'baseline' if is_base else _change(wall, base_wall)} | {req_str} | {ttft_str} | "
            f"{fmt_int(part_b[m].get('first_turn_cache_read'))} |"
        )
    out.append("")
    out.append(
        "Totals include every recorded proxy request. Command wall includes agent and proxy startup. "
        "First-turn cache read shows how warm the provider cache was before a mode started, "
        "so unequal values mean the modes did not start from the same cache state."
    )
    out.append("")

    # Optional turn-by-turn table
    rows = turns_csv if turns_csv else []
    if not rows:
        for _m, entry in mode_entries:
            if isinstance(entry.get("turns"), list):
                rows.extend(r for r in entry["turns"] if isinstance(r, dict))
    if rows:
        out.append("<details>")
        out.append("<summary>Turn-by-turn live cache telemetry</summary>")
        out.append("")
        out.append("| Mode | Turn | Reqs | API Input | Cache Read | Cache Write | Output | Hit % | Proxy µs | Mean TTFT ms | Command wall ms | New Stripped | " + cost_col_header + " |")
        out.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for r in rows:
            ai = safe_float(r.get("api_input"), 0.0) or 0.0
            cr = safe_float(r.get("api_cache_read"), 0.0) or 0.0
            cw = safe_float(r.get("api_cache_write"), 0.0) or 0.0
            den = ai + cr + cw
            # The recorder sums TTFT over the turn's requests.
            reqs = safe_float(r.get("requests"), None)
            ttft = safe_float(r.get("ttft_ms"), None)
            mean_ttft = ttft / reqs if reqs and ttft is not None else None
            usd = safe_float(r.get("cost_usd"), None)
            usd_str = f"${usd:.6f}" if usd is not None else "n/a"
            out.append(
                f"| {md_cell(r.get('mode', ''))} | {md_cell(r.get('turn', ''))} | {md_cell(r.get('requests', ''))} | "
                f"{fmt_int(ai)} | {fmt_int(cr)} | {fmt_int(cw)} | {fmt_int(r.get('api_output', 0))} | "
                f"{fmt_pct(cr, den)} | {fmt_int(r.get('proxy_us'))} | "
                f"{fmt_int(mean_ttft)} | {fmt_int(r.get('wall_ms'))} | {fmt_bytes(r.get('new_stripped_bytes'))} | {usd_str} |"
            )
        out.append("")
        out.append("</details>")
        out.append("")
    return out


def _correction(audit: Optional[Dict[str, Any]], repriced: Dict[str, Any], error: str) -> List[str]:
    """Prominent notice for a live audit that must not be quoted. Empty when it is valid."""
    part_b = audit.get("part_b") if isinstance(audit, dict) else None
    if not isinstance(part_b, dict) or part_b.get("skipped"):
        return []
    problem = _audit_problem(part_b)
    if not problem:
        return []
    out = ["> [!WARNING]", f"> **Do not quote the Benchmark 2C cost results as savings.** The run is not a fair comparison: {problem}."]
    if any(abs(m["recorded"] - m["total"]) > 1e-6 for m in repriced.values()):
        limit, _ = bill_breakdown.load_tier()
        costs = {m: f"${v['recorded']:.4f} → **${v['total']:.4f}**" for m, v in repriced.items()}
        out += [">", f"> **The recorded costs were also wrong.** They ignored Claude Haiku 5.5's 5× price for prompts over {limit:,} tokens. "
                f"Recomputed from per-request tokens: {_per_mode(costs)}. The gaps between modes look larger now only because the inflated "
                "prompts sat close to that threshold. They are not savings a normal session would see."]
    elif not repriced:
        out += [">", f"> The recorded costs could not be recomputed: {md_cell(error)}."]
    return [*out, ""]


def _growth_section(growth: Optional[Dict[str, Any]], rss: Optional[Dict[str, Any]], chart: str) -> List[str]:
    """Benchmark 4. Cold and warm turns are always separate tables, and neither is an overall figure."""
    rows = [r for r in (growth or {}).get("rows", []) if isinstance(r, dict)]
    if not rows:
        return []
    by_key = {(r["phase"], r["size"], r["binary"]): r for r in rows}
    sizes = list(dict.fromkeys(r["size"] for r in rows))
    hosts = [r["host"] for r in rows if isinstance(r.get("host"), dict)]
    loads = [h["loadavg"][0] for h in hosts if h.get("loadavg")]
    out = [
        "## Benchmark 4 — Growing Sessions: Cold vs. Warm Turns",
        "",
        "Agents resend the whole conversation every turn. The proxy keeps the previous request of each session in memory and only scans and compresses what is new. "
        f"Each session here starts at the listed size and grows by 2–14 KiB on each of {fmt_int(growth.get('turns'))} turns, in `{md_cell(growth.get('mode'))}` mode. "
        "**Before** and **after** are the proxy without and with this change, and both sent byte-identical requests.",
        "",
        "> [!IMPORTANT]",
        "> **Warm numbers are not overall numbers.** They only describe later turns of a session that is still in memory. The first turn costs the cold time. A session dropped from memory falls back to the before time, and rewritten history can cost up to the cold time. For mixed payloads, use Benchmark 1.",
        "",
        f"![Growing sessions]({chart})",
        "",
    ]
    for phase, title in (("cold", "Cold turns (empty caches)"), ("warm", "Warm turns (session already in memory)")):
        out += [
            f"### {title}",
            "",
            "| Session size | Samples | Before p50 / p95 / p99 (µs) | After p50 / p95 / p99 (µs) | p50 change | p95 change |",
            "| :--- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for size in sizes:
            old, new = by_key.get((phase, size, "before")), by_key.get((phase, size, "after"))
            if not new:
                continue
            cell = lambda r: "n/a" if not r else " / ".join(fmt_int(r[k]) for k in ("p50_us", "p95_us", "p99_us"))
            change = lambda k: _change(safe_float(new[k], None), safe_float(old[k], None) if old else None)
            out.append(f"| `{md_cell(size)}` | {fmt_int(new.get('n'))} | {cell(old)} | {cell(new)} | {change('p50_us')} | {change('p95_us')} |")
        out.append("")
    if loads:
        out += [f"Recorded with governor `{md_cell(hosts[0].get('governor'))}` and a 1-minute load average of {min(loads):.2f}–{max(loads):.2f} on a machine that was otherwise idle.", ""]

    runs = [r for r in (rss or {}).get("rows", []) if isinstance(r, dict)]
    if runs:
        out += [
            "### Memory and latency with concurrent ~2 MiB sessions",
            "",
            f"The real proxy, with every session sending its turns at the same moment. Values are the median of {fmt_int(rss.get('repeats'))} runs, with the range in brackets. "
            "Latency is the proxy's own time per request, including contention between sessions, so it is higher than in the tables above.",
            "",
            "| Sessions | Store | Build | RSS after run (MiB) | Peak RSS (MiB) | Cold p50 (µs) | Warm p50 (µs) | Warm p95 (µs) |",
            "| ---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
        ]
        groups: Dict[Tuple[int, str, str], List[Dict[str, Any]]] = {}
        for r in runs:
            groups.setdefault((r["sessions"], r["store"], r["binary"]), []).append(r)

        def spread(rs: List[Dict[str, Any]], key: str) -> str:
            vals = sorted(r[key] for r in rs)
            return f"{fmt_int(vals[len(vals) // 2])} [{fmt_int(vals[0])}–{fmt_int(vals[-1])}]"

        for (n, store, name), rs in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] == "after")):
            cells = " | ".join(spread(rs, k) for k in ("rss_mib", "peak_mib", "cold_p50_us", "warm_p50_us", "warm_p95_us"))
            out.append(f"| {n} | {'SQLite' if store == 'sqlite' else 'memory only'} | {name} | {cells} |")
        slower: List[str] = []
        for key, label in (("warm_p95_us", "warm p95"), ("cold_p50_us", "cold p50")):
            for (n, store, name), rs in sorted(groups.items()):
                base = groups.get((n, store, "before"))
                if name != "after" or not base:
                    continue
                mid = lambda g: sorted(r[key] for r in g)[len(g) // 2]
                if mid(rs) > mid(base):
                    slower.append(f"{label} with {n} sessions, {'SQLite' if store == 'sqlite' else 'memory only'} ({_change(mid(rs), mid(base))})")
        out += [
            "",
            "This benchmark used the earlier 48 MiB checkpoint cap and 16 slots. The current cap is 96 MiB across 16 slots. When the active sessions do not fit, the oldest is dropped and its next turn takes the full path and stores the session again.",
            "",
        ]
        if slower:
            out += [f"**Slower than before in these runs:** {' · '.join(slower)}.", ""]
    return out


def build_report(
    res_dir: Path,
    charts_dir: Path,
    out_path: Path,
    bench3_override: Optional[Path] = None,
    anthropic_override: Optional[Path] = None,
) -> str:
    bench1 = load_json_optional(res_dir / "bench1_microbench.json")
    buckets_csv = load_csv_optional(res_dir / "bench1_latency_by_bucket.csv")
    pass_csv = load_csv_optional(res_dir / "bench1_pass_attribution.csv")
    bench2 = load_json_optional(res_dir / "bench2_cache_audit.json")
    turns_csv = load_csv_optional(res_dir / "bench2_cache_turns.csv")
    bench3 = load_json_optional(bench3_override if bench3_override else res_dir / "bench3_agent_eval.json")
    anth_path = anthropic_override if anthropic_override else res_dir / "bench2_cache_audit_anthropic.json"
    anthropic_audit = load_json_optional(anth_path)
    anth_turns_path = anth_path.with_name(
        anth_path.name.replace("bench2_cache_audit", "bench2_cache_turns")
    ).with_suffix(".csv")
    anth_repriced, anth_reprice_error = _reprice_audit(
        anth_turns_path,
        anth_path.with_name(anth_path.name.replace("bench2_cache_audit", "bench2_cache_requests")),
    )
    eval_csv_path = (bench3_override if bench3_override else res_dir / "bench3_agent_eval.json").with_suffix(".csv")

    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    chart_base = out_path.parent
    c_lat = _rel_link(charts_dir / "latency_comparison.svg", chart_base)
    c_cache = _rel_link(charts_dir / "cache_integrity.svg", chart_base)
    c_eval = _rel_link(charts_dir / "agent_ab_eval.svg", chart_base)
    c_pass = _rel_link(charts_dir / "pass_attribution.svg", chart_base)
    c_growth = _rel_link(charts_dir / "growth_cold_warm.svg", chart_base)

    lines: List[str] = [
        "# TRANSFUSION — Phase 5 Benchmark Report",
        "",
        f"> **Generated:** {today} UTC · **Generator:** `bench/generate_report.py` (100% computed from raw JSON/CSV artifacts, zero hardcoded numbers)",
        "",
        *_correction(anthropic_audit, anth_repriced, anth_reprice_error),
        "## TL;DR Executive Summary",
        "",
        "| Metric | Value | Source |",
        "| :--- | :--- | :--- |",
    ]

    b1_corpus_n = 0
    b1_samples_n = 0
    bucket_1ms_status: Dict[str, Optional[float]] = {b: None for b in TARGET_1MS_BUCKETS}
    bkt_100_node_speedup: Optional[float] = None
    bkt_100_py_speedup: Optional[float] = None

    if bench1 and isinstance(bench1.get("runs"), dict):
        runs = bench1["runs"]
        b1_bal = runs.get("balanced", {}).get("blood", {}) if isinstance(runs.get("balanced"), dict) else {}
        b1_safe = runs.get("safe", {}).get("blood", {}) if isinstance(runs.get("safe"), dict) else {}
        n_bal = runs.get("balanced", {}).get("node", {}) if isinstance(runs.get("balanced"), dict) else {}
        p_bal = runs.get("balanced", {}).get("python", {}) if isinstance(runs.get("balanced"), dict) else {}
        sr_b = b1_bal.get("session_replay", {}) if isinstance(b1_bal, dict) else {}
        sr_n = n_bal.get("session_replay", {}) if isinstance(n_bal, dict) else {}
        sr_p = p_bal.get("session_replay", {}) if isinstance(p_bal, dict) else {}
        sav_b = b1_bal.get("savings", {}) if isinstance(b1_bal, dict) else {}
        sav_s = b1_safe.get("savings", {}) if isinstance(b1_safe, dict) else {}

        b1_corpus_n = safe_int(b1_bal.get("corpus_count")) or safe_int(b1_safe.get("corpus_count"))
        b1_samples_n = safe_int(sr_b.get("samples"))
        iters_n = safe_int(bench1.get("iters"))
        if b1_samples_n <= 0 and b1_corpus_n > 0 and iters_n > 0:
            b1_samples_n = b1_corpus_n * iters_n

        by_bkt_b = sr_b.get("by_bucket", {}) if isinstance(sr_b.get("by_bucket"), dict) else {}
        by_bkt_n = sr_n.get("by_bucket", {}) if isinstance(sr_n.get("by_bucket"), dict) else {}
        by_bkt_p = sr_p.get("by_bucket", {}) if isinstance(sr_p.get("by_bucket"), dict) else {}
        for bkt in TARGET_1MS_BUCKETS:
            entry = by_bkt_b.get(bkt)
            if isinstance(entry, dict) and entry.get("p95_us") is not None:
                bucket_1ms_status[bkt] = safe_float(entry.get("p95_us"), None)

        b100 = bucket_1ms_status.get("100kb-250kb")
        n100 = safe_float(by_bkt_n.get("100kb-250kb", {}).get("p95_us"), None) if isinstance(by_bkt_n.get("100kb-250kb"), dict) else None
        p100 = safe_float(by_bkt_p.get("100kb-250kb", {}).get("p95_us"), None) if isinstance(by_bkt_p.get("100kb-250kb"), dict) else None
        if b100 and b100 > 0:
            if n100 and n100 > 0:
                bkt_100_node_speedup = n100 / b100
            if p100 and p100 > 0:
                bkt_100_py_speedup = p100 / b100

        sb_orig = safe_float(sav_b.get("orig_bytes"), 0.0) or 0.0
        sb_sent = safe_float(sav_b.get("sent_bytes"), 0.0) or 0.0
        ss_orig = safe_float(sav_s.get("orig_bytes"), 0.0) or 0.0
        ss_sent = safe_float(sav_s.get("sent_bytes"), 0.0) or 0.0
        sr_b_p95 = safe_float(sr_b.get("p95_us"), None)
        sr_n_p95 = safe_float(sr_n.get("p95_us"), None)
        sr_p_p95 = safe_float(sr_p.get("p95_us"), None)
        node_speedup = (sr_n_p95 / sr_b_p95) if (sr_b_p95 and sr_n_p95 and sr_b_p95 > 0) else None
        py_speedup = (sr_p_p95 / sr_b_p95) if (sr_b_p95 and sr_p_p95 and sr_b_p95 > 0) else None

        speedup_parts = []
        if node_speedup is not None:
            speedup_parts.append(f"{node_speedup:.1f}× faster than Node.js")
        if py_speedup is not None:
            speedup_parts.append(f"{py_speedup:.1f}× faster than Python")
        speedup_str = f" ({', '.join(speedup_parts)})" if speedup_parts else ""

        src_b1 = f"Benchmark 1 (`{b1_corpus_n:,}` payloads, `{b1_samples_n:,}` samples)" if b1_samples_n > 0 else f"Benchmark 1 (`{b1_corpus_n:,}` payloads)"
        lines.append(
            f"| Corpus size reduction (`safe` / `balanced`) | "
            f"**{fmt_pct(ss_orig - ss_sent, ss_orig)}** / "
            f"**{fmt_pct(sb_orig - sb_sent, sb_orig)}** | {src_b1} |"
        )
        lines.append(
            f"| Blood overall latency (`balanced`, `session_replay`) | "
            f"p50 **{fmt_us(sr_b.get('p50_us'))}** · p95 **{fmt_us(sr_b.get('p95_us'))}**{speedup_str} | Benchmark 1 |"
        )
        bkt_summary_bits = []
        for bkt in TARGET_1MS_BUCKETS:
            val = bucket_1ms_status.get(bkt)
            lbl = bkt.replace("kb", " KiB")
            if val is None:
                bkt_summary_bits.append(f"`{lbl}`: n/a")
            else:
                tag = "≥ 1 ms" if val >= 1000.0 else "< 1 ms"
                bkt_summary_bits.append(f"`{lbl}`: **{fmt_us(val)}** ({tag})")
        lines.append(
            f"| Blood `< 1 ms` p95 bucket check (`balanced`) | {' · '.join(bkt_summary_bits)} | Benchmark 1 |"
        )

    part_a_all: Dict[str, Dict[str, Any]] = {}
    total_prefix_breaks = 0
    total_fail_open_a = 0
    if bench2 and isinstance(bench2.get("part_a"), dict):
        part_a_all = {k: v for k, v in bench2["part_a"].items() if isinstance(v, dict)}
        total_prefix_breaks = sum(safe_int(v.get("prefix_breaks", 0)) for v in part_a_all.values())
        total_fail_open_a = sum(safe_int(v.get("fail_open_count", 0)) for v in part_a_all.values())
        pa_bal = part_a_all.get("balanced")
        if pa_bal:
            turns_cnt = safe_int(pa_bal.get("turns", 0))
            lines.append(
                f"| Deterministic {turns_cnt}-turn Anthropic prefix breaks (`balanced`) | "
                f"**{safe_int(pa_bal.get('prefix_breaks', 0))}** Transfusion vs **{safe_int(pa_bal.get('naive_prefix_breaks', 0))}** Naive Stateless "
                f"({safe_int(pa_bal.get('breakpoints_checked', 0))} breakpoints checked, restart @ T{safe_int(pa_bal.get('restart_turn', 0))}) | Benchmark 2A |"
            )
        pb = bench2.get("part_b", {}) if isinstance(bench2.get("part_b"), dict) else {}
        pb_bal = pb.get("balanced", {}).get("totals", {}) if isinstance(pb.get("balanced"), dict) else {}
        if isinstance(pb_bal, dict) and pb_bal:
            den = (safe_float(pb_bal.get("api_input"), 0.0) or 0.0) + (safe_float(pb_bal.get("api_cache_read"), 0.0) or 0.0) + (safe_float(pb_bal.get("api_cache_write"), 0.0) or 0.0)
            lines.append(
                f"| Live prompt-cache hit rate (`balanced`, `{md_cell(pb.get('driver', 'unknown'))}`) | "
                f"**{fmt_pct(safe_float(pb_bal.get('api_cache_read'), 0.0) or 0.0, den)}** | Benchmark 2B |"
            )

    anth_pb = anthropic_audit.get("part_b", {}) if isinstance(anthropic_audit, dict) and isinstance(anthropic_audit.get("part_b"), dict) else {}
    anth_live = bool(anth_pb) and not bool(anth_pb.get("skipped", False))
    anth_totals = _audit_totals(anth_pb) if anth_live else {}
    anth_problem = _audit_problem(anth_pb) if anth_live else None
    if anth_totals:
        hits = {}
        for m, t in anth_totals.items():
            read = safe_float(t.get("api_cache_read"), 0.0) or 0.0
            hits[m] = f"**{fmt_pct(read, sum(safe_float(t.get(k), 0.0) or 0.0 for k in ('api_input', 'api_cache_read', 'api_cache_write')))}**"
        hit_scope = ", inflated tool prefix" if anth_problem else ""
        lines.append(f"| Live Anthropic prompt-cache hit rate (`{md_cell(anth_pb.get('driver', 'claude'))}`{hit_scope}) | {_per_mode(hits)} | Benchmark 2C |")
        if anth_problem:
            lines.append("| Live Anthropic session cost and time | **No valid result.** See the warning above. | Benchmark 2C |")
        else:
            lines.append(
                f"| Live Anthropic session cost / command wall (change vs `{_audit_base(anth_totals)}`) | "
                f"{_cost_time_summary(anth_totals, lambda t: safe_float(t.get('cost_usd'), None), _audit_wall)} | Benchmark 2C |"
            )

    b3_summary = bench3.get("summary", {}) if isinstance(bench3, dict) and isinstance(bench3.get("summary"), dict) else {}
    b3_modes = [m for m in ("passthrough", "safe", "balanced", "aggressive") if m in b3_summary and isinstance(b3_summary[m], dict)]
    b3_modes.extend(m for m, v in b3_summary.items() if m not in MODES and isinstance(v, dict))
    b3_summary = {m: dict(b3_summary[m]) for m in b3_modes}
    for mode, summary in b3_summary.items():
        if "attempt_usage_complete" not in summary:
            rows = [r for r in bench3.get("runs", []) if isinstance(r, dict) and r.get("mode") == mode]
            summary["attempt_usage_complete"] = (
                bool(rows) and len(rows) == summary.get("tasks_total") and all(map(priced, rows))
            )
    b3_cost_prov = _resolve_cost_provenance(bench3, b3_summary, b3_modes) if isinstance(bench3, dict) else "unpriced_or_free_tier"
    b3_is_proxy_priced = b3_cost_prov == "proxy_priced"

    if bench3 and b3_summary:
        b3_rows = {m: b3_summary[m] for m in b3_modes}
        passes = {
            m: f"**{safe_int(e.get('tasks_passed'))}/{safe_int(e.get('tasks_evaluated', e.get('tasks_total')))}**"
            for m, e in b3_rows.items()
        }
        lines.append(f"| Agent Pass@1 (single run per task and mode) | {_per_mode(passes)} | Benchmark 3 |")
        if b3_is_proxy_priced:
            lines.append(
                f"| Agent eval cost / summed task wall, all attempts incl. retries (change vs `passthrough`) | "
                f"{_cost_time_summary(b3_rows, _attempt_cost, _attempt_wall)} | Benchmark 3 |"
            )
        else:
            lines.append("| Agent eval cost | unknown | Benchmark 3 |")

    lines.extend([
        "",
        f"![Latency Comparison]({c_lat})",
        f"![Cache Integrity]({c_cache})",
        f"![Agent A/B Eval]({c_eval})",
        f"![Per-Pass Attribution]({c_pass})",
        "",
    ])

    # ------------------------------------------------------------------
    # Targets
    # ------------------------------------------------------------------
    targets: List[Tuple[str, str, Optional[bool]]] = []
    for bkt, p95 in bucket_1ms_status.items():
        targets.append((
            f"Compression p95 below 1 ms on `{bkt}` (`balanced`)", fmt_us(p95),
            None if p95 is None else p95 < 1000.0,
        ))
    if part_a_all:
        targets.append((
            "No prefix breaks or fail-open events in the deterministic audit",
            f"{total_prefix_breaks} breaks, {total_fail_open_a} fail-open",
            total_prefix_breaks == 0 and total_fail_open_a == 0,
        ))

    def add_vs_passthrough(name: str, rows: Dict[str, Dict[str, Any]], get: Callable[[Dict[str, Any]], Optional[float]]) -> None:
        base_v = get(rows.get(_audit_base(rows), {}))
        for mode in MODES[1:]:
            if mode in rows:
                v = get(rows[mode])
                ok = None if v is None or not base_v else v < base_v
                targets.append((f"{name} (`{mode}`)", _change(v, base_v), ok))

    if anth_problem:
        targets.append(("Live session cost and wall below baseline", "no valid run", None))
    else:
        anth_base = _audit_base(anth_totals)
        add_vs_passthrough(f"Live session cost below {anth_base}", anth_totals, lambda t: safe_float(t.get("cost_usd"), None))
        add_vs_passthrough(f"Live session wall below {anth_base}", anth_totals, _audit_wall)
    if b3_summary:
        b3_rows = {m: b3_summary[m] for m in b3_modes}
        if b3_is_proxy_priced:
            add_vs_passthrough("Agent eval all-attempt cost below passthrough", b3_rows, _attempt_cost)
        add_vs_passthrough("Agent eval all-attempt wall below passthrough", b3_rows, _attempt_wall)
        base_pass = safe_float(b3_rows.get("passthrough", {}).get("pass_at_1_pct"), None)
        for m in MODES[1:]:
            if m in b3_rows:
                got = safe_float(b3_rows[m].get("pass_at_1_pct"), None)
                targets.append((
                    f"Agent Pass@1 not below passthrough (`{m}`)",
                    "n/a" if got is None or base_pass is None else f"{got:.1f}% vs {base_pass:.1f}%",
                    None if got is None or base_pass is None else got >= base_pass,
                ))
    if targets:
        lines.extend([
            "## Targets",
            "",
            "Met or missed describes these recorded runs only. The live comparisons are single runs, so a small difference in either direction may be noise.",
            "",
            "| Target | Measured | Result |",
            "| :--- | ---: | :--- |",
        ])
        for name, measured, ok in targets:
            lines.append(f"| {name} | {measured} | {'n/a' if ok is None else 'met' if ok else '**missed**'} |")
        lines.append("")

    # ------------------------------------------------------------------
    # Environment & Reproducibility
    # ------------------------------------------------------------------
    lines.extend(["## Environment & Reproducibility", ""])
    if bench1:
        meta = bench1.get("metadata") if isinstance(bench1.get("metadata"), dict) else {}
        vers = meta.get("versions") if isinstance(meta.get("versions"), dict) else {}
        sizes = meta.get("sizes_bytes") if isinstance(meta.get("sizes_bytes"), dict) else {}
        ram_kib = safe_float(meta.get("ram_total_kib"), None)
        ram_str = f"{ram_kib / (1024.0 * 1024.0):.2f} GiB" if ram_kib is not None else "n/a"
        node_total = (safe_float(sizes.get("node_bin"), 0.0) or 0.0) + (safe_float(sizes.get("node_ref"), 0.0) or 0.0)
        py_total = (safe_float(sizes.get("python_bin"), 0.0) or 0.0) + (safe_float(sizes.get("python_ref"), 0.0) or 0.0)
        node_fp = f"{fmt_bytes(node_total)} ({fmt_bytes(sizes.get('node_bin'))} runtime + {fmt_bytes(sizes.get('node_ref'))} ref)" if ("node_bin" in sizes or "node_ref" in sizes) else "n/a"
        py_fp = f"{fmt_bytes(py_total)} ({fmt_bytes(sizes.get('python_bin'))} stub + {fmt_bytes(sizes.get('python_ref'))} ref; excludes libpython/stdlib)" if ("python_bin" in sizes or "python_ref" in sizes) else "n/a"
        lines.extend([
            "| Property | Value |",
            "| :--- | :--- |",
            f"| OS / Kernel / Arch | `{md_cell(meta.get('os', 'unknown'))}` / `{md_cell(meta.get('kernel', 'unknown'))}` / `{md_cell(meta.get('arch', 'unknown'))}` |",
            f"| CPU | `{md_cell(meta.get('cpu_model', 'unknown'))}` ({md_cell(meta.get('cpu_cores', '?'))} logical cores) |",
            f"| Total RAM | {ram_str} |",
            f"| Power state / Governor | {_power_state_str(meta)} |",
            f"| Blood binary | `{md_cell(vers.get('blood', 'unknown'))}` ({fmt_bytes(sizes.get('transfusion_bin'))}) |",
            f"| Node.js runtime + ref | `{md_cell(vers.get('node', 'unknown'))}` ({node_fp}) |",
            f"| Python stub + ref | `{md_cell(vers.get('python', 'unknown'))}` ({py_fp}) |",
            f"| Corpus | `{md_cell(bench1.get('corpus', 'unknown'))}` (payloads={b1_corpus_n:,}, warmup={safe_int(bench1.get('warmup'))}, iters={safe_int(bench1.get('iters'))}, session_replay samples={b1_samples_n:,}) |",
            "",
        ])
    else:
        lines.extend(["*No `bench1_microbench.json` found.*", ""])

    # ------------------------------------------------------------------
    # Benchmark 1
    # ------------------------------------------------------------------
    lines.extend(["## Benchmark 1 — Microbenchmark (Blood vs. Node.js vs. Python)", ""])
    if bench1 and isinstance(bench1.get("runs"), dict):
        runs = bench1["runs"]
        lines.extend([
            "### Overall Summary (`session_replay` and `cold_isolated`)",
            "",
            "| Mode | Engine | Scope | Samples | p50 (µs) | p95 (µs) | p99 (µs) | Mean (µs) | Peak RSS (MiB) | RSS Source | Determinism | Fail-Open |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- | ---: |",
        ])
        for m in ("safe", "balanced", "aggressive"):
            if m not in runs or not isinstance(runs[m], dict):
                continue
            for eng in ("blood", "node", "python"):
                r = runs[m].get(eng)
                if not isinstance(r, dict):
                    continue
                rss_mib, rss_src = _rss_with_source(r)
                rss_str = f"{rss_mib:,.1f}" if rss_mib is not None else "n/a"
                det = "PASS" if r.get("deterministic") else f"MISMATCH ({safe_int(r.get('determinism_mismatches'))})"
                for scope in ("session_replay", "cold_isolated"):
                    sc = r.get(scope, {}) if isinstance(r.get(scope), dict) else {}
                    mean_v = safe_float(sc.get("mean_us"), None)
                    mean_str = f"{mean_v:,.0f}" if mean_v is not None else "n/a"
                    lines.append(
                        f"| {md_cell(MODE_LABELS.get(m, m))} | {md_cell(eng)} | `{scope}` | "
                        f"{fmt_int(sc.get('samples'))} | {fmt_int(sc.get('p50_us'))} | {fmt_int(sc.get('p95_us'))} | "
                        f"{fmt_int(sc.get('p99_us'))} | {mean_str} | "
                        f"{rss_str} | `{md_cell(rss_src)}` | {det} | {fmt_int(r.get('fail_open_count'))} |"
                    )
        lines.append("")

        exceeding = [b for b in TARGET_1MS_BUCKETS if bucket_1ms_status.get(b) is not None and (bucket_1ms_status[b] or 0.0) >= 1000.0]
        if exceeding:
            parts = []
            for b in TARGET_1MS_BUCKETS:
                val = bucket_1ms_status.get(b)
                if val is None:
                    parts.append(f"`{b}`: n/a")
                elif val >= 1000.0:
                    parts.append(f"`{b}`: **{fmt_us(val)}** (≥ 1 ms)")
                else:
                    parts.append(f"`{b}`: **{fmt_us(val)}** (< 1 ms)")
            sp_bits = []
            if bkt_100_node_speedup is not None:
                sp_bits.append(f"{bkt_100_node_speedup:.1f}× faster than Node.js")
            if bkt_100_py_speedup is not None:
                sp_bits.append(f"{bkt_100_py_speedup:.1f}× faster than Python")
            sp_text = f" On `100kb-250kb`, Blood is still {', '.join(sp_bits)}." if sp_bits else ""
            lines.extend([
                f"> **Honest `< 1 ms` disclosure (`balanced`, `session_replay`):** {' · '.join(parts)}.{sp_text} Check CPU power/governor state before comparing across hardware.",
                "",
            ])

        if buckets_csv:
            lines.extend([
                "### Latency by Payload Bucket (`balanced`, `session_replay`)",
                "",
                "| Bucket | Count | Blood p50 / p95 / p99 (µs) | Node.js p50 / p95 / p99 (µs) | Python p50 / p95 / p99 (µs) |",
                "| :--- | ---: | ---: | ---: | ---: |",
            ])
            bmap: Dict[str, Dict[str, Dict[str, str]]] = {}
            for row in buckets_csv:
                if row.get("mode") == "balanced" and row.get("scope") == "session_replay":
                    bkt = row.get("size_bucket", "")
                    eng = row.get("engine", "")
                    if bkt and eng:
                        bmap.setdefault(bkt, {})[eng] = row
            for bkt in BUCKET_ORDER:
                if bkt not in bmap:
                    continue
                first_row = next(iter(bmap[bkt].values()), {})
                cnt = md_cell(first_row.get("count", "n/a"))
                cells = []
                for eng in ("blood", "node", "python"):
                    rr = bmap[bkt].get(eng)
                    if rr:
                        cells.append(f"{fmt_int(rr.get('p50_us'))} / {fmt_int(rr.get('p95_us'))} / {fmt_int(rr.get('p99_us'))}")
                    else:
                        cells.append("n/a")
                lines.append(f"| `{md_cell(bkt)}` | {cnt} | {cells[0]} | {cells[1]} | {cells[2]} |")
            lines.append("")
    else:
        lines.extend(["*Benchmark 1 results not found.*", ""])

    # ------------------------------------------------------------------
    # Benchmark 2
    # ------------------------------------------------------------------
    lines.extend(["## Benchmark 2 — Prompt-Cache Integrity Audit", ""])
    if bench2:
        if part_a_all:
            max_turns_a = max((safe_int(d.get("turns", 0)) for d in part_a_all.values()), default=0)
            lines.extend([
                f"### Part A — Deterministic Anthropic {max_turns_a}-Turn `cache_control` Prefix Audit",
                "",
                "| Mode | Turns | Restart Turn | Breakpoints Checked | Transfusion Breaks | Naive Stateless Breaks | Cache Hits / Misses | Orig Bytes | Sent Bytes | Reduction | Fail-Open |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ])
            mode_keys = [m for m in ("passthrough", "safe", "balanced", "aggressive") if m in part_a_all]
            mode_keys.extend(sorted(m for m in part_a_all if m not in mode_keys))
            for m in mode_keys:
                d = part_a_all[m]
                ob = safe_float(d.get("orig_bytes"), 0.0) or 0.0
                sb = safe_float(d.get("sent_bytes"), 0.0) or 0.0
                lines.append(
                    f"| {md_cell(MODE_LABELS.get(m, m))} | {safe_int(d.get('turns'))} | {safe_int(d.get('restart_turn'))} | "
                    f"{safe_int(d.get('breakpoints_checked'))} | **{safe_int(d.get('prefix_breaks'))}** | "
                    f"{safe_int(d.get('naive_prefix_breaks'))} | {safe_int(d.get('cache_hits'))} / {safe_int(d.get('cache_misses'))} | "
                    f"{fmt_bytes(ob)} | {fmt_bytes(sb)} | {fmt_pct(ob - sb, ob)} | {safe_int(d.get('fail_open_count'))} |"
                )
            lines.append("")
        else:
            lines.extend(["### Part A — Deterministic Anthropic Prefix Audit", "", "*Part A data not present.*", ""])

        part_b = bench2.get("part_b", {})
        if isinstance(part_b, dict) and not part_b.get("skipped", False):
            lines.extend(_render_live_audit_section(
                f"Part B — Live Server-Side KV Cache Audit (`{md_cell(part_b.get('driver', 'unknown'))}`)",
                part_b,
                turns_csv,
                cost_col_header="Provider-reported USD",
                cost_note="> *Note: `$0.0000` reflects unpriced/free-tier `opencode-nvidia` runs (not verified zero-cost invoices); contrast with `proxy_priced` Anthropic billing in Part C.*",
            ))
        else:
            lines.extend(["### Part B — Live OpenCode / NVIDIA KV Cache Audit", "", "*Not run for this artifact set, so no NVIDIA result is reported. See `bench/README.md` for the reason.*", ""])
    else:
        lines.extend(["*Benchmark 2 results not found.*", ""])

    # Optional Part C — lifted outside `if bench2:` so it renders even when bench2 is absent
    if anthropic_audit and isinstance(anthropic_audit.get("part_b"), dict):
        lines.extend(_render_live_audit_section(
            "Part C — Live Anthropic Prompt-Cache Audit", anth_pb, None,
            cost_col_header="Recorded USD",
            cost_note=f"**Not valid as a savings comparison:** {anth_problem}." if anth_problem else None,
            quotable=not anth_problem,
        ))
        if anth_live and anth_repriced:
            limit, _ = bill_breakdown.load_tier()
            lines.extend([
                "#### Cost recomputed from per-request tokens", "",
                f"Prompts over {limit:,} tokens pay the higher rate on every token of that request. "
                "Claude Code's own reported cost is an independent check.", "",
                *bill_breakdown.reprice_table(anth_repriced), "",
                "#### Recomputed cost by token type", "",
                *bill_breakdown.cost_table(anth_repriced, bill_breakdown.load_rates()), "",
            ])
        elif anth_live:
            lines.extend([f"*Cost not recomputable: {md_cell(anth_reprice_error)}.*", ""])

    # ------------------------------------------------------------------
    # Benchmark 3
    # ------------------------------------------------------------------
    lines.extend(["## Benchmark 3 — End-to-End Agent Quality A/B Eval", ""])
    if bench3 and b3_summary:
        meta_notes: List[str] = []
        if bench3.get("pricing_note"):
            meta_notes.append(f"**Pricing note:** {bench3['pricing_note']}")
        meta_notes.append(f"**Cost provenance:** `{md_cell(b3_cost_prov)}`")
        if bench3.get("transport_excluded") is not None:
            meta_notes.append(f"**Transport excluded:** `{safe_int(bench3.get('transport_excluded'))}`")
        if bench3.get("tasks_evaluated") is not None or bench3.get("tasks_total") is not None:
            te = fmt_int(bench3.get("tasks_evaluated")) if bench3.get("tasks_evaluated") is not None else "n/a"
            tt = fmt_int(bench3.get("tasks_total")) if bench3.get("tasks_total") is not None else "n/a"
            meta_notes.append(f"**Tasks evaluated / total:** `{te}` / `{tt}`")
        if bench3.get("pass_at_1_planned_pct") is not None:
            pp = safe_float(bench3.get("pass_at_1_planned_pct"), None)
            if pp is not None:
                meta_notes.append(f"**Planned Pass@1:** `{pp:.1f}%`")
        lines.extend(["> " + " · ".join(meta_notes), ""])

        cost_col_hdr = "Usage-priced USD" if b3_is_proxy_priced else "Billing Status"
        lines.extend([
            "### Per-Mode Summary",
            "",
            f"| Mode | Pass@1 | Avg Turns | Avg Uncached In | Cache Hit % | Failed Edit Rate | Median TTFT | Avg Wall Time | Proxy p50 / p95 (µs) | {cost_col_hdr} | Equiv. Sonnet 4 USD | Equiv. GPT-4.1 USD |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for m in b3_modes:
            s = b3_summary[m]
            final_cost = safe_float(s.get("actual_billed_usd"), None) if b3_is_proxy_priced else None
            cost_cell = f"${final_cost:.4f}" if final_cost is not None else "unknown"
            lines.append(
                f"| {md_cell(MODE_LABELS.get(m, m))} | {safe_float(s.get('pass_at_1_pct'), 0.0):.1f}% ({safe_int(s.get('tasks_passed'))}/{safe_int(s.get('tasks_total'))}) | "
                f"{safe_float(s.get('avg_turns'), 0.0):.2f} | {fmt_int(s.get('avg_api_input'))} | {safe_float(s.get('cache_hit_pct'), 0.0):.1f}% | "
                f"{safe_float(s.get('failed_edit_rate_pct'), 0.0):.1f}% ({safe_int(s.get('failed_edit_calls'))}/{safe_int(s.get('edit_calls'))}) | "
                f"{safe_float(s.get('median_ttft_ms'), 0.0):,.0f} ms | {safe_float(s.get('avg_wall_time_s'), 0.0):.1f} s | "
                f"{fmt_int(s.get('median_proxy_us'))} / {fmt_int(s.get('p95_proxy_us'))} | "
                f"{cost_cell} | ${safe_float(s.get('equiv_sonnet4_usd'), 0.0):.4f} | ${safe_float(s.get('equiv_gpt41_usd'), 0.0):.4f} |"
            )
        lines.append("")

        if any("wall_s_per_solved_task" in b3_summary[m] for m in b3_modes):
            lines.extend([
                "### Cost and Time per Solved Task", "",
                "Each numerator includes failed jobs and retries. Only solved tasks count in the denominator. "
                "An unspecified cache lifetime or unequal starting warmth prevents isolating compression savings.",
                "",
                "| Mode | Requested cache lifetime | Solved | USD / solved | Wall seconds / solved |",
                "| :--- | :--- | ---: | ---: | ---: |",
            ])
            for m in b3_modes:
                s = b3_summary[m]
                usd = safe_float(s.get("usd_per_solved_task"), None) if _attempt_cost(s) is not None else None
                seconds = safe_float(s.get("wall_s_per_solved_task"), None)
                lines.append(
                    f"| {md_cell(MODE_LABELS.get(m, m))} | {md_cell(s.get('cache_ttl') or 'default')} | "
                    f"{fmt_int(s.get('tasks_passed'))} | {'n/a' if usd is None else f'${usd:.8f}'} | "
                    f"{'n/a' if seconds is None else f'{seconds:.3f}'} |"
                )
            lines.append("")

        if b3_modes:
            lines.extend([
                "### Cost and Time Including Retries",
                "",
                "| Mode | All-attempt USD | Cost vs passthrough | Discarded-attempt USD | Retries | Summed task wall | Wall vs passthrough |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ])
            pt_s = b3_summary.get("passthrough", {})
            for m in b3_modes:
                s = b3_summary[m]
                cost, wall = _attempt_cost(s), _attempt_wall(s)
                final = safe_float(s.get("actual_billed_usd"), None)
                is_base = m == "passthrough"
                cost_delta = "baseline" if is_base and cost is not None else _change(cost, _attempt_cost(pt_s))
                lines.append(
                    f"| {md_cell(MODE_LABELS.get(m, m))} | {'n/a' if cost is None else f'${cost:.4f}'} | "
                    f"{cost_delta} | "
                    f"{'n/a' if cost is None or final is None else f'${cost - final:.4f}'} | {fmt_int(s.get('retries'))} | "
                    f"{'n/a' if wall is None else f'{wall:.1f} s'} | "
                    f"{'baseline' if is_base else _change(wall, _attempt_wall(pt_s))} |"
                )
            lines.extend([
                "",
                "Retries are discarded transport attempts. Extra agent turns are ordinary requests and are already in the cost. "
                "All-attempt USD requires priced usage for every model request. "
                "Summed task wall covers setup, agent, verification, cleanup and backoff for each task. "
                "Tasks can overlap, so it is not elapsed suite time.",
                "",
            ])

        if b3_modes and all(_attempt_cost(b3_summary[m]) is not None for m in b3_modes):
            lines.extend([
                "### Cost by Token Type",
                "",
                *_eval_bill_table(eval_csv_path),
                "",
                _eval_tier_note(eval_csv_path.with_name("eval_runs.jsonl")),
                "",
            ])

        runs_list = bench3.get("runs", [])
        if isinstance(runs_list, list) and runs_list:
            by_task: Dict[str, Dict[str, Dict[str, Any]]] = {}
            for rec in runs_list:
                if not isinstance(rec, dict):
                    continue
                by_task.setdefault(str(rec.get("task_id", "")), {})[str(rec.get("mode", ""))] = rec
            if by_task:
                diffs = []
                for tid in sorted(by_task.keys()):
                    pt_r = by_task[tid].get("passthrough")
                    if not pt_r or pt_r.get("transport_error"):
                        continue
                    for m in b3_modes:
                        if m == "passthrough":
                            continue
                        mr = by_task[tid].get(m)
                        if mr and not mr.get("transport_error") and mr.get("passed") != pt_r.get("passed"):
                            winner, loser = ("passthrough", m) if pt_r.get("passed") else (m, "passthrough")
                            diffs.append(f"`{md_cell(tid)}` (passed in `{md_cell(winner)}`, failed in `{md_cell(loser)}`)")
                if diffs:
                    lines.extend([
                        f"> **Task-level accuracy delta:** {', '.join(diffs)}.",
                        "",
                    ])
                lines.extend([
                    "### Per-Task Side-by-Side Results",
                    "",
                    "| Task | Lang | " + " | ".join(f"{md_cell(MODE_LABELS.get(m, m))} (Pass / In Tok / Turns / Wall)" for m in b3_modes) + " |",
                    "| :--- | :--- | " + " | ".join(":---" for _ in b3_modes) + " |",
                ])
                for tid in sorted(by_task.keys()):
                    first_rec = next(iter(by_task[tid].values()), {})
                    lang = md_cell(first_rec.get("language", ""))
                    cells = []
                    for m in b3_modes:
                        rec = by_task[tid].get(m)
                        if not rec:
                            cells.append("—")
                        elif rec.get("transport_error"):
                            cells.append(f"ERR ({md_cell(rec.get('error_kind', 'transport'))})")
                        else:
                            pf = "PASS" if rec.get("passed") else "FAIL"
                            wt = safe_float(rec.get("wall_time_s"), 0.0) or 0.0
                            cells.append(f"{pf} / {fmt_int(rec.get('api_input'))} / {safe_int(rec.get('turns'))} / {wt:.1f}s")
                    lines.append(f"| `{md_cell(tid)}` | `{lang}` | " + " | ".join(cells) + " |")
                lines.append("")
    else:
        lines.extend(["*Benchmark 3 results not yet present (`bench3_agent_eval.json`).*", ""])

    # ------------------------------------------------------------------
    # Per-Pass Attribution Table
    # ------------------------------------------------------------------
    lines.extend([
        "## Per-Pass Savings Attribution",
        "",
        "| Dataset | Mode | Logs | Dedup/Diff | Junk Guard | Query Slicer | Tool Minifier | System | Total New Stripped |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    if pass_csv:
        for r in pass_csv:
            if r.get("engine") != "blood":
                continue
            m = r.get("mode", "")
            lines.append(
                f"| Bench 1 (corpus) | {md_cell(MODE_LABELS.get(m, m))} | "
                f"{fmt_bytes(r.get('logs_bytes'))} | {fmt_bytes(r.get('dedup_bytes'))} | "
                f"{fmt_bytes(r.get('junk_bytes'))} | {fmt_bytes(r.get('slicer_bytes'))} | "
                f"{fmt_bytes(r.get('tools_bytes'))} | {fmt_bytes(safe_int(r.get('system_bytes', 0)))} | {fmt_bytes(r.get('new_stripped_bytes'))} |"
            )
    if bench2 and isinstance(bench2.get("part_b"), dict) and not bench2["part_b"].get("skipped", False):
        for m in ("safe", "balanced", "aggressive"):
            entry = bench2["part_b"].get(m)
            tot = entry.get("totals", {}) if isinstance(entry, dict) else {}
            if isinstance(tot, dict) and tot:
                lines.append(
                    f"| Bench 2 (live) | {md_cell(MODE_LABELS.get(m, m))} | "
                    f"{fmt_bytes(tot.get('saved_logs_bytes', 0))} | {fmt_bytes(tot.get('saved_dedup_bytes', 0))} | "
                    f"{fmt_bytes(tot.get('saved_junk_bytes', 0))} | {fmt_bytes(tot.get('saved_slicer_bytes', 0))} | "
                    f"{fmt_bytes(tot.get('saved_tools_bytes', 0))} | {fmt_bytes(safe_int(tot.get('saved_system_bytes', 0)))} | {fmt_bytes(tot.get('new_stripped_bytes', 0))} |"
                )
    if anth_live:
        for m in ("safe", "balanced", "aggressive"):
            entry = anth_pb.get(m)
            tot = entry.get("totals", {}) if isinstance(entry, dict) else {}
            if isinstance(tot, dict) and tot:
                lines.append(
                    f"| Bench 2C (Anthropic live) | {md_cell(MODE_LABELS.get(m, m))} | "
                    f"{fmt_bytes(tot.get('saved_logs_bytes', 0))} | {fmt_bytes(tot.get('saved_dedup_bytes', 0))} | "
                    f"{fmt_bytes(tot.get('saved_junk_bytes', 0))} | {fmt_bytes(tot.get('saved_slicer_bytes', 0))} | "
                    f"{fmt_bytes(tot.get('saved_tools_bytes', 0))} | {fmt_bytes(safe_int(tot.get('saved_system_bytes', 0)))} | {fmt_bytes(tot.get('new_stripped_bytes', 0))} |"
                )
    if b3_summary:
        for m in ("safe", "balanced", "aggressive"):
            s = b3_summary.get(m)
            if isinstance(s, dict):
                lines.append(
                    f"| Bench 3 (agent eval) | {md_cell(MODE_LABELS.get(m, m))} | "
                    f"{fmt_bytes(s.get('total_saved_logs_bytes', 0))} | {fmt_bytes(s.get('total_saved_dedup_bytes', 0))} | "
                    f"{fmt_bytes(s.get('total_saved_junk_bytes', 0))} | {fmt_bytes(s.get('total_saved_slicer_bytes', 0))} | "
                    f"{fmt_bytes(s.get('total_saved_tools_bytes', 0))} | {fmt_bytes(safe_int(s.get('total_saved_system_bytes', s.get('saved_system_bytes', 0))))} | {fmt_bytes(s.get('total_new_stripped_bytes', 0))} |"
                )
    lines.append("")

    lines.extend(_growth_section(
        load_json_optional(res_dir / "bench4_growth.json"),
        load_json_optional(res_dir / "bench4_session_rss.json"),
        c_growth,
    ))

    # ------------------------------------------------------------------
    # Honest Limitations & Methodology Notes (dynamically numbered)
    # ------------------------------------------------------------------
    limitations: List[str] = [
        "**Microbenchmark power-state metadata:** `bench1_microbench.json` records OS/kernel/CPU/RAM and binary sizes; if `power_profile` / `cpu_governor` / frequency fields are absent from `metadata`, absolute µs numbers should not be assumed to reflect peak boosted AC clocks.",
    ]

    exceeding_lims = [b for b in TARGET_1MS_BUCKETS if bucket_1ms_status.get(b) is not None and (bucket_1ms_status[b] or 0.0) >= 1000.0]
    if exceeding_lims:
        lim_bits = [f"`{b}` = **{fmt_us(bucket_1ms_status[b])}**" for b in exceeding_lims]
        limitations.append(
            f"**`< 1 ms` p95 bucket caveat:** In `balanced` mode (`session_replay`), {', '.join(lim_bits)} misses the strict sub-millisecond target."
        )

    if b3_is_proxy_priced:
        limitations.append(
            "**Proxy pricing and alternative models:** Benchmark 3 uses `cost_provenance = proxy_priced`. Synthetic `equiv_sonnet4_usd` and `equiv_gpt41_usd` values are computed solely from published list rates to allow apples-to-apples comparison across token shapes."
        )
    else:
        limitations.append(
            "**Proxy pricing and alternative models:** Missing pricing leaves provider charges unknown. Synthetic `equiv_sonnet4_usd` and `equiv_gpt41_usd` values apply published list rates to observed tokens."
        )

    if part_a_all:
        break_summary = (
            f"`{total_prefix_breaks}` prefix breaks and `{total_fail_open_a}` fail-open events across {len(part_a_all)} modes"
            if total_prefix_breaks == 0
            else f"`{total_prefix_breaks}` prefix breaks detected and `{total_fail_open_a}` fail-open events across {len(part_a_all)} modes"
        )
        part_a_clause = f"deterministic Anthropic `cache_control` breakpoint invariance is audited separately in Benchmark 2A ({break_summary})."
    else:
        part_a_clause = "deterministic Anthropic `cache_control` breakpoint invariance is not yet verified (`bench2_cache_audit.json` Part A missing)."

    limitations.append(
        "**Usage-priced, not invoiced:** Live costs apply the local price table in `src/metrics/pricing.blood` to provider-reported input, cache-read, cache-write and output tokens. Provider invoices may differ. In the Benchmark 3 token-type table, cache-write cost is the recorded total minus the other three categories, checked against the 5-minute and 1-hour write rates."
    )
    limitations.append(
        "**Small samples:** Each live result is one run per mode, or one per task and mode. Agents choose different paths between runs, and turn count and output length move cost and time independently of compression. Small differences are not evidence of savings, speedup or an accuracy change."
    )
    if anth_live:
        first = {m: fmt_int(anth_pb[m].get("first_turn_cache_read")) for m in anth_totals}
        limitations.append(
            f"**Provider cache state:** Audit modes run one after another. Runs without priming do not control how warm each mode starts. First-turn cache reads were {_per_mode(first)} tokens. A mode that starts colder pays more for cache writes, and one that starts warmer pays less."
        )
    limitations.append(
        "**TTFT definition:** TTFT is the time to the first upstream response body chunk. That chunk can arrive before any generated text, so it is not time to first visible token."
    )
    limitations.append(
        "**Stripped bytes are not billed tokens:** Pass attribution counts bytes removed from requests. This report does not convert them, including tool-schema bytes, into token or dollar savings."
    )
    limitations.append(
        "**Tested build:** The artifacts do not record a source commit. `bench/README.md` names the build used for the live runs."
    )

    if anth_live:
        anth_clause = "Live Anthropic `cache_read_input_tokens` and `cache_creation_input_tokens` are captured separately in Benchmark 2C (`bench2_cache_audit_anthropic.json`)."
    else:
        anth_clause = "Live Anthropic audit not present in this results directory (run `--driver claude` or `--driver anthropic-http` to capture live Anthropic `cache_read_input_tokens`)."

    nvidia_live = bool(bench2) and isinstance(bench2.get("part_b"), dict) and not bench2["part_b"].get("skipped", False)
    nvidia_clause = (
        "Live `opencode-nvidia` KV-cache hits reflect OpenAI-compatible prefix caching and provider-side routing variance"
        if nvidia_live
        else "No live OpenAI-compatible provider was measured in this artifact set"
    )
    limitations.append(
        f"**Provider caching semantics differ:** {nvidia_clause}; {part_a_clause} {anth_clause}"
    )
    limitations.append(
        "**Benchmark 3 task catalog disclosure:** Benchmark 3 tasks use prompted bugfix descriptions with generated contextual helper functions (measuring prompted multi-file repair under realistic dedup/slicing context, not open-ended bug discovery)."
    )
    limitations.append(
        "**Binary/runtime footprint symmetry:** Node.js counts runtime + reference script; Python counts the `python3` binary stub + reference script (excluding `libpython` and stdlib)."
    )
    limitations.append(
        "**Parity guarantee:** Benchmark 1 compares identical pass outputs across Blood, Node.js, and Python (`deterministic` and `fail_open_count` reported above)."
    )

    lines.extend(["## Honest Limitations & Methodology Notes", ""])
    for idx, item in enumerate(limitations, start=1):
        lines.append(f"{idx}. {item}")
    lines.append("")

    # ------------------------------------------------------------------
    # Re-run Commands (verified against --help of each script)
    # ------------------------------------------------------------------
    lines.extend([
        "## Re-run Commands",
        "",
        "```bash",
        "# 1. Build release binary",
        "blood build --release -o ./transfusion",
        "",
        "# 2. Benchmark 1 — microbenchmark (Blood vs Node.js vs Python)",
        "python3 bench/run_microbench.py \\",
        "  --out-json bench/results/bench1_microbench.json \\",
        "  --out-buckets-csv bench/results/bench1_latency_by_bucket.csv \\",
        "  --out-attribution-csv bench/results/bench1_pass_attribution.csv",
        "",
        "# 3. Benchmark 2 — Deterministic prefix audit (offline) or live audit",
        "python3 bench/run_cache_audit.py --skip-live",
        "# Optional live NVIDIA audit (overwrites the offline-only files above):",
        "python3 bench/run_cache_audit.py --driver opencode-nvidia --include-aggressive",
        "# Live Anthropic audit (isolated dir so bench2_cache_audit.json is not overwritten):",
        "python3 bench/run_cache_audit.py --driver claude --include-aggressive --results-dir /tmp/tf_anthropic_audit",
        "cp /tmp/tf_anthropic_audit/bench2_cache_audit.json bench/results/bench2_cache_audit_anthropic.json",
        "cp /tmp/tf_anthropic_audit/bench2_cache_turns.csv bench/results/bench2_cache_turns_anthropic.csv",
        "cp /tmp/tf_anthropic_audit/bench2_cache_requests.json bench/results/bench2_cache_requests_anthropic.json",
        "",
        "# 4. Benchmark 3 — A/B coding agent eval",
        "python3 bench/run_agent_eval.py --driver claude --modes passthrough,safe,balanced,aggressive --concurrency 3",
        "",
        "# Cost by token type for both live Anthropic benchmarks",
        "python3 bench/bill_breakdown.py --turns bench/results/bench2_cache_turns_anthropic.csv --requests bench/results/bench2_cache_requests_anthropic.json --eval bench/results/bench3_agent_eval.csv",
        "",
        "# 5. Benchmark 4 — growing sessions, cold vs. warm (--baseline-bin is an older release build)",
        "python3 bench/run_growth_bench.py --baseline-bin /tmp/transfusion-before --out-json bench/results/bench4_growth.json",
        "python3 bench/run_session_rss.py --baseline-bin /tmp/transfusion-before --out-json bench/results/bench4_session_rss.json",
        "",
        "# 6. Regenerate SVG charts & this Markdown report",
        "python3 bench/render_charts.py --results-dir bench/results --out-dir bench/charts",
        "python3 bench/generate_report.py --results-dir bench/results --out bench/RESULTS.md --charts-dir bench/charts",
        "",
        "# 7. Replay your own recorded session DB locally",
        "./transfusion bench replay --from-db ~/.transfusion/transfusion.sqlite --mode balanced",
        "```",
        "",
    ])

    return "\n".join(lines)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Generate deterministic bench/RESULTS.md report.")
    p.add_argument("--results-dir", default="bench/results")
    p.add_argument("--out", default="bench/RESULTS.md")
    p.add_argument("--charts-dir", default="bench/charts")
    p.add_argument("--bench3-json", default=None, help="Optional override path for bench3_agent_eval.json")
    p.add_argument("--anthropic-audit", default=None, help="Optional path for live Anthropic bench2 audit JSON")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    res_dir = Path(args.results_dir)
    out_path = Path(args.out)
    charts_dir = Path(args.charts_dir)
    b3_override = Path(args.bench3_json) if args.bench3_json else None
    anth_override = Path(args.anthropic_audit) if args.anthropic_audit else None

    md = build_report(res_dir, charts_dir, out_path, b3_override, anth_override)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
