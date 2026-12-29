"""Refresh the canonical benchmark report from recorded artifacts, offline by default."""
import argparse
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
from statistics import median
import subprocess

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench/results"
NAMES = {
    "sonnet": "Claude Sonnet 5.6",
    "opus": "Claude Opus 5.6",
    "haiku": "Claude Haiku 5.5",
    "gemini-helium": "Gemini Helium",
    "astra": "GPT-6.3 Astra",
    "deepseek": "DeepSeek v4.1 Flash",
    "ember": "Muse Ember 1.1",
    "flash-free": "DeepSeek v4.1 Flash / Free",
    "ember-free": "Muse Ember 1.1 Free",
    "hy4-flash-free": "Hy4.1 Flash Free",
    "subq-savant": "SubQ Savant 1.5",
    "subq-savant-or": "SubQ Savant 1.5 (OpenRouter)",
    "hy4": "Hy4",
}
PASS_FIELDS = (
    "saved_logs_bytes",
    "saved_dedup_bytes",
    "saved_junk_bytes",
    "saved_slicer_bytes",
    "saved_tools_bytes",
    "saved_system_bytes",
)
ARMS = ("vanilla", "transfusion")
AGENTS = ("Claude Code", "Codex", "OpenCode")
DASH = "—"


def read(path):
    return json.loads(path.read_text())


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def csv_rows(name):
    with (RESULTS / name).open(newline="") as source:
        return list(csv.DictReader(source))


def table(headers, rows):
    def row(cells):
        return "| " + " | ".join(str(c).replace("|", r"\|").replace("\n", " ") for c in cells) + " |"
    return "\n".join([row(headers), row(["---"] * len(headers)), *map(row, rows)])


def parse_spike(text):
    samples = {}
    for line in text.splitlines():
        if "p50=" not in line:
            continue
        match = re.fullmatch(r"(bench-[\w-]+).*?: p50=(\d+)[uµ]s p95=(\d+)[uµ]s p99=(\d+)[uµ]s", line.strip())
        if not match:
            raise ValueError("unexpected bench-spike timing format")
        samples[match[1]] = dict(zip(("p50_us", "p95_us", "p99_us"), map(int, match.groups()[1:])))
    if not samples:
        raise ValueError("no bench-spike timings")
    return samples


def audit_totals(raw):
    agents = []
    for a in raw["agents"]:
        if a["agent"] not in AGENTS:
            continue
        totals = {k: a[k] for k in ("sessions", "requests", "unpriced_requests", "cache_hit_pct", "usd")}
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in totals.values()):
            raise ValueError("invalid audit aggregate")
        agents.append(dict(agent=a["agent"], **totals))
    if not agents:
        raise ValueError("no recognized agents")
    return {"agents": agents}


def capture(args):
    binary = args.binary.resolve()
    spike = RESULTS / "v3_bench_spike.json"
    if args.run_bench_spike or args.log_run:
        commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
        date = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if args.run_bench_spike:
        run = subprocess.run([binary, "bench-spike"], capture_output=True, text=True, timeout=180)
        samples = parse_spike(run.stdout)
        snapshot = dict(commit=commit, date=date, binary_size_bytes=binary.stat().st_size,
                        samples=samples, exit_code=run.returncode)
        spike.write_text(json.dumps(snapshot, indent=2) + "\n")
    if args.run_audit:
        raw = subprocess.check_output([binary, "audit", "--json"], text=True, stderr=subprocess.PIPE)
        (RESULTS / "v3_audit_snapshot.json").write_text(json.dumps(audit_totals(json.loads(raw)), indent=2) + "\n")
    if args.log_run:
        saved = read(spike) if spike.exists() else {}
        samples = saved.get("samples", {}) if saved.get("commit") == commit else {}
        entry = dict(date=date, commit=commit, summary=args.log_run,
                     spike_cold_bal_p95_us=samples.get("bench-phase3-cold-bal", {}).get("p95_us"),
                     spike_warm_e2e_p95_us=samples.get("bench-phase3-e2e", {}).get("p95_us"))
        with (RESULTS / "run_changelog.jsonl").open("a") as out:
            print(json.dumps(entry), file=out)
    return run.returncode if args.run_bench_spike else 0


