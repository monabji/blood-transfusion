"""Run matched coding tasks through an ephemeral v3 proxy. Uses live agent quota."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing, contextmanager
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import select
import shutil
import signal
import sqlite3
from statistics import median
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bench.run_agent_eval import _run_verification_tests, _run_with_process_group
from bench.tasks.catalog import TASKS, get_task, materialize_task

MODELS = {
    "sonnet": "claude-sonnet-5-6",
    "opus": "claude-opus-5-6",
    "astra": "gpt-6.3-astra",
    "flash-free": "opencode/deepseek-v4.1-flash-free",
    "ember-free": "opencode/muse-ember-1.1-free",
    "hy4-flash-free": "opencode/hy4-flash-free",
    "subq-savant": "opencode/subq-savant-1.5",
    "subq-savant-or": "openrouter/subquadratic/subq-savant-1.5",
    "hy4": "opencode/hy4",
    "deepseek": "opencode/deepseek-v4.1-flash",
    "ember": "opencode/muse-ember-1.1",
    "gemini-helium": "opencode/gemini-helium",
}
CODEX_UPSTREAM = "https://chatgpt.com/backend-api/codex"
ALL_TASKS = [t.task_id for pair in zip(
    [t for t in TASKS if t.language == "python"],
    [t for t in TASKS if t.language == "node"]) for t in pair]
DEFAULT_TASKS = ALL_TASKS[:12]
ARMS = ("vanilla", "transfusion")
FIELDS = """status api_input api_cache_read api_cache_write api_output cost_usd saved_usd
ttft_ms total_ms proxy_us orig_est_tokens sent_est_tokens new_stripped_bytes
replayed_stripped_bytes fail_open tap_ok
saved_logs_bytes saved_dedup_bytes saved_junk_bytes saved_slicer_bytes
saved_tools_bytes saved_system_bytes prep_us store_wait_us saved_cache_usd""".split()
DASH = "—"


def pair_order(index):
    return ARMS[::-1] if index % 2 else ARMS


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, default="sonnet")
    pool = parser.add_mutually_exclusive_group()
    pool.add_argument("--tasks", nargs="+", choices=[t.task_id for t in TASKS], default=DEFAULT_TASKS)
    pool.add_argument("--all-tasks", action="store_true",
                      help=f"Use all {len(ALL_TASKS)} catalog tasks, Python and Node interleaved")
    parser.add_argument("--reps", type=int, default=1,
                        help="Run the whole task list this many times (default: 1)")
    parser.add_argument("--limit", type=int,
                        help="Keep only the first N (task, rep) pairs, counted after --reps")
    parser.add_argument("--concurrency", type=int, default=1,
                        help=("Run up to N pairs at once (default: 1); the two arms of a pair stay sequential. "
                              "Values above 1 add load that can skew latency numbers"))
    parser.add_argument("--binary", type=Path, default=ROOT / "transfusion")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument(
        "--max-usd",
        type=float,
        help=(
            "Stop cleanly before starting the next pair once cumulative billed USD reaches this cap "
            "(pairs already in flight, up to --concurrency of them, still finish both arms)"
        ),
    )
    parser.add_argument("--standard-tier", action="store_true",
                        help="Pass --standard-tier to proxy in treatment arm (off by default for fair tier A/B)")
    parser.add_argument("--update-benchmarks", action="store_true")
    args = parser.parse_args(argv)
    if args.timeout < 1 or (args.limit is not None and args.limit < 1):
        parser.error("timeout and limit must be positive")
    if args.reps < 1 or args.concurrency < 1:
        parser.error("reps and concurrency must be at least 1")
    if args.max_usd is not None and (not math.isfinite(args.max_usd) or args.max_usd <= 0):
        parser.error("max-usd must be positive and finite")
    if args.all_tasks:
        args.tasks = ALL_TASKS
    if len(set(args.tasks)) != len(args.tasks):
        parser.error("duplicate task")
    args.pairs = [(task_id, rep) for rep in range(args.reps) for task_id in args.tasks][:args.limit]
    args.tasks = args.tasks[:args.limit]
    args.binary = args.binary.resolve()
    args.out = args.out or ROOT / "bench/results" / f"v3_live_ab_{args.model}.jsonl"
    return args


def proxy_cmd(binary, db, arm, model="sonnet", standard_tier=False):
    mode = "--passthrough" if arm == "vanilla" else "--mode=balanced"
    cmd = [str(binary), "--port", "0", mode, "--db", str(db), "--no-hud"]
    if model == "astra":
        cmd += ["--openai-upstream", CODEX_UPSTREAM]
    if arm == "transfusion" and standard_tier:
        cmd.append("--standard-tier")
    return cmd


@contextmanager
def proxy(binary, db, arm, model="sonnet", standard_tier=False):
    cmd = proxy_cmd(binary, db, arm, model=model, standard_tier=standard_tier)
    with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as proc:
        try:
            if not select.select([proc.stderr], [], [], 15)[0]:
                raise TimeoutError("proxy startup timed out")
            match = re.search(rb"listening on http://127\.0\.0\.1:(\d+)", proc.stderr.readline())
            if not match:
                raise RuntimeError("proxy failed to announce its loopback port")
            def drain():
                for _ in proc.stderr:
                    pass
            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
            yield f"http://127.0.0.1:{int(match[1])}"
        finally:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise


@lru_cache(maxsize=1)
def _bwrap_available():
    if not shutil.which("bwrap"):
        return False
    try:
        res = subprocess.run(
            ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
             "--tmpfs", "/tmp", "--unshare-pid", "--die-with-parent", "true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _codex_binary(home=None):
    home = Path.home() if home is None else Path(home)
    mise_codex = home / ".local/share/mise/installs/codex/latest/bin/codex"
    if mise_codex.exists():
        return str(mise_codex)
    found = shutil.which("codex")
    return str(Path(found).resolve()) if found else "codex"


def _copy_codex_auth(auth_src, state_dir):
    state_dir.mkdir(parents=True, exist_ok=True)
    auth_dst = state_dir / "auth.json"
    if auth_src.exists() and not auth_dst.exists():
        data = auth_src.read_bytes()
        fd = os.open(auth_dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(auth_dst, 0o600)


def agent(model, arm, url, prompt, *, work=None, state=None, use_bwrap=None):
    env = os.environ.copy()
    treatment = arm == "transfusion"
    if model in ("sonnet", "opus"):
        env.update(ANTHROPIC_BASE_URL=url, ENABLE_TOOL_SEARCH="true",
                   CLAUDE_CODE_PROMPT_CACHE_TTL="1h", CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL="1h")
        cmd = ["claude", "-p", "--model", MODELS[model], "--permission-mode", "acceptEdits",
               "--allowedTools", "Bash(python3 -m unittest:*)", "Bash(node --test:*)",
               "--output-format", "json", "--no-session-persistence",
               # `transfusion on` sets this in ~/.claude/settings.json, which beats process env.
               "--settings", json.dumps({"env": {"ANTHROPIC_BASE_URL": url}})]
        if treatment:
            cmd += ["--autocompact", "200000" if model == "opus" else "193000"]
        cmd.append("--")
    elif model == "astra":
        home = Path.home()
        codex_bin = _codex_binary(home)
        provider_cfg = (
            f'model_providers.tf={{name="Transfusion",base_url="{url}/v1",'
            'wire_api="responses",requires_openai_auth=true,supports_websockets=false}'
        )
        codex_cmd = [
            codex_bin, "exec",
            "--sandbox", "workspace-write",
            "--web-search", "disabled",
            "--no-subagents",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "-m", MODELS[model],
            "--effort", "medium",
            "-c", 'model_provider="tf"',
            "-c", provider_cfg,
            "--json",
        ]
        want_bwrap = _bwrap_available() if use_bwrap is None else bool(use_bwrap)
        if want_bwrap and work is not None and state is not None:
            work_path, state_path = Path(work), Path(state)
            state_path.mkdir(parents=True, exist_ok=True)
            auth = home / ".codex/auth.json"
            cmd = [
                "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                "--tmpfs", "/tmp", "--tmpfs", str(home),
                "--unshare-pid", "--die-with-parent", "--chdir", str(work_path),
            ]
            for path in (home / ".local/share/mise", home / ".local/share/uv"):
                if path.exists():
                    cmd += ["--ro-bind", str(path), str(path)]
            codex_path = Path(codex_bin)
            if (codex_path.is_absolute() and codex_path.is_relative_to(home)
                    and not codex_path.is_relative_to(home / ".local/share/mise")):
                cmd += ["--ro-bind", str(codex_path), str(codex_path)]
            cmd += ["--bind", str(state_path), str(home / ".codex")]
            if auth.exists():
                cmd += ["--ro-bind", str(auth), str(auth)]
            cmd += ["--bind", str(work_path), str(work_path), *codex_cmd]
            env.pop("CODEX_HOME", None)
        else:
            if state is not None:
                state_path = Path(state)
                _copy_codex_auth(home / ".codex/auth.json", state_path)
                env["CODEX_HOME"] = str(state_path)
            cmd = codex_cmd
    else:
        provider = MODELS[model].split("/")[0]
        config = {"provider": {provider: {"options": {"baseURL": f"{url}/up/{provider}/v1"}}}}
        if treatment:
            config.update(tool_output={"max_lines": 1000, "max_bytes": 32768},
                          compaction={"auto": True, "background": True})
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
        cmd = ["opencode", "run", "--standalone", "--archived", "--format", "json",
               "--model", MODELS[model], "--title", "Coding benchmark"]
    return [*cmd, prompt], env


def telemetry(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(f"""SELECT {','.join(FIELDS)} FROM requests
            WHERE route NOT IN ('anthropic.count_tokens','passthrough') ORDER BY rowid""")
        return [dict(zip(FIELDS, row)) for row in rows]


def row_cost_usd(row):
    return sum((r.get("cost_usd") or 0.0) for r in row.get("requests", []))


def _p95(reqs, key):
    vals = sorted(r[key] for r in reqs if r.get(key) is not None)
    return vals[math.ceil(0.95 * len(vals)) - 1] if vals else None


def _fmt_pair(a, b, unit=""):
    sa = DASH if a is None else f"{a:g}" if isinstance(a, float) else str(a)
    sb = DASH if b is None else f"{b:g}" if isinstance(b, float) else str(b)
    suffix = f" {unit}" if unit and (sa != DASH or sb != DASH) else ""
    return f"{sa} → {sb}{suffix}"


def _say(text):
    # One write per line, so output from concurrent pairs cannot interleave mid-line.
    print(text + "\n", end="", flush=True)


def row_key(row):
    """Rows written before --reps existed have no "rep" and count as rep 0."""
    return row["task"], row.get("rep", 0), row["arm"]


def format_summary(model, done, pairs):
    """Totals over completed (task, rep) pairs; `done` maps row_key(row) to row."""
    completed = [pair for pair in pairs if all((*pair, arm) in done for arm in ARMS)]
    n = len(completed)
    if n == 0:
        return f"Summary ({model}): 0/{len(pairs)} completed pairs"

    arm_stats = {}
    for arm in ARMS:
        jobs = [done[(*pair, arm)] for pair in completed]
        reqs = [r for j in jobs for r in j["requests"]]
        complete = all(j["complete"] and j["requests"] for j in jobs) and all(
            r["status"] == 200 and r["tap_ok"] and r["api_output"] > 0 for r in reqs)
        usd = sum((r.get("cost_usd") or 0.0) for r in reqs)
        priced = complete and not model.endswith("-free") and all((r.get("cost_usd") or 0.0) > 0 for r in reqs)
        ttfts = [r["ttft_ms"] for r in reqs if (r.get("ttft_ms") or 0) > 0]
        arm_stats[arm] = dict(
            solved=sum(1 for j in jobs if j["solved"]),
            usd=usd,
            priced=priced,
            ttft=median(ttfts) if ttfts and complete else None,
            proxy_p95=_p95(reqs, "proxy_us") if complete else None,
            prep_p95=_p95(reqs, "prep_us") if complete else None,
            store_wait_p95=_p95(reqs, "store_wait_us") if complete else None,
        )

    v, t = arm_stats["vanilla"], arm_stats["transfusion"]
    total_usd = v["usd"] + t["usd"]
    if v["priced"] and t["priced"] and v["usd"] > 0:
        savings = f"{1 - t['usd'] / v['usd']:.1%}"
        cost_str = f"total USD ${total_usd:.5f} (${v['usd']:.5f} → ${t['usd']:.5f}, savings {savings})"
    else:
        cost_str = f"total USD ${total_usd:.5f} (unpriced/incomplete, savings {DASH})" if total_usd > 0 else f"unpriced/incomplete (savings {DASH})"

    line1 = f"Summary ({model}): {n}/{len(pairs)} pairs | solved {v['solved']}/{n} → {t['solved']}/{n} | {cost_str}"
    line2 = (
        f"  median TTFT {_fmt_pair(v['ttft'], t['ttft'], 'ms')} | "
        f"proxy p95 {_fmt_pair(v['proxy_p95'], t['proxy_p95'], 'µs')} | "
        f"prep p95 {_fmt_pair(v['prep_p95'], t['prep_p95'], 'µs')} | "
        f"store_wait p95 {_fmt_pair(v['store_wait_p95'], t['store_wait_p95'], 'µs')}"
    )
    return f"{line1}\n{line2}"


_SECRET_RE = re.compile(
    r"(?i)"
    r"(?:sk-[A-Za-z0-9_-]+"
    r"|AIza[0-9A-Za-z_-]+"
    r"|Authorization:\s*(?:Bearer|Basic)\s+\S+"
    r"|bearer\s+\S+"
    r"|\"access_token\"\s*:\s*\"[^\"]+\""
    r"|\"refresh_token\"\s*:\s*\"[^\"]+\""
    r"|x-api-key\s*[:=]\s*\S+"
    r"|api[_-]?key\s*[:=]\s*\S+)"
)


def _redact_stderr(text):
    return _SECRET_RE.sub("[REDACTED]", text)


def attempt(args, task, arm):
    with tempfile.TemporaryDirectory(prefix="tf_pair_") as tmp:
        work, state, db = Path(tmp) / "repo", Path(tmp) / "state", Path(tmp) / "run.sqlite"
        materialize_task(task.task_id, work)
        with proxy(args.binary, db, arm, model=args.model, standard_tier=args.standard_tier) as url:
            cmd, env = agent(args.model, arm, url, task.prompt, work=work, state=state)
            start = time.monotonic()
            rc, _, err, timeout = _run_with_process_group(cmd, work, args.timeout, env)
            seconds = round(time.monotonic() - start, 3)
        if rc != 0 and err:
            tail = _redact_stderr(err)[-200:]
            _say(f"  [stderr_tail {task.task_id}/{arm} rc={rc}]: {tail!r}")
        requests = telemetry(db)
        visible, hidden, tampered, *_ = _run_verification_tests(task, work)
        complete = bool(requests) and all(
            r["status"] == 200 and r["tap_ok"] and r["api_output"] > 0 for r in requests)
        return dict(model=args.model, task=task.task_id, arm=arm,
                    standard_tier=args.standard_tier, seconds=seconds,
                    rc=rc, timeout=timeout, visible=visible, hidden=hidden, tampered=tampered,
                    solved=rc == 0 and visible and hidden and not tampered,
                    complete=complete, requests=requests)


def main(argv=None):
    args = parse_args(argv)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    done = {}
    if args.resume and args.out.exists():
        for line in args.out.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            key = row_key(row)
            if row["model"] != args.model or key in done or row["arm"] not in ARMS:
                raise ValueError("incompatible resume file")
            done[key] = row
    spent_usd = sum(row_cost_usd(r) for r in done.values())
    paid_model = not args.model.endswith("-free")
    unpriced_stop_reason = None
    lock = threading.Lock()  # guards done, spent_usd, unpriced_stop_reason, the JSONL file and progress output
    stop_event = threading.Event()  # start no new pair; pairs in flight finish both arms
    interrupted = threading.Event()  # Ctrl-C also hits the proxies, so in-flight attempts are void

    def stop_message(label):
        if spent_usd >= args.max_usd:
            return (f"Stopping before {label}: cumulative billed USD ${spent_usd:.5f} "
                    f">= --max-usd ${args.max_usd:.5f}")
        if unpriced_stop_reason is not None:
            return (f"Stopping before {label}: {unpriced_stop_reason} "
                    f"(cannot enforce --max-usd ${args.max_usd:.5f})")
        return None

    def run_pair(index, task_id, rep, out):
        nonlocal spent_usd, unpriced_stop_reason
        label = f"{task_id} rep {rep}" if args.reps > 1 else task_id
        with lock:
            if stop_event.is_set():
                return
            missing_arms = [arm for arm in pair_order((index % len(args.tasks)) + rep) if (task_id, rep, arm) not in done]
            if missing_arms and args.max_usd is not None:
                message = stop_message(label)
                if message:
                    stop_event.set()
                    _say(message)
                    return
        for arm in missing_arms:
            if interrupted.is_set():
                return
            row = dict(attempt(args, get_task(task_id), arm), rep=rep)
            line = json.dumps(row, allow_nan=False)
            cost = row_cost_usd(row)
            with lock:
                if interrupted.is_set():
                    return
                out.write(line + "\n")
                out.flush()
                done[task_id, rep, arm] = row
                spent_usd += cost
                if args.max_usd is not None and paid_model and (not row["complete"] or cost <= 0):
                    reason = "incomplete usage" if not row["complete"] else "unpriced/zero cost"
                    unpriced_stop_reason = f"paid attempt {label}/{arm} returned {reason}"
        with lock:
            progress = f"{index+1}/{len(args.pairs)} {label}"
            for arm in ARMS:
                row = done[task_id, rep, arm]
                cost = row_cost_usd(row)
                usd = f"${cost:.5f}" if row["complete"] and cost and paid_model else "unpriced/incomplete"
                progress += f"  {arm} {'PASS' if row['solved'] else 'FAIL'} {row['seconds']}s {usd}"
            _say(progress)

    def pair_worker(*job):
        try:
            run_pair(*job)
        except BaseException:
            stop_event.set()  # set here so this thread cannot pick up another pair first
            raise

    with args.out.open("a" if args.resume else "x") as out:
        jobs = [(i, task_id, rep, out) for i, (task_id, rep) in enumerate(args.pairs)]
        if args.concurrency == 1:
            # On the main thread, so Ctrl-C aborts the running attempt at once.
            for job in jobs:
                run_pair(*job)
        else:
            with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
                try:
                    for future in as_completed([pool.submit(pair_worker, *job) for job in jobs]):
                        future.result()
                except KeyboardInterrupt:
                    interrupted.set()
                    stop_event.set()
                    raise
    print(format_summary(args.model, done, args.pairs), flush=True)
    if args.update_benchmarks:
        subprocess.run([sys.executable, ROOT / "bench/update_benchmarks.py"], check=True)


if __name__ == "__main__":
    main()
