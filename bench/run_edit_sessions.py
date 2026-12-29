"""Live paired editing sessions on other people's repositories.

Every session is one Claude Code conversation in one checkout. Turn by turn it is given the failing tests of a
real bug (see edit_tasks.py) and has to find and fix it. After each turn those tests run outside the agent, and
at the end every test file of the session runs once more to catch damage done along the way.

Both arms use the same proxy binary, one process per session. `passthrough` changes nothing, so the arms differ
only in compression. Sessions come in pairs with the same repository and bugs, and the order alternates.

The agent runs in a sandbox: it can write only its checkout and Claude Code's own state, and it cannot see the
repository's history, the clones or package caches, where the fixes are. MCP servers are off in both arms.

Usage is what the API reported, read from the proxy's database for every request, and must match Claude Code's
own token totals. Only numbers and tool names are stored, never prompts, code or answers. A finished session is
appended to --out at once, so an interrupted run continues where it stopped.

    python3 bench/run_edit_sessions.py --binary ./transfusion --out bench/results/edits-haiku.jsonl
"""

import argparse
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edit_tasks as et  # noqa: E402
import run_cache_audit as audit  # noqa: E402
from benchmark_controls import add_cache_ttl  # noqa: E402

COLUMNS = ("model", "status", "req_bytes", "api_input", "api_cache_read", "api_cache_write", "api_output", "cost_usd", "prep_us",
           "store_wait_us", "proxy_us", "ttft_ms", "total_ms", "fail_open", "tap_ok", "orig_est_tokens", "sent_est_tokens",
           "saved_logs_bytes", "saved_dedup_bytes", "saved_junk_bytes", "saved_slicer_bytes")
LIMIT = re.compile(r"usage limit|limit reached|hit your .{0,20}limit|rate.?limit|overloaded", re.I)
stop = threading.Event()


class Stopped(RuntimeError):
    """The subscription ran out, so nothing about this session may be counted."""


def task_set(repo, number, count):
    """Consecutive windows over the task list, so later rounds bring other bugs as far as there are any."""
    tasks = repo["tasks"]
    start = number * count % max(1, len(tasks))
    return [tasks[(start + i) % len(tasks)] for i in range(min(count, len(tasks)))]


def prepare(cache, name, repo, tasks, work):
    et.checkout(cache / name, repo["commit"], work)
    for task in sorted(tasks, key=lambda t: repo["tasks"].index(t)):
        if not et.apply(work, et.source_patch(cache / name, task["fix"], task["source"]), True):
            raise RuntimeError(f"{name}: {task['fix'][:9]} no longer undoes")
    et.git(work, "add", "-A")
    et.git(work, "-c", "user.name=bench", "-c", "user.email=bench@localhost", "commit", "-qm", "Start")


def agent_sandbox(cache, name, work):
    home = Path.home()
    cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", home]
    for path in (home / ".local/share/mise", home / ".local/share/uv", cache / "venv" / name):
        cmd += ["--ro-bind", path, path]
    for path in (home / ".claude", home / ".claude.json", work):
        cmd += ["--bind", path, path]
    return [*cmd, "--unshare-pid", "--die-with-parent", "--chdir", work]