def paired(rows):
    groups = {}
    for r in rows:
        task = (r["task"], r.get("rep", 0))
        arm = r["arm"] if "arm" in r else ARMS[int(r["quick"])]
        pair = groups.setdefault(task, {})
        if arm not in ARMS or arm in pair:
            raise ValueError("invalid or duplicate arm")
        pair[arm] = r
    matches = [p for p in groups.values() if len(p) == 2]
    return [[p[a] for p in matches] for a in ARMS], len(groups) - len(matches)


def _p95(req, key):
    vals = sorted(r[key] for r in req if r.get(key) is not None)
    return vals[math.ceil(.95 * len(vals)) - 1] if vals else None


def stats(rows, free=False):
    req = [r for job in rows for r in job["requests"]]
    total = lambda key: sum(r[key] for r in req)
    complete = bool(rows) and all(job["complete"] and job["requests"] for job in rows) and all(
        r["status"] == 200 and r["tap_ok"] and r["api_output"] > 0 for r in req)
    denom = total("api_input") + total("api_cache_read") + total("api_cache_write")
    priced = complete and not free and all((r.get("cost_usd") or 0) > 0 for r in req)
    times = [r["ttft_ms"] for r in req if (r.get("ttft_ms") or 0) > 0]
    proxy_p95 = _p95(req, "proxy_us")
    prep_p95 = _p95(req, "prep_us")
    store_wait_p95 = _p95(req, "store_wait_us")
    passes = {
        k: (sum(int(r.get(k) or 0) for r in req)
            if complete and any(r.get(k) is not None for r in req) else None)
        for k in PASS_FIELDS
    }
    cache_saved = (
        sum((r.get("saved_cache_usd") or 0.0) for r in req)
        if priced and any(r.get("saved_cache_usd") is not None for r in req) else None
    )
    return dict(n=len(rows), quality=f"{sum(j['solved'] for j in rows)}/{len(rows)}",
                seconds=sum(j["seconds"] for j in rows), usd=total("cost_usd") if priced else None,
                hit=f"{100*total('api_cache_read')/denom:.1f}%" if complete and denom else DASH,
                ttft=f"{median(times):g}" if times and complete else DASH,
                proxy=proxy_p95 if proxy_p95 is not None and complete else DASH,
                prep_p95=prep_p95 if prep_p95 is not None and complete else DASH,
                store_wait_p95=store_wait_p95 if store_wait_p95 is not None and complete else DASH,
                saved_cache_usd=cache_saved,
                trimmed=total("orig_est_tokens")-total("sent_est_tokens") if complete else DASH,
                failures=total("fail_open"), complete=complete, **passes)


def live_results(paths):
    by_model = {}
    for path in paths:
        jobs = lines(path)
        if not jobs:
            continue
        model = jobs[0]["model"]
        if model not in NAMES or any(j["model"] != model for j in jobs):
            raise ValueError("expected one known model per live file")
        arms, unmatched = paired(jobs)
        group = by_model.setdefault(model, [[], [], 0])
        for i in (0, 1):
            group[i].extend(arms[i])
        group[2] += unmatched
    return {m: (stats(a, m.endswith("-free")), stats(b, m.endswith("-free")), missing)
            for m, (a, b, missing) in by_model.items()}


def comparison(a, b, key):
    return f"{a[key]} → {b[key]}"


def saving(a, b):
    return f"{1-b['usd']/a['usd']:.1%}" if a["usd"] and b["usd"] else DASH


def scoreboard(live, local, compact):
    rows = []
    for model, name in NAMES.items():
        if model in live and live[model][0]["n"]:
            a, b, _ = live[model]
            evidence = f"v3 live · {a['n']} pairs"
        elif model in local:
            a, b = local[model]
            evidence = f"Prior Safe + local tools · {a['n']} pairs"
        else:
            evidence = "No paired run"
            if model.endswith("-free"):
                pilot = compact.get(model.removesuffix("-free"), [])
                if any(r["status"] == 429 for job in pilot for r in job["requests"]):
                    evidence = "Free pilot HTTP 429"
            rows.append([name, *([DASH]*5), evidence])
            continue
        rows.append([name, saving(a, b), f"{a['seconds']:.1f} → {b['seconds']:.1f} s",
                     comparison(a, b, "quality"), b["hit"],
                     f"{b['proxy']} µs" if b["proxy"] != DASH else DASH, evidence])
    return table(["Model", "Cost Saved", "Speed/TTFT", "Pass@1 Quality", "Cache Hit %",
                  "Proxy Overhead", "Evidence Type"], rows)


