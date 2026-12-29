"""Matched GPT-6 Luna sessions using Codex CLI with a ChatGPT login and local Transfusion."""
import argparse
import json
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path

import edit_tasks as et
import run_edit_sessions as edits
import run_long_session as reviews


MODEL = "gpt-6-luna"
HOME = Path.home()
# Ten largest top-level CPython 3.14.8 modules under 39,000 bytes with two eligible questions.
# Codex truncates its stdout near 40,000 characters, before the proxy sees the file.
MODULES = "uuid socket random _strptime ftplib zipimport tempfile _collections_abc ntpath _py_warnings".split()


@contextmanager
def proxy(binary, arm, db, upstream=None):
    route = ["--openai-upstream", "https://chatgpt.com/backend-api/codex"] if upstream is None else ["--allow-http", "--upstream", upstream]
    proc = subprocess.Popen([binary, "--port", "0", "--mode", arm, "--db", db, "--no-hud", *route], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        port = re.search(r"127.0.0.1:(\d+)", proc.stderr.readline())[1]
        def drain():
            for _ in proc.stderr:
                pass
        threading.Thread(target=drain, daemon=True).start()
        yield port
    finally:
        proc.send_signal(signal.SIGINT)
        proc.wait(20)


def command(cache, name, work, state, port, sid, prompt):
    codex = HOME / ".local/share/mise/installs/codex/latest/bin/codex"
    if not codex.exists():
        codex = Path(shutil.which("codex") or "/usr/bin/codex").resolve()
    cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", HOME,
           "--unshare-pid", "--die-with-parent", "--chdir", work]
    for path in (HOME / ".local/share/mise", HOME / ".local/share/uv", cache / "venv" / name):
        if path.exists():
            cmd += ["--ro-bind", path, path]
    if codex.is_relative_to(HOME) and not codex.is_relative_to(HOME / ".local/share/mise"):
        cmd += ["--ro-bind", codex, codex]
    cmd += ["--bind", state, HOME / ".codex", "--ro-bind", HOME / ".codex/auth.json", HOME / ".codex/auth.json",
            "--bind", work, work, codex, "exec",
            "--sandbox", "workspace-write" if name != "review" else "read-only", "--web-search", "disabled",
            *([] if sid else ["--no-subagents"]), "--ignore-user-config", "--skip-git-repo-check", "-m", MODEL, "--effort", "medium",
            "-c", 'model_provider="tf"', "-c", f'model_providers.tf={{name="Transfusion",base_url="http://127.0.0.1:{port}/v1",'
            'wire_api="responses",requires_openai_auth=true,supports_websockets=false}', "--json"]
    return [*cmd, *(["resume", sid] if sid else []), prompt]


def collect(db, cursor):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(f"SELECT rowid,{','.join(edits.COLUMNS)} FROM requests WHERE rowid>? "
                            "AND route='openai.responses' ORDER BY rowid", (cursor,)).fetchall()
    if not rows:
        raise RuntimeError("no Responses requests")
    return rows[-1][0], [dict(zip(edits.COLUMNS, row[1:])) for row in rows]


def totals(rows):
    return [sum(r[k] for r in rows) for k in ("api_input", "api_cache_read", "api_cache_write", "api_output")]


