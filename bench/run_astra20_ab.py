#!/usr/bin/env python3
"""Run matched Astra20 coding tasks. Live runs consume agent quota.

Example:
  python3 bench/run_astra20_ab.py --suite astra20 --model luna-medium --limit 2
  python3 bench/run_astra20_ab.py --suite astra20 --model gemini-helium-medium

Both arms traverse the same local binary, in passthrough or balanced mode.
Unlike run_v3_ab's OpenCode treatment, neither arm overrides tool truncation or
compaction. Tier, effort, prompt and initial files match. Each attempt starts
a new client session with an empty state directory and a new proxy database.
The two arms run sequentially. Alternation balances first position overall,
but cannot eliminate upstream cache effects or separate order from language.

JSONL contains attempt outcomes and numeric proxy telemetry only. The companion
.summary.json compares complete pairs, including failed solutions. USD uses
proxy pricing of provider usage (API equivalents for subscription accounts),
not invoice data. TTFT pools positive request samples. Wall time sums agent
durations, excluding setup and grading. Speedup percentages are time reductions
relative to vanilla. --max-usd stops new pairs only, so in-flight pairs can
overshoot it. Missing usage or prices stop additional pairs under a budget.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import mean, median
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bench import run_v3_ab as v3
from bench.run_agent_eval import _run_verification_tests, _run_with_process_group
from bench.tasks.astra_20 import TASKS, materialize_task
from bench.update_benchmarks import PASS_FIELDS

MODELS = {
    "gemini-helium-medium": "openrouter/google/gemini-helium#medium",
    "agy-helium-medium": "Gemini Helium (Medium)",
    "luna-medium": "gpt-6-luna",
    "sonnet": "claude-sonnet-5-6",
    "haiku": "claude-haiku-5-5",
    "deepseek-free": "opencode/deepseek-v4.1-flash-free",
    "ember-free": "opencode/muse-ember-1.1-free",
}
TOKENS = ("api_input", "api_cache_read", "api_cache_write", "api_output")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--suite", choices=["astra20"], default="astra20")
    parser.add_argument("--model", choices=MODELS, required=True)
    parser.add_argument("--mode", choices=["balanced"], default="balanced")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--limit", type=int, default=len(TASKS))
    parser.add_argument("--max-usd", type=float)
    parser.add_argument("--timeout", type=int, default=150)
    parser.add_argument("--binary", type=Path, default=ROOT / "transfusion")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= len(TASKS) or min(args.timeout, args.concurrency) < 1:
        parser.error("limit must be 1–20, timeout and concurrency must be positive")
    if args.max_usd is not None and (args.max_usd <= 0 or not math.isfinite(args.max_usd)):
        parser.error("max-usd must be positive and finite")
    args.binary = args.binary.resolve()
    args.out = args.out or ROOT / "bench/results" / f"astra20_{args.model}.jsonl"
    return args


def agent(model, url, prompt, work, state):
    """Intentionally has no arm argument. Only the proxy sees the treatment."""
    if model == "luna-medium":
        cmd, env = v3.agent("astra", "vanilla", url, prompt, work=work, state=state)
        cmd[cmd.index("-m") + 1] = MODELS[model]
        return cmd, env
    if model in ("sonnet", "haiku"):
        cmd, env = v3.agent("sonnet", "vanilla", url, prompt, work=work, state=state)
        cmd[cmd.index("--model") + 1] = MODELS[model]
        return cmd, env
    if model == "agy-helium-medium":
        if not os.environ.get("GEMINI_API_KEY"):
            raise RuntimeError("Antigravity Gemini API mode requires GEMINI_API_KEY")
        state.mkdir(mode=0o700)
        settings = state / "settings.json"
        settings.write_text(json.dumps({"modelProvider": "gemini"}))
        env = dict(os.environ, GOOGLE_GEMINI_BASE_URL=url + "/up/google")
        return ["agy", "--no-server", "--settings", str(settings),
                "--model", MODELS[model], "-p", prompt], env

    state.mkdir(mode=0o700)
    provider = MODELS[model].split("/")[0]
    config = {
        "enabled_providers": [provider],
        "provider": {provider: {"options": {"baseURL": f"{url}/up/{provider}/v1"}}},
    }
    env = dict(HOME=str(state), PATH=os.environ["PATH"], LANG="C.UTF-8",
               OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_MODELS_FETCH="1",
               OPENCODE_CONFIG_CONTENT=json.dumps(config))
    if provider == "openrouter" and os.environ.get("OPENROUTER_API_KEY"):
        env["OPENROUTER_API_KEY"] = os.environ["OPENROUTER_API_KEY"]
    else:
        # Pipe only this provider's login directly between the two CLI instances.
        # Never put credentials in arguments, agent output, or the benchmark log.
        with subprocess.Popen(["opencode", "auth", "export", provider, "--standalone"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as source:
            try:
                dest = subprocess.run(["opencode", "auth", "import", "--standalone"],
                                      stdin=source.stdout, env=env, cwd=work, timeout=20,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if source.wait(timeout=5) or dest.returncode:
                    raise RuntimeError(f"OpenCode needs a {provider} login")
            finally:
                if source.poll() is None:
                    source.kill()
    return ["opencode", "run", "--standalone", "--archived", "--format", "json",
            "--model", MODELS[model], "--title", "Coding benchmark", "--", prompt], env


def complete(requests):
    return bool(requests) and all(
        req["status"] == 200 and req["tap_ok"] and (req["api_output"] or 0) > 0
        and all(req.get(k) is not None for k in TOKENS) for req in requests
    )


def priced(row):
    return row["complete"] and complete(row["requests"]) and all(
        0 < (req.get("cost_usd") or 0) < math.inf for req in row["requests"]
    )


def attempt(args, task, arm):
    with tempfile.TemporaryDirectory(prefix="astra20_") as tmp:
        state, db = Path(tmp) / "state", Path(tmp) / "run.sqlite"
        work = materialize_task(task.task_id, Path(tmp) / "repo")
        upstream = "astra" if args.model == "luna-medium" else ("sonnet" if args.model in ("sonnet", "haiku") else "gemini-helium")
        with v3.proxy(args.binary, db, arm, model=upstream) as url:
            cmd, env = agent(args.model, url, task.prompt, work, state)
            start = time.monotonic()
            rc, _, _, timeout = _run_with_process_group(cmd, work, args.timeout, env)
            seconds = round(time.monotonic() - start, 3)
        requests = v3.telemetry(db)
        visible, hidden, tampered, _, _, error = _run_verification_tests(task, work)
        return dict(seconds=seconds, rc=rc, timeout=timeout, visible=visible, hidden=hidden,
                    tampered=tampered, verification_error=error, requests=requests,
                    complete=complete(requests),
                    solved=rc == 0 and not timeout and visible and hidden and not tampered)


def stats(jobs):
    reqs = [r for job in jobs for r in job["requests"]]
    valid = bool(jobs) and all(job["complete"] and complete(job["requests"]) for job in jobs)
    cost = sum(map(v3.row_cost_usd, jobs)) if valid and all(map(priced, jobs)) else None

    def total(key):
        if valid and all(r.get(key) is not None for r in reqs):
            return sum(r[key] for r in reqs)
        return None

    def percentile(key):
        if valid and all(r.get(key) is not None for r in reqs):
            return v3._p95(reqs, key)
        return None

    times = [r["ttft_ms"] for r in reqs if (r.get("ttft_ms") or 0) > 0 and valid]
    inputs = sum(total(key) for key in TOKENS[:3]) if valid else 0
    orig, sent = total("orig_est_tokens"), total("sent_est_tokens")
    solved = sum(job["solved"] for job in jobs)
    return {
        "tasks": len(jobs), "solved": solved, "pass_at_1": f"{solved}/{len(jobs)}" if jobs else None,
        "pass_pct": 100 * solved / len(jobs) if jobs else None,
        "complete": valid, "requests": len(reqs),
        "cost_usd": cost, "usd_per_task": cost / len(jobs) if cost is not None else None,
        "wall_s": sum(job["seconds"] for job in jobs) if jobs else None,
        "cache_hit_pct": 100 * total("api_cache_read") / inputs if inputs else None,
        "estimated_tokens_trimmed": orig - sent if None not in (orig, sent) else None,
        "ttft_samples": len(times), "ttft_median_ms": median(times) if times else None,
        "ttft_mean_ms": mean(times) if times else None,
        "ttft_p95_ms": v3._p95([{"ms": t} for t in times], "ms"),
        "proxy_p95_us": percentile("proxy_us"),
        "fail_open": sum(r["fail_open"] for r in reqs) if reqs and all(
            r.get("fail_open") is not None for r in reqs) else None,
        **{k: total(k) for k in (*TOKENS, *PASS_FIELDS)},
    }


def comparison(vanilla, transfusion):
    a, b = stats(vanilla), stats(transfusion)
    delta = {key: b[key] - value for key, value in a.items()
             if type(value) in (int, float) and b[key] is not None}
    for key in ("cost_usd", "usd_per_task", "wall_s", "ttft_median_ms", "ttft_mean_ms", "ttft_p95_ms"):
        suffix = "saved_pct" if key in ("cost_usd", "usd_per_task") else "speedup_pct"
        delta[f"{key}_{suffix}"] = -100 * delta[key] / a[key] if a[key] and key in delta else None
    return {"vanilla": a, "transfusion": b, "delta": delta}


def report(args, done):
    tasks = [t.task_id for t in TASKS[:args.limit]]
    matched = [task for task in tasks if all((task, arm) in done for arm in v3.ARMS)]
    return {
        "suite": args.suite, "model": args.model, "model_id": MODELS[args.model], "effort": "medium",
        "mode": args.mode, "requested_pairs": len(tasks), "matched_pairs": len(matched),
        "missing_pairs": [task for task in tasks if task not in matched],
        "cost_provenance": "proxy_priced_provider_usage",
        "method":
                  "Passthrough vs balanced, identical agent options. Delta is treatment minus vanilla. "
                  "USD is API-equivalent. Speedup is percent time reduction. See --help for limitations.",
        "totals": comparison(*[[done[t, arm] for t in matched] for arm in v3.ARMS]),
        "per_task": {t: comparison([done[t, "vanilla"]], [done[t, "transfusion"]]) for t in matched},
    }


def run_config(args):
    # A larger --limit or a revised budget can resume the same experiment.
    with args.binary.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    suite = hashlib.sha256()
    for task in TASKS:
        suite.update(json.dumps([task.prompt, task.files, task.hidden_tests, task.test_cmd],
                                sort_keys=True).encode())
    return dict(suite=args.suite, model=args.model, model_id=MODELS[args.model],
                mode=args.mode, timeout_s=args.timeout, binary_sha256=digest,
                suite_sha256=suite.hexdigest())


def run(args):
    config = run_config(args)
    done = {}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    selected = TASKS[:args.limit]
    orders = {task.task_id: v3.pair_order(i) for i, task in enumerate(selected)}
    if args.resume and args.out.exists():
        for line in args.out.read_text().splitlines():
            row = json.loads(line)
            key = row["task"], row["arm"]
            if (key in done or key[0] not in orders or key[1] not in v3.ARMS
                    or any(row.get(k) != v for k, v in config.items())
                    or row.get("position") != orders[key[0]].index(key[1])):
                raise ValueError("incompatible or duplicate Astra20 resume row")
            done[key] = row

    stop = threading.Event()
    lock = threading.Lock()

    def pair(task):
        try:
            with lock:
                if stop.is_set():
                    return
                arms = orders[task.task_id]
                missing = [arm for arm in arms if (task.task_id, arm) not in done]
                if missing and args.max_usd is not None:
                    if (not all(map(priced, done.values()))
                            or sum(map(v3.row_cost_usd, done.values())) >= args.max_usd):
                        stop.set()
                        print("Stopped new pairs at budget or incomplete pricing.", flush=True)
                        return
            for arm in missing:
                row = dict(config, task=task.task_id, arm=arm, position=arms.index(arm),
                           **attempt(args, task, arm))
                with lock:
                    stream.write(json.dumps(row, allow_nan=False) + "\n")
                    stream.flush()
                    done[task.task_id, arm] = row
                    outcome = "PASS" if row["solved"] else "FAIL"
                    print(task.task_id, arm, outcome, f"{row['seconds']}s",
                          f"${v3.row_cost_usd(row):.6f}" if priced(row) else "unpriced/incomplete",
                          flush=True)
        except BaseException:
            stop.set()
            raise

    with args.out.open("a" if args.resume else "x") as stream:
        if args.concurrency == 1:
            for task in selected:
                pair(task)
        else:
            with ThreadPoolExecutor(args.concurrency) as pool:
                try:
                    list(pool.map(pair, selected))
                except BaseException:
                    stop.set()
                    raise
    result = report(args, done)
    summary = args.out.with_suffix(".summary.json")
    summary.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps(result["totals"], indent=2), flush=True)
    print(f"Matched {result['matched_pairs']}/{args.limit} pairs. Full report at {summary}")
    return result


if __name__ == "__main__":
    run(parse_args())