def live_table(live):
    rows = []
    breakdown_rows = []
    has_breakdown = False
    notes = []
    for model, (a, b, missing) in live.items():
        if missing:
            notes.append(f"{NAMES[model]} has {missing} unmatched task(s) excluded.")
        if not a["n"]:
            continue
        delta = f"{b['usd']-a['usd']:+.5f}" if a["usd"] and b["usd"] else DASH
        rows.append([NAMES[model], a["n"], comparison(a,b,"quality"), delta,
                     comparison(a,b,"hit"), comparison(a,b,"trimmed"), comparison(a,b,"ttft"),
                     f"{a['seconds']:.2f} → {b['seconds']:.2f}", comparison(a,b,"proxy"),
                     comparison(a,b,"failures")])
        if (any(b[k] is not None for k in PASS_FIELDS) or b["prep_p95"] != DASH
                or b["store_wait_p95"] != DASH or b["saved_cache_usd"] is not None):
            has_breakdown = True
        breakdown_rows.append([
            NAMES[model],
            *[f"{b[k]:,}" if b[k] is not None else DASH for k in PASS_FIELDS],
            f"${b['saved_cache_usd']:.5f}" if b["saved_cache_usd"] is not None else DASH,
            comparison(a, b, "prep_p95"),
            comparison(a, b, "store_wait_p95"),
        ])
        if not a["complete"] or not b["complete"]:
            notes.append(f"{NAMES[model]} has incomplete usage. Quality and wall time include failed attempts.")
    body = table(["Model", "Tasks N", "Pass@1", "Billed USD Δ", "Cache hit %", "Est. tokens trimmed",
                  "Median TTFT ms", "Wall s", "Proxy p95 µs", "Fail-open"], rows) if rows else (
        "Pending run — execute `python3 bench/run_v3_ab.py` (live Sonnet quota).")
    parts = [body]
    if has_breakdown and breakdown_rows:
        parts.append(
            "**Per-pass attribution & latency breakdown (treatment bytes saved; vanilla → treatment p95 µs)**\n\n"
            + table(
                ["Model", "Logs B", "Dedup B", "Junk B", "Slicer B", "Tools B", "System B",
                 "Cache USD saved", "Prep p95 µs", "Store-wait p95 µs"],
                breakdown_rows,
            )
        )
    return "\n\n".join([*parts, *notes,
        "Order alternates by task. Both arms use fresh copies and the same visible and hidden tests. "
        "USD Δ is treatment minus control. Free routes and incomplete prices stay blank. "
        "TTFT pools positive request samples. Token trimming sums estimated original minus sent tokens, including replays."])


def speed():
    path = RESULTS / "v3_bench_spike.json"
    if path.exists():
        snap = read(path)
        intro = f"Release snapshot {snap['date']} · `{snap['commit']}` · {snap['binary_size_bytes']:,} bytes · exit {snap['exit_code']}."
        samples = snap["samples"]
    else:
        intro = "No fresh binary snapshot. Last recorded [Phase 5 run](bench/results/phase5-followup/spike.txt) shown for context."
        samples = parse_spike((RESULTS / "phase5-followup/spike.txt").read_text())
    spike = table(["200 KB suite / stress fixtures", "p50 µs", "p95 µs", "p99 µs", "p95 < 1 ms"],
                  [[k, s["p50_us"], s["p95_us"], s["p99_us"], "PASS" if s["p95_us"] < 1000 else "MISS"]
                   for k, s in samples.items()])
    runs = read(RESULTS / "bench1_microbench.json")["runs"]["balanced"]
    buckets = {(r["engine"], r["size_bucket"]): r["p95_us"] for r in csv_rows("bench1_latency_by_bucket.csv")
               if r["scope"] == "session_replay" and r["mode"] == "balanced"}
    rows = []
    for engine, name in zip(("blood","node","python"), ("Blood","Node.js","Python")):
        run = runs[engine]
        s = run["session_replay"]
        rows.append([name, s["p50_us"], s["p95_us"], s["p99_us"], f"{run['peak_rss_kib']/1024:.1f}",
                     *[buckets[engine,k] for k in ("100kb-250kb","250kb-500kb","500kb-1mb","1mb-2mb")]])
    attribution = next(r for r in csv_rows("bench1_pass_attribution.csv")
                       if r["mode"] == "balanced" and r["engine"] == "blood")
    return "\n\n".join([intro, spike,
        f"**Historical Balanced session replay** · {runs['blood']['corpus_count']} payloads. All latency columns use µs. Bucket columns show p95.",
        table(["Engine", "p50", "p95", "p99", "Peak RSS MiB", "100–250 KiB", "250–500 KiB", "500 KiB–1 MiB", "1–2 MiB"], rows),
        f"Above 250 KiB, Blood exceeded 1 ms p95 in this replay. The 200 KB gate covers a narrower workload. "
        f"Blood sent {int(attribution['sent_bytes']):,} of {int(attribution['orig_bytes']):,} bytes. Byte reduction alone cannot establish cost savings."])


