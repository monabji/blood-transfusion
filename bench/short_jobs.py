"""Paired CLI jobs. Each invocation consumes live provider quota."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from run_agent_eval import (get_task, materialize_task, claude_env, _run_with_process_group,
                            _run_verification_tests)

BRIEF = "For this short task, batch independent checks. Read only the relevant ranges first, expanding as needed. Make the focused change and run the requested tests. Prefer concise test output with failures and exit status intact. Skip narration and briefly report the change and verification unless asked otherwise.\n\n"
MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-6", "luna": "gpt-6-luna"}
TASKS = ["py_01_rate_limiter", "js_01_event_emitter", "py_02_cron_parser", "js_02_query_string"]


def job(binary, model, task_id, quick, profile):
    task = get_task(task_id)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "repo"
        materialize_task(task_id, work)
        db = Path(tmp) / "run.sqlite"
        cmd = [str(binary), "run", "--quiet", "--db", str(db)]
        if quick:
            cmd += ["--mode=safe"]
            if profile == "local":
                cmd.append("--local-tools")
            if profile in ("full", "compact", "lean"):
                assert task.primary_source in task.prompt
                cmd += ["--context-file", task.primary_source]
                if model != MODELS["luna"]:
                    cmd.append("--stable-prompt")
                if profile == "lean":
                    cmd += ["--no-title", "--compact-reply"]
        else:
            cmd += ["--passthrough"]
        env = claude_env(os.environ.copy(), "5m")
        if model == MODELS["luna"]:
            cmd += ["--codex-chatgpt", "--", "codex", "exec", "--sandbox", "workspace-write",
                    "--web-search", "disabled", "--no-subagents",
                    *([] if profile in ("full", "compact", "lean") else ["--ignore-user-config"]),
                    "--skip-git-repo-check", "-m", model, "--effort", "medium", "--json"]
        else:
            cmd += ["--", "claude", "-p", "--model", model, "--permission-mode", "acceptEdits",
                    "--allowedTools", "Bash(python3 -m unittest:*)", "Bash(node --test:*)",
                    "--output-format", "json", "--no-session-persistence", "--"]
        prompt = task.prompt
        if quick and profile == "brief":
            prompt = BRIEF + prompt
        if quick and profile == "compact":
            prompt += "\nSkip narration. Report changes and test results in one sentence, plus any failures or limitations."
        cmd.append(prompt)
        start = time.monotonic()
        rc, out, err, timeout = _run_with_process_group(cmd, work, 120, env)
        seconds = round(time.monotonic() - start, 3)
        requests = []
        if db.exists():
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                requests = [dict(r) for r in conn.execute(
                    """SELECT model,status,tap_ok,fail_open,api_input,api_cache_read,api_cache_write,
                    api_output,cost_usd,prep_us,ttft_ms,stream,total_ms,proxy_us,store_wait_us,orig_est_tokens,sent_est_tokens
                    FROM requests WHERE route IN ('anthropic.messages','openai.responses') ORDER BY rowid""")]
        visible, hidden, tampered, *_ = _run_verification_tests(task, work)
        complete = bool(requests) and all(
            r["model"] == model and r["status"] == 200 and r["tap_ok"] and r["cost_usd"] > 0
            for r in requests)
        return dict(profile=profile, task=task_id, model=model, quick=quick, seconds=seconds, rc=rc, timeout=timeout,
                    solved=rc == 0 and visible and hidden and not tampered, complete=complete,
                    context_skipped="context unavailable" in err or "declined context" in err, requests=requests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--profile", choices=["brief", "local", "safe", "full", "compact", "lean"], default="brief")
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--start-pair", type=int, default=1, help="1-based index, retains original order")
    parser.add_argument("--end-pair", type=int, help="inclusive last pair for budgeted runs")
    args = parser.parse_args()
    if args.extended:
        TASKS += ["py_03_lru_ttl_cache", "js_03_retry_backoff", "py_04_csv_dialect", "js_04_glob_matcher"]
    if args.end_pair is not None and not args.start_pair <= args.end_pair <= len(TASKS):
        parser.error("end pair outside task range")
    if not 1 <= args.start_pair <= len(TASKS):
        parser.error("start pair outside task range")
    if args.profile == "lean" and (args.model == "luna" or os.getenv("CLAUDE_CODE_DISABLE_TERMINAL_TITLE")):
        parser.error("lean compares Claude print jobs with automatic titles initially unset")
    if args.model == "luna" and args.profile == "local":
        parser.error("Local tools requires Claude")
    with args.output.open("x") as f:
        for rep in range(args.rounds):
            for index, task in enumerate(TASKS):
                if index + 1 < args.start_pair or (args.end_pair is not None and index + 1 > args.end_pair):
                    continue
                first = bool((index + rep) % 2)
                for quick in (first, not first):
                    row = job(args.binary.resolve(), MODELS[args.model], task, quick, args.profile)
                    print(json.dumps(dict(row, rep=rep)), file=f, flush=True)
                    print(task, quick, row["seconds"], row["solved"], row["complete"],
                          [(r["model"], r["status"]) for r in row["requests"][:1]], flush=True)
                    if not row["complete"] or row["rc"]:
                        raise SystemExit("Incomplete run retained. Stopping this model.")