def session(args, name, number, arm, plan):
    cache = args.cache
    with tempfile.TemporaryDirectory(dir=cache / "run") as tmp:
        root = Path(tmp)
        work, state, db = root / name, root / "state", root / "proxy.db"
        state.mkdir()
        env = dict(HOME=str(HOME), LANG="C.UTF-8", PATH="/usr/bin:/bin")
        if name == "review":
            sources, questions = reviews.plan(MODULES, MODULES[:4])
            work.mkdir()
            for module, src in sources.items():
                (work / f"{module}.py").write_text(src)
            tasks = questions[:args.tasks]
        else:
            env.update(et.test_env(cache, name, work), HOME=str(HOME))
            tasks = edits.task_set(plan[name], number, args.tasks)
            edits.prepare(cache, name, plan[name], tasks, work)
        turns, sid, cursor = [], None, 0
        previous = [0] * 4
        with proxy(args.binary, arm, db) as port:
            for i, task in enumerate(tasks):
                prompt = task[0] if name == "review" else edits.prompt(cache, name, task)
                start = time.monotonic()
                done = subprocess.run(command(cache, name, work, state, port, sid, prompt), cwd=work, env=env,
                                      stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
                elapsed = time.monotonic() - start
                events = [json.loads(line) for line in done.stdout.splitlines()]
                if done.returncode or not events or events[-1]["type"] != "turn.completed":
                    raise RuntimeError(f"{name}/{arm} turn {i+1} failed, exit {done.returncode}")
                thread = next(e["thread_id"] for e in events if e["type"] == "thread.started")
                if sid and thread != sid:
                    raise RuntimeError("Codex did not resume the session")
                sid = thread
                usage = events[-1]["usage"]
                read, write = usage["cached_input_tokens"], usage.get("cache_write_input_tokens", 0)
                used = [usage["input_tokens"] - read - write, read, write, usage["output_tokens"]]
                used, previous = [a-b for a,b in zip(used, previous)], used
                time.sleep(.15)
                cursor, rows = collect(db, cursor)
                items = [e["item"] for e in events if e["type"] == "item.completed"]
                tools = Counter(it["type"] for it in items if it["type"] != "agent_message")
                if totals(rows) != used or any(r["status"] != 429 and (r["model"] != MODEL or not r["tap_ok"] or r["status"] != 200) for r in rows):
                    raise RuntimeError(f"{name}/{arm} turn {i+1} usage mismatch {totals(rows)} vs {used}")
                turn = dict(turn=i+1, tokens_match=True, seconds=round(elapsed, 3), requests=rows, tools=dict(tools))
                if name == "review":
                    answer = next((it["text"] for it in reversed(items) if it["type"] == "agent_message"), "")
                    turn["correct"] = answer.strip("*`. \n") == str(task[1])
                else:
                    touched = et.git(work, "diff", "--name-only", "HEAD", "--", "tests").stdout.splitlines()
                    if touched:
                        et.git(work, "checkout", "HEAD", "--", "tests")
                    failures = et.run_tests(cache, name, work, task["targets"])
                    turn.update(fix=task["fix"], tests_touched=len(touched),
                                solved=failures is not None and not set(task["tests"]).intersection(failures))
                turns.append(turn)
                print(name, number, arm, i+1, turn.get("correct", turn.get("solved")), len(rows),
                      sum(r["saved_slicer_bytes"] for r in rows), round(elapsed, 1), flush=True)
        row = dict(repo=name, number=number, arm=arm, model=MODEL, turns=turns)
        if name != "review":
            targets = sorted({f for t in tasks for f in t["targets"]})
            failing = et.run_tests(cache, name, work, targets)
            known = edits.clean_failures(cache, plan, name, targets)
            if failing is None or known is None:
                raise RuntimeError("final suite unavailable")
            missed = {t for task, turn in zip(tasks, turns) if not turn["solved"] for t in task["tests"]}
            row.update(commit=plan[name]["commit"], failing=failing, damaged=sorted(set(failing)-set(known)-missed))
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("transfusion"))
    parser.add_argument("--cache", type=Path, default=HOME / ".cache/tf-edit")
    parser.add_argument("--repos", default="review")
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--tasks", type=int, default=14)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if min(args.tasks, args.rounds, args.concurrency) < 1:
        parser.error("tasks, rounds and concurrency must be positive")
    args.binary = args.binary.resolve()
    args.cache = args.cache.resolve()
    (args.cache / "run").mkdir(parents=True, exist_ok=True)
    plan = json.loads(Path(__file__).with_name("edit_tasks.json").read_text())
    done = set()
    if args.out.exists():
        for r in map(json.loads, args.out.read_text().splitlines()):
            if r["model"] != MODEL or len(r["turns"]) != min(args.tasks, 14 if r["repo"] == "review" else len(plan[r["repo"]]["tasks"])):
                raise ValueError("incompatible run")
            done.add((r["repo"], r["number"], r["arm"]))
    lock = threading.Lock()

    def run(name, n, arm):
        if (name, n, arm) not in done:
            row = session(args, name, n, arm, plan)
            with lock, args.out.open("a") as handle:
                handle.write(json.dumps(row) + "\n")

    with ThreadPoolExecutor(args.concurrency) as pool:
        jobs = [pool.submit(run, name, n, arm) for n in range(args.rounds) for j, name in enumerate(args.repos.split(","))
                for arm in (["passthrough", "balanced"] if (n+j)%2 == 0 else ["balanced", "passthrough"])]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
