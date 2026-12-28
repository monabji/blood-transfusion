"""Live OpenCode free routes. Treat missing proxy usage as incomplete, never estimate prices."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from run_agent_eval import get_task, materialize_task, _run_with_process_group, _run_verification_tests
from run_luna import proxy

MODELS = {"ember": "muse-ember-1.1-free", "flash": "deepseek-v4.1-flash-free"}
UPSTREAM = "https://opencode.ai/inference/openai"


def job(binary, model, task_id, quick):
    task = get_task(task_id)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "repo"
        materialize_task(task_id, work)
        db = Path(tmp) / "run.sqlite"
        with proxy(binary, "safe" if quick else "passthrough", db, UPSTREAM) as port:
            config = {"provider": {"opencode": {"options": {"baseURL": f"http://127.0.0.1:{port}/v1"}}}}
            env = dict(os.environ, OPENCODE_CONFIG_CONTENT=json.dumps(config))
            prompt = task.prompt
            if quick:
                prompt += "\nSkip narration. Report changes and test results in one sentence, plus any failures or limitations."
            cmd = ["opencode", "run", "--standalone", "--archived", "--format", "json", "--model",
                   "opencode/" + model, "--title", "Coding benchmark", prompt]
            start = time.monotonic()
            rc, _, _, timeout = _run_with_process_group(cmd, work, 75, env)
            seconds = round(time.monotonic() - start, 3)
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            requests = [dict(r) for r in conn.execute("""
                SELECT route,model,status,tap_ok,fail_open,api_input,api_cache_read,api_cache_write,
                api_output,stream,ttft_ms,total_ms FROM requests ORDER BY rowid""")]
        visible, hidden, tampered, *_ = _run_verification_tests(task, work)
        complete = bool(requests) and all(r["model"] == model and r["status"] == 200 and r["tap_ok"]
                                         and r["api_output"] > 0 for r in requests)
        return dict(profile="opencode", task=task_id, model=model, quick=quick, seconds=seconds, rc=rc,
                    timeout=timeout, solved=rc == 0 and visible and hidden and not tampered,
                    complete=complete, requests=requests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tasks", nargs="+", default=["py_01_rate_limiter", "js_01_event_emitter"])
    args = parser.parse_args()
    with args.output.open("x") as out:
        for i, task in enumerate(args.tasks):
            for quick in (bool(i % 2), not bool(i % 2)):
                row = job(args.binary.resolve(), MODELS[args.model], task, quick)
                print(json.dumps(row), file=out, flush=True)
                print(task, quick, row["solved"], row["complete"], len(row["requests"]), flush=True)
                if not row["complete"] or row["rc"]:
                    raise SystemExit("Incomplete attempt retained")
