"""Live one-turn startup experiment. Each pair consumes two model calls plus one unauthenticated HEAD."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from short_jobs import MODELS, _run_with_process_group, claude_env


def attempt(binary, model, work, db, index, warm):
    n = index + 7
    prompt = (f"What integer does Python print for print(sum(range({n})))? "
              "Return the integer alone without tools.")
    cmd = [str(binary), "run", "--quiet", "--db", str(db), "--mode=safe"]
    if warm:
        cmd.append("--warm-connection")
    if model == MODELS["luna"]:
        answer = db.with_suffix(".answer")
        cmd += ["--codex-chatgpt", "--", "codex", "exec", "--sandbox", "read-only",
                "--skip-git-repo-check", "--no-subagents", "--web-search", "disabled",
                "-m", model, "--effort", "medium", "--output-last-message", str(answer), prompt]
    else:
        cmd += ["--no-title", "--", "claude", "-p", "--model", model, "--no-session-persistence",
                "--output-format", "text", "--", prompt]
    start = time.monotonic()
    rc, out, _, timeout = _run_with_process_group(cmd, work, 45, claude_env(os.environ.copy(), "5m"))
    seconds = round(time.monotonic() - start, 3)
    if model == MODELS["luna"]:
        out = answer.read_text() if answer.exists() else ""
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("""
            SELECT model,status,tap_ok,stream,ttft_ms,total_ms,api_input,api_cache_read,
            api_cache_write,api_output,cost_usd,fail_open
            FROM requests WHERE route IN ('anthropic.messages','openai.responses') ORDER BY rowid""")]
    complete = bool(rows) and all(r["model"] == model and r["status"] == 200 and r["tap_ok"]
                                  and r["stream"] and r["ttft_ms"] and r["cost_usd"] for r in rows)
    return dict(model=model, profile="connection", task=f"sum-{n}", rep=0, quick=warm,
                seconds=seconds, rc=rc, timeout=timeout, complete=complete,
                solved=rc == 0 and out.strip() == str(sum(range(n))), requests=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pairs", type=int, default=4)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root, args.output.open("x") as f:
        work = Path(root) / "work"
        work.mkdir()
        for i in range(args.pairs):
            for warm in (bool(i % 2), not bool(i % 2)):
                row = attempt(args.binary.resolve(), MODELS[args.model], work, Path(root) / f"{i}-{warm}.db", i, warm)
                print(json.dumps(row), file=f, flush=True)
                print(i, warm, row["seconds"], row["solved"], [r["ttft_ms"] for r in row["requests"]], flush=True)
                if not row["complete"] or row["rc"]:
                    raise SystemExit("Incomplete attempt retained")
