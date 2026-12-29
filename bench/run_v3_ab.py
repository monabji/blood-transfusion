"""Run matched coding tasks through an ephemeral v3 proxy. Uses live agent quota."""
import argparse
import json
import os
from pathlib import Path
import re
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing, contextmanager

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bench.run_agent_eval import _run_verification_tests, _run_with_process_group
from bench.tasks.catalog import TASKS, get_task, materialize_task

MODELS = {
    "sonnet": "claude-sonnet-5-6",
    "flash-free": "opencode/deepseek-v4.1-flash-free",
    "ember-free": "opencode/muse-ember-1.1-free",
    "gemini-helium": "openrouter/google/gemini-helium",
}
DEFAULT_TASKS = [t.task_id for pair in zip(
    [t for t in TASKS if t.language == "python"][:6],
    [t for t in TASKS if t.language == "node"][:6]) for t in pair]
ARMS = ("vanilla", "transfusion")
FIELDS = """status api_input api_cache_read api_cache_write api_output cost_usd saved_usd
ttft_ms total_ms proxy_us orig_est_tokens sent_est_tokens new_stripped_bytes
replayed_stripped_bytes fail_open tap_ok""".split()


def pair_order(index):
    return ARMS[::-1] if index % 2 else ARMS


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, default="sonnet")
    parser.add_argument("--tasks", nargs="+", choices=[t.task_id for t in TASKS], default=DEFAULT_TASKS)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--binary", type=Path, default=ROOT / "transfusion")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--update-benchmarks", action="store_true")
    args = parser.parse_args(argv)
    if args.timeout < 1 or (args.limit is not None and args.limit < 1):
        parser.error("timeout and limit must be positive")
    if len(set(args.tasks)) != len(args.tasks):
        parser.error("duplicate task")
    args.tasks = args.tasks[:args.limit]
    args.binary = args.binary.resolve()
    args.out = args.out or ROOT / "bench/results" / f"v3_live_ab_{args.model}.jsonl"
    return args


@contextmanager
def proxy(binary, db, arm):
    mode = "--passthrough" if arm == "vanilla" else "--mode=balanced"
    with subprocess.Popen([binary, "--port", "0", mode, "--db", db, "--no-hud"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as proc:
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


def agent(model, arm, url, prompt):
    env = os.environ.copy()
    treatment = arm == "transfusion"
    if model == "sonnet":
        env.update(ANTHROPIC_BASE_URL=url, ENABLE_TOOL_SEARCH="true",
                   CLAUDE_CODE_PROMPT_CACHE_TTL="1h", CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL="1h")
        cmd = ["claude", "-p", "--model", MODELS[model], "--permission-mode", "acceptEdits",
               "--allowedTools", "Bash(python3 -m unittest:*)", "Bash(node --test:*)",
               "--output-format", "json", "--no-session-persistence"]
        if treatment:
            cmd += ["--autocompact", "193000"]
        cmd.append("--")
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


def attempt(args, task, arm):
    with tempfile.TemporaryDirectory(prefix="tf_pair_") as tmp:
        work, db = Path(tmp) / "repo", Path(tmp) / "run.sqlite"
        materialize_task(task.task_id, work)
        with proxy(args.binary, db, arm) as url:
            cmd, env = agent(args.model, arm, url, task.prompt)
            start = time.monotonic()
            rc, _, err, timeout = _run_with_process_group(cmd, work, args.timeout, env)
            seconds = round(time.monotonic() - start, 3)
        if rc != 0 and err:
            tail = re.sub(r"(?i)(sk-[A-Za-z0-9_-]+|bearer\s+\S+|x-api-key\s*[:=]\s*\S+)", "[REDACTED]", err)[-200:]
            print(f"  [stderr_tail {task.task_id}/{arm} rc={rc}]: {tail!r}", flush=True)
        requests = telemetry(db)
        visible, hidden, tampered, *_ = _run_verification_tests(task, work)
        complete = bool(requests) and all(
            r["status"] == 200 and r["tap_ok"] and r["api_output"] > 0 for r in requests)
        return dict(model=args.model, task=task.task_id, arm=arm, seconds=seconds,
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
            key = row["task"], row["arm"]
            if row["model"] != args.model or key in done or row["arm"] not in ARMS:
                raise ValueError("incompatible resume file")
            done[key] = row
    with args.out.open("a" if args.resume else "x") as out:
        for i, task_id in enumerate(args.tasks):
            for arm in pair_order(i):
                key = task_id, arm
                if key not in done:
                    row = attempt(args, get_task(task_id), arm)
                    print(json.dumps(row, allow_nan=False), file=out, flush=True)
                    done[key] = row
            print(f"{i+1}/{len(args.tasks)} {task_id}", end="")
            for arm in ARMS:
                row = done[task_id, arm]
                cost = sum(r["cost_usd"] for r in row["requests"])
                usd = f"${cost:.5f}" if row["complete"] and cost and not args.model.endswith("-free") else "unpriced/incomplete"
                print(f"  {arm} {'PASS' if row['solved'] else 'FAIL'} {row['seconds']}s {usd}", end="")
            print(flush=True)
    if args.update_benchmarks:
        subprocess.run([sys.executable, ROOT / "bench/update_benchmarks.py"], check=True)


if __name__ == "__main__":
    main()