def agent_env(cache, name, work, port, ttl):
    env = {k: v for k, v in audit.clean_env(ttl).items() if k in ("USER", "LOGNAME", "SHELL", "TERM") or k.startswith("CLAUDE_CODE_")}
    tests = et.test_env(cache, name, work)
    env |= {k: tests[k] for k in ("PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "LANG", "PATH")}
    return env | dict(HOME=str(Path.home()), ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}", ENABLE_TOOL_SEARCH="true",
                      DISABLE_AUTOUPDATER="1")


def prompt(cache, name, task):
    python = cache / "venv" / name / "bin/python"
    command = " ".join([str(python), *et.test_command(name, task["targets"])[1:]])
    listed = "\n".join(f"- {t}" for t in task["tests"])
    return (f"These tests fail because of a bug in `{et.REPOS[name]['src']}`:\n\n{listed}\n\nFind the bug in the source and fix it. "
            f"Do not change any test. You can run them with:\n\n{command}\n\nReply with one sentence when you are done.")


def claude_binary():
    done = subprocess.run(["mise", "which", "claude"], capture_output=True, text=True)
    return done.stdout.strip() or os.path.realpath(shutil.which("claude"))


def start_proxy(binary, arm, db):
    proc = subprocess.Popen([binary, "--port", "0", "--mode", arm, "--db", db, "--no-hud"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)
    port = int(re.search(r"listening on http://127\.0\.0\.1:(\d+)", proc.stderr.readline())[1])
    threading.Thread(target=lambda: [None for _ in proc.stderr], daemon=True).start()
    return proc, port


def rows_after(db, cursor):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(f"SELECT rowid, {', '.join(COLUMNS)} FROM requests WHERE rowid > ? AND route = 'anthropic.messages' ORDER BY rowid",
                            (cursor,)).fetchall()
    return (rows[-1][0] if rows else cursor), [dict(zip(COLUMNS, r[1:])) for r in rows]


def parse(raw):
    """Tool calls by name, reads by kind, and Claude Code's running totals."""
    tools, result, calls = Counter(), None, {}
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            result = event
        if event.get("type") == "assistant":
            for block in event["message"].get("content", []):
                if block.get("type") == "tool_use":
                    calls[block["id"]] = block
    for block in calls.values():
        tools[block["name"]] += 1
        if block["name"] == "Read":
            ranged = "offset" in block["input"] or "limit" in block["input"]
            tools["Read:part" if ranged else "Read:whole"] += 1
    if result is None:
        raise RuntimeError("no result")
    usage = result.get("modelUsage", {}).values()
    totals = [sum(u[k] for u in usage) for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens")]
    return dict(tools), totals, result


def session(args, cache, plan, name, number, arm):
    repo = plan[name]
    tasks = task_set(repo, number, args.tasks)
    root = cache / "run" / uuid.uuid4().hex[:12]
    work, db = root / name, root / "proxy.db"
    root.mkdir(parents=True)
    prepare(cache, name, repo, tasks, work)
    label = f"{name}{number}/{arm}"
    proxy, port = start_proxy(args.binary, arm, db)
    turns, cursor, totals, sid = [], 0, [0, 0, 0, 0], str(uuid.uuid4())
    claude = claude_binary()
    try:
        for i, task in enumerate(tasks):
            if stop.is_set():
                raise Stopped(label)
            cmd = [*agent_sandbox(cache, name, work), claude, "-p", "--model", args.model, "--output-format", "stream-json", "--verbose",
                   "--strict-mcp-config", "--dangerously-skip-permissions", "--max-turns", str(args.max_turns),
                   "--resume" if i else "--session-id", sid, "--", prompt(cache, name, task)]
            started = time.monotonic()
            done = subprocess.run([str(c) for c in cmd], cwd=work, env=agent_env(cache, name, work, port, args.cache_ttl),
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=1800)
            seconds = time.monotonic() - started
            try:
                tools, now, result = parse(done.stdout)
            except RuntimeError:
                now, result = None, {}
            capped = result.get("subtype") == "error_max_turns"
            if now is None or (result.get("is_error") and not capped):
                text = str(result.get("result", "")) + done.stderr[-2000:]
                if args.debug:
                    print(text[-1500:], file=sys.stderr)
                raise Stopped(label) if LIMIT.search(text) else RuntimeError(f"{label}: turn {i + 1} exit {done.returncode}")
            time.sleep(0.3)  # The last request is recorded just after its stream ends.
            cursor, requests = rows_after(db, cursor)
            if any(not 200 <= r["status"] < 300 for r in requests) and args.debug:
                print(label, Counter(r["status"] for r in requests), file=sys.stderr)
            good = [r for r in requests if 200 <= r["status"] < 300]
            seen = [sum(r[k] for r in good) for k in ("api_input", "api_cache_read", "api_cache_write", "api_output")]
            spent, totals = [a - b for a, b in zip(now, totals)], now
            touched = et.git(work, "diff", "--name-only", "HEAD", "--", *task["targets"] if not et.REPOS[name].get("runner") else ["tests"]).stdout.split()
            if touched:
                et.git(work, "checkout", "HEAD", "--", *touched)
            failing = et.run_tests(cache, name, work, task["targets"])
            solved = failing is not None and not set(task["tests"]) & set(failing)
            turns.append(dict(fix=task["fix"], solved=solved, capped=capped, tests_touched=len(touched), seconds=round(seconds, 1), tools=tools,
                              tokens_match=seen == spent, unrecorded=[a - b for a, b in zip(spent, seen)], requests=requests))
            peak = max(r["api_input"] + r["api_cache_read"] + r["api_cache_write"] for r in good)
            print(f"{label} {i + 1}/{len(tasks)} {'ok' if solved else 'NO'} requests={len(good)} peak={peak} "
                  f"usd={sum(r['cost_usd'] for r in good):.4f} {seconds:.0f}s match={seen == spent}", flush=True)
        everything = sorted({t for task in tasks for t in task["targets"]})
        failing = et.run_tests(cache, name, work, everything)
        return dict(repo=name, number=number, arm=arm, model=args.model, cache_ttl=args.cache_ttl, commit=repo["commit"], turns=turns,
                    failing=failing, targets=everything)
    finally:
        proxy.send_signal(signal.SIGINT)
        proxy.wait(20)
        audit.audit_db(db)
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(Path.home() / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(work)), ignore_errors=True)


def clean_failures(cache, plan, name, targets):
    """What fails in these files with every fix in place."""
    work = cache / "run" / uuid.uuid4().hex[:12] / name
    et.checkout(cache / name, plan[name]["commit"], work)
    try:
        return et.run_tests(cache, name, work, targets)
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def prime(args, cache, name):
    """One throwaway request, so no arm pays for writing the prompt start that all sessions share."""
    work = cache / "run" / uuid.uuid4().hex[:12] / "prime"
    work.mkdir(parents=True)
    proxy, port = start_proxy(args.binary, "passthrough", work.parent / "proxy.db")
    try:
        subprocess.run([str(c) for c in [*agent_sandbox(cache, name, work), claude_binary(), "-p", "--model", args.model, "--strict-mcp-config",
                                         "--dangerously-skip-permissions", "--no-session-persistence", "--", "Reply with ok."]],
                       cwd=work, env=agent_env(cache, name, work, port, args.cache_ttl), stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    finally:
        proxy.send_signal(signal.SIGINT)
        proxy.wait(20)
        shutil.rmtree(work.parent, ignore_errors=True)


def pair(args, cache, plan, name, number, done, lock):
    arms = args.arms.split(",")
    for arm in arms if (number + sorted(plan).index(name)) % 2 == 0 else arms[::-1]:
        if (name, number, arm) in done or stop.is_set():
            continue
        try:
            out = session(args, cache, plan, name, number, arm)
        except Stopped as exc:
            stop.set()
            print(f"stopped at the usage limit: {exc}", flush=True)
            return
        except (RuntimeError, subprocess.SubprocessError) as exc:
            print(f"failed, not counted: {str(exc)[:300]}", flush=True)
            return
        known = clean_failures(cache, plan, name, out["targets"]) or []
        unsolved = {t for task, turn in zip(task_set(plan[name], number, args.tasks), out["turns"]) if not turn["solved"] for t in task["tests"]}
        out["damaged"] = None if out["failing"] is None else sorted(set(out["failing"]) - set(known) - unsolved)
        with lock, args.out.open("a") as handle:
            handle.write(json.dumps(out) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_cache_ttl(parser)
    parser.add_argument("--binary", type=Path, default=Path("transfusion"))
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache/tf-edit")
    parser.add_argument("--plan", type=Path, default=Path(__file__).with_name("edit_tasks.json"))
    parser.add_argument("--model", default=audit.CLAUDE)
    parser.add_argument("--arms", default="passthrough,balanced")
    parser.add_argument("--repos", default="", help="Default: every repository in the plan")
    parser.add_argument("--rounds", type=int, default=2, help="Session pairs per repository")
    parser.add_argument("--first-round", type=int, default=0)
    parser.add_argument("--tasks", type=int, default=8, help="Bugs per session")
    parser.add_argument("--max-turns", type=int, default=60, help="Requests allowed per bug")
    parser.add_argument("--concurrency", type=int, default=3, help="Pairs at a time")
    parser.add_argument("--debug", action="store_true", help="Print Claude Code's error text")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    cache = args.cache.resolve()
    plan = json.loads(args.plan.read_text())
    names = args.repos.split(",") if args.repos else sorted(plan)
    done = set()
    if args.out.exists():
        done = {(r["repo"], r["number"], r["arm"]) for r in map(json.loads, args.out.read_text().splitlines())}
    lock = threading.Lock()
    prime(args, cache, names[0])
    with ThreadPoolExecutor(args.concurrency) as pool:
        for job in [pool.submit(pair, args, cache, plan, n, r, done, lock) for r in range(args.first_round, args.rounds) for n in names]:
            job.result()
    raise SystemExit(3 if stop.is_set() else 0)


if __name__ == "__main__":
    main()