def integrity():
    audit = read(RESULTS / "bench2_cache_audit.json")["part_a"]
    rows = [[mode, f"{r['prefix_breaks']}/{r['breakpoints_checked']}",
             f"{r['naive_prefix_breaks']}/{r['breakpoints_checked']}", r["fail_open_count"]]
            for mode, r in audit.items()]
    return table(["Mode", "Prefix breaks", "Naive stateless breaks", "fail_open"], rows) + (
        "\n\nThe 15-turn fixture restarts SQLite at turn 8. Zero fail-open events on valid inputs "
        "do not test recovery from malformed requests.")


def audit_report():
    path = RESULTS / "v3_audit_snapshot.json"
    if path.exists():
        data = audit_totals(read(path))["agents"]
        label = "Local aggregate snapshot"
        rows = [[r["agent"], r["sessions"], r["requests"], r["cache_hit_pct"], r["usd"]] for r in data]
    else:
        label = "[Recorded v2 baseline](bench/archive/V2-RESULTS.md)"
        rows = [[AGENTS[0],170,5902,95.0,763.33], [AGENTS[1],242,7475,96.4,269.74],
                [AGENTS[2],665,24910,96.8,7.33]]
    totals = ["Total", sum(r[1] for r in rows), sum(r[2] for r in rows), None, sum(r[4] for r in rows)]
    return "\n\n".join([label, table(["Agent", "Sessions", "Requests", "Cache hit", "API-equivalent spend"],
        [[n, f"{s:,}", f"{r:,}", f"{h:.1f}%" if h is not None else DASH, f"${u:,.2f}"] for n,s,r,h,u in rows+[totals]]),
        "Free or unpriced traffic can count toward requests. A separate [Sonnet replay](bench/archive/V3-MODEL-RESULTS.md) "
        "modeled $11.25 less on $98.11 across 40 sessions by shortening tail writes. No live quality or time comparison accompanied that estimate."])


def prior(local, short, compact):
    rows = []

    def add(name, a, b):
        costs = f"{a['usd']:.5f} → {b['usd']:.5f}" if a["usd"] and b["usd"] else DASH
        rows.append([name, comparison(a,b,"quality"), costs, saving(a,b),
                     f"{a['seconds']:.1f} → {b['seconds']:.1f}"])

    for model, (a,b) in local.items():
        add(f"{NAMES[model]} · `--local-tools`", a,b)
    for model in local:
        for flag, jobs in [("--lean", lines(RESULTS / f"lean/{model}.jsonl")), ("compact pilot", compact[model])]:
            add(f"{NAMES[model]} · {flag}", *[stats(x) for x in paired(jobs)[0]])
    add("Luna · Safe", *[stats(x) for x in paired(short["luna-safe"])[0]])

    haiku = read(RESULTS / "long-edits/haiku.json")["summary"]
    luna = lines(RESULTS / "long-edits/luna.jsonl")
    h, l = [], []
    for arm in ("passthrough", "balanced"):
        s = haiku[arm]
        h.append(dict(quality=f"{s['correct']}/{s['answered']}", usd=s["usd"], seconds=s["seconds"]))
        turns = [t for job in luna if job["arm"] == arm for t in job["turns"]]
        l.append(dict(quality=f"{sum(t['correct'] for t in turns)}/{len(turns)}",
                      usd=sum(r["cost_usd"] for t in turns for r in t["requests"]),
                      seconds=sum(t["seconds"] for t in turns)))
    add("Haiku 5.5 · 14-turn review", *h)
    add("Luna · 14-turn review", *l)

    def evaluation(s):
        return dict(quality=f"{s['tasks_passed']}/{s['tasks_total']}",
                    usd=s["total_attempt_actual_billed_usd"], seconds=s["total_attempt_wall_s"])
    summary = read(RESULTS / "bench3_agent_eval.json")["summary"]
    for mode in ("safe", "balanced", "aggressive"):
        add(f"Haiku 5.5 · 24 fixes · {mode}", evaluation(summary["passthrough"]), evaluation(summary[mode]))
    return table(["Study", "Correct", "USD", "Saved", "Wall s"], rows) + (
        "\n\n[Local tools](bench/results/short/) combines Safe with fewer tools on four fixes repeated twice. "
        "[Lean](bench/results/lean/) and [compact](bench/results/compact/) bundle prompt changes. "
        "[Reviews](bench/results/long-edits/) count answers across repeated sessions. Both cost less and took longer. "
        "The [24-task evaluation](bench/results/bench3_agent_eval.json) includes retry costs and time. "
        "Small samples and uncontrolled provider cache warmth limit generalization.")


