"""Paired live Claude Code build diagnosis. Uses provider quota, stores only metrics."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from run_agent_eval import claude_env, _run_with_process_group

LOG = Path(__file__).with_name("fixtures").joinpath("native-build.log.txt").read_text()
PROMPT = ("Use Bash to run exactly `cat build.log` once. Diagnose the failed build from that output. "
          "Give both the compiler error and warning as filename:line:column and offending identifier. "
          "Return only those two lines. Do not modify files.")


def run(binary, model, quick, rep):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        db = work / "run.sqlite"
        (work / "build.log").write_text(LOG)
        cmd = [str(binary), "run", "--quiet", "--db", str(db),
               "--mode=safe" if quick else "--passthrough", "--", "claude", "-p", "--model", model,
               "--allowedTools", "Bash(cat build.log)", "--output-format", "json",
               "--no-session-persistence", "--", PROMPT]
        start = time.monotonic()
        rc, out, _, timeout = _run_with_process_group(cmd, work, 90, claude_env(os.environ.copy(), "5m"))
        seconds = round(time.monotonic() - start, 3)
        result = json.loads(out).get("result", "") if not rc else ""
        solved = not rc and all(any(loc in line and name in line for line in result.splitlines())
                                for loc, name in (("module_80.cpp:1:15", "unused"), ("zbad.cpp:1:18", "nope")))
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            requests = [dict(r) for r in conn.execute("""
                SELECT model,status,tap_ok,fail_open,api_input,api_cache_read,api_cache_write,
                api_output,cost_usd,stream,ttft_ms,total_ms,saved_logs_bytes
                FROM requests WHERE route='anthropic.messages' ORDER BY rowid""")]
        complete = bool(requests) and all(r["status"] == 200 and r["tap_ok"] and r["cost_usd"] > 0
                                         and r["model"] == model for r in requests)
        return dict(profile="build", rep=rep, model=model, task="diagnose", quick=quick, seconds=seconds,
                    solved=solved, complete=complete, rc=rc, timeout=timeout, requests=requests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("--rounds", type=int, default=4)
    args = parser.parse_args()
    with args.output.open("x") as f:
        for rep in range(args.rounds):
            for quick in (bool(rep % 2), not bool(rep % 2)):
                row = run(args.binary.resolve(), args.model, quick, rep)
                print(json.dumps(row), file=f, flush=True)
                print(rep, quick, row["solved"], sum(r["saved_logs_bytes"] for r in row["requests"]), flush=True)
                if not row["complete"] or row["rc"]:
                    raise SystemExit("Incomplete attempt retained")