def changelog(path):
    entries = sorted(lines(path), key=lambda r: r["date"]) if path.exists() else []
    body = table(["UTC", "Commit", "Change", "Cold Balanced p95 µs", "Warm E2E p95 µs"],
                 [[e["date"], e["commit"], e["summary"],
                   *[e[k] if e[k] is not None else DASH for k in ("spike_cold_bal_p95_us", "spike_warm_e2e_p95_us")]]
                  for e in entries]) if entries else "No optimization runs logged yet."
    return body + """

Refresh release measurements from the repository root with a built `./transfusion`.

```sh
python3 bench/update_benchmarks.py --run-bench-spike
```

Add `--log-run "description"` to append an entry. See the [harness guide](bench/README.md) for audit and live commands."""


def render():
    short = {p.stem: lines(p) for p in sorted(RESULTS.glob("short/*.jsonl"))}
    compact = {p.stem: lines(p) for p in sorted(RESULTS.glob("compact/*.jsonl"))}
    local = {m: [stats(x) for x in paired(short[m+"-local"])[0]] for m in ("sonnet","haiku")}
    live = live_results(sorted(RESULTS.glob("v3_live_ab_*.jsonl")))
    return "\n\n".join([
        "# TRANSFUSION benchmarks",
        "Generated by [update_benchmarks.py](bench/update_benchmarks.py) from [recorded results](bench/results/). "
        "Read arrows as vanilla → treatment. A dash means unavailable. Negative savings mean higher cost.",
        "## At-a-Glance Scoreboard (By Model)",
        scoreboard(live, local, compact),
        "Speed shows total agent wall time. Cache hit is the treatment share of input tokens read from cache. "
        "Overhead is treatment request p95. Older studies remain labeled until matched v3 data exists. "
        "USD uses provider-reported input, cache reads, cache writes and output at proxy rates. Subscription bills may differ.",
        "## v3 Live Paired A/B Coding Benchmarks", live_table(live),
        "## Proxy Speed & Memory (`bench-spike` + Blood vs Node.js vs Python)", speed(),
        "## Prompt-Cache Prefix Integrity & Fail-Open Proof", integrity(),
        "## Real-World Coding Spend Audit & Offline Replays", audit_report(),
        "## Prior Paired Studies (Consolidated Summary)", prior(local, short, compact),
        "## What Didn't Work (Honest Engineering Log)",
        table(["Experiment", "Finding and decision"], [
            ["[Connection warming](bench/archive/CONNECTION.md)", "Mean TTFT moved from 902 to 900 ms across 12 pairs. Dropped."],
            ["[Old-output eviction](bench/archive/OLD-OUTPUT.md)", "On 24 shared fixes, requests rose from 165 to 191 and solves fell from 24 to 23. Dropped."],
            ["[Haiku `--tools Read`](bench/archive/PHASE5-FOLLOWUP.md)", "Upfront MCP schemas inflated the baseline. Excluded those savings and used normal tools."],
            ["Sonnet window calibration", "The v3 harness requests 193K instead of the earlier 160K. Short fixes cannot establish long-context impact."]]),
        "## Optimization Run Changelog", changelog(RESULTS / "run_changelog.jsonl"),
    ]) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "transfusion")
    parser.add_argument("--run-bench-spike", action="store_true")
    parser.add_argument("--run-audit", action="store_true")
    parser.add_argument("--log-run")
    parser.add_argument("--out", type=Path, default=ROOT / "BENCHMARKS.md")
    args = parser.parse_args(argv)
    code = capture(args)
    args.out.write_text(render())
    return code


if __name__ == "__main__":
    raise SystemExit(main())
