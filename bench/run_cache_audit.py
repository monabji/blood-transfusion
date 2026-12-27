"""Offline prefix checks and opt-in server-side usage capture for 15 turns.

Run with --skip-live for deterministic checks only. CLI prompts are scripted,
but agent tool choices, provider routing and server-side cache eviction are not.
"""

import argparse
import csv
import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
TRAJECTORY = ROOT / "bench/fixtures/trajectory_15turn_anthropic.jsonl"
MODES = ("passthrough", "safe", "balanced", "aggressive")
DRIVERS = ("opencode-nvidia", "claude", "anthropic-http")
METRICS = "api_input api_cache_read api_cache_write api_output orig_est_tokens sent_est_tokens proxy_us ttft_ms total_ms saved_logs_bytes saved_dedup_bytes saved_junk_bytes saved_slicer_bytes saved_tools_bytes saved_system_bytes new_stripped_bytes replayed_stripped_bytes cost_usd".split()
FIELDS = [
    "driver",
    "mode",
    "turn",
    "requests",
    *METRICS,
    "tap_ok",
    "fail_open",
    "http_errors",
    "wall_ms",
]
LEAK = re.compile(
    rb"sk-ant-[A-Za-z0-9_-]{6,}"
    rb"|sk-proj-[A-Za-z0-9_-]{6,}"
    rb"|sk-live-[A-Za-z0-9_-]{6,}"
    rb"|sk-test-[A-Za-z0-9_-]{6,}"
    rb"|nvapi-[A-Za-z0-9_-]{6,}"
    rb"|ghp_[A-Za-z0-9_]{6,}"
    rb"|gho_[A-Za-z0-9_]{6,}"
    rb"|github_pat_[A-Za-z0-9_]{6,}"
    rb"|AKIA[0-9A-Z]{16}"
    rb"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|(?i:\bbearer[ \t]+(?!<)[A-Za-z0-9._~+/=-]{12,})"
    rb"""|(?i:\b(?:x-api-key|authorization)\\*["']?[ \t]*:[ \t]*\\*["']?(?!<redacted>|bearer\b\\*["',}\s]|basic\b\\*["',}\s]|<)[A-Za-z0-9._~+/=-]{10,})"""
    rb"""|(?i:\bauthorization\\*["']?[ \t]*:[ \t]*\\*["']?(?:bearer|basic)[ \t]+(?!<)[A-Za-z0-9._~+/=-]{12,})"""
)
NVIDIA = "nvidia/qwen/qwen4-35b-a3b"
CLAUDE = "claude-haiku-5-5"


def prefix_checks(binary, path, temp):
    checks = {}
    for mode in MODES:
        dest = temp / (mode + ".json")
        subprocess.run(
            [
                binary,
                "bench",
                "cache-check",
                "--trajectory",
                path,
                "--mode",
                mode,
                "--restart-turn",
                "8",
                "--out",
                dest,
            ],
            check=True,
        )
        data = json.loads(dest.read_bytes())
        if "naive_prefix_breaks" not in data:
            raise ValueError("cache-check did not report naive_prefix_breaks")
        checks[mode] = data
    return checks


def audit_db(path):
    """Check logical cells (including overflow pages) and raw database sidecars."""

    def check(data):
        if LEAK.search(data):
            raise RuntimeError(
                "Credential pattern in recorded SQLite data. Audit aborted."
            )

    for suffix in ("", "-wal", "-shm", "-journal"):
        part = Path(str(path) + suffix)
        if part.exists():
            with part.open("rb") as f:
                overlap = b""
                while chunk := f.read(1048576):
                    check(overlap + chunk)
                    overlap = chunk[-512:]
    if not path.exists():
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.text_factory = bytes
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            quoted = name.decode().replace('"', '""')
            for row in db.execute(f'SELECT * FROM "{quoted}"'):
                for v in row:
                    if isinstance(v, bytes):
                        check(v)


def read_turn(path, after, driver, mode, turn):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        cols = {row[1] for row in db.execute("PRAGMA table_info(requests)")}
        metric_exprs = [
            k if k in cols else f"0 AS {k}" for k in METRICS
        ]
        rows = db.execute(
            f"SELECT rowid AS seq, status,tap_ok,fail_open,{','.join(metric_exprs)} FROM requests WHERE rowid>? AND route IN ('anthropic.messages','openai.chat_completions','openai.responses') ORDER BY rowid",
            (after,),
        ).fetchall()
    if not rows:
        raise RuntimeError(f"No proxied model requests recorded for {mode} turn {turn}")
    totals = {k: sum(r[k] for r in rows) for k in METRICS}
    return rows[-1]["seq"], dict(
        driver=driver,
        mode=mode,
        turn=turn,
        requests=len(rows),
        **totals,
        tap_ok=min(r["tap_ok"] for r in rows),
        fail_open=sum(r["fail_open"] for r in rows),
        http_errors=sum(not 200 <= r["status"] < 300 for r in rows),
    )


def proxy_child():
    # Resolve the ephemeral loopback address injected by transfusion run.
    job = json.load(sys.stdin)
    base = os.environ["TRANSFUSION_PROXY_URL"]
    url = urlsplit(base)
    if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port:
        raise ValueError("expected a loopback proxy")
    driver = job["driver"]
    if driver == "anthropic-http":
        headers = {
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "x-api-key": os.environ["ANTHROPIC_API_KEY"],
        }
        with closing(
            http.client.HTTPConnection(url.hostname, url.port, timeout=180)
        ) as conn:
            conn.request(
                "POST",
                "/v1/messages",
                json.dumps(
                    job["body"], ensure_ascii=False, separators=(",", ":")
                ).encode(),
                headers,
            )
            response = conn.getresponse()
            response.read()
            if response.status != 200:
                raise RuntimeError(f"Messages HTTP {response.status}")
        return
    sid = job["session"]
    if driver == "opencode-nvidia":
        # The NVIDIA provider has its own baseURL and can ignore OPENAI_BASE_URL.
        os.environ["OPENCODE_CONFIG_CONTENT"] = json.dumps(
            {
                "provider": {"nvidia": {"options": {"baseURL": base + "/v1"}}},
                "permission": {
                    "edit": "deny",
                    "bash": "deny",
                    "external_directory": "deny",
                    "webfetch": "deny",
                    "websearch": "deny",
                },
            }
        )
        cmd = [
            "opencode",
            "run",
            "--standalone",
            "--archived",
            "--auto",
            "--format",
            "json",
            "--model",
            NVIDIA,
        ]
        if sid:
            cmd.extend(["--session", sid])
    else:
        cmd = [
            "claude",
            "-p",
            "--model",
            CLAUDE,
            "--resume" if job["turn"] > 1 else "--session-id",
            sid,
            "--tools",
            "Read",
            "--",
        ]
    os.execvp(cmd[0], cmd + [job["prompt"]])


def session_id(raw):
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        sid = (
            event.get("sessionID")
            or event.get("session_id")
            or (event.get("part") or {}).get("sessionID")
        )
        if isinstance(sid, str) and re.fullmatch(r"[A-Za-z0-9_-]+", sid):
            return sid
    raise RuntimeError("No OpenCode session ID in JSON events")


def action(row):
    messages = row["body"]["messages"]
    question = messages[-1]["content"][-1]["text"]
    if len(messages) == 1:
        return None, None, question
    call = messages[-2]["content"][0]
    result = messages[-1]["content"][0]["content"]
    return call, result, question


def local_file(workspace, name):
    path = (workspace / name).resolve()
    if not path.is_relative_to(workspace.resolve()):
        raise ValueError("invalid workspace path")
    return path


def prepare(workspace, rows):
    # Build only the synthetic project. Never copy a checkout's untracked files.
    workspace.mkdir()
    for row in rows:
        call, result, _ = action(row)
        if not call:
            continue
        if call["name"] == "Read":
            path = local_file(workspace, call["input"]["file_path"])
            if path.exists() or "offset" in call["input"]:
                continue
        else:
            path = workspace / f"command-{row['turn']}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(result)


def prompt_for(workspace, row, salt):
    call, result, question = action(row)
    instruction = "Inspect src/rates.py."
    if call:
        inputs = call["input"]
        if call["name"] == "Read":
            if "offset" not in inputs:
                local_file(workspace, inputs["file_path"]).write_text(result)
            instruction = "Use Read with " + json.dumps(inputs) + "."
        else:
            instruction = f"Read command-{row['turn']}.txt containing output of {inputs['command']}."
    return f"Workspace {salt}. Read only the specified local project files. {instruction} {question} Reply in one sentence."


def live_mode(binary, driver, mode, rows, base, root):
    workspace = root / mode
    shutil.copytree(base, workspace)
    salt = uuid.uuid4().hex
    (workspace / "SESSION_SALT").write_text(salt + "\n")
    db = root / (mode + ".db")
    cmd = [binary, "run", "--mode=" + mode, "--db", db, "--record", "--quiet"]
    if driver == "opencode-nvidia":
        cmd += ["--openai-upstream", "https://integrate.api.nvidia.com"]
    cmd += ["--", sys.executable, str(Path(__file__).resolve()), "--proxy-child"]
    sid = str(uuid.uuid4()) if driver == "claude" else ""
    results = []
    cursor = 0
    try:
        for row in rows:
            turn = row["turn"]
            job = dict(driver=driver, turn=turn, session=sid)
            if driver == "anthropic-http":
                # Salt before the first cache breakpoint, stable across all 15 turns.
                body = json.loads(json.dumps(row["body"]))
                body["tools"][0]["description"] = (
                    salt + "\n" + body["tools"][0]["description"]
                )
                job["body"] = body
            else:
                job["prompt"] = prompt_for(workspace, row, salt)
            started = time.monotonic()
            proc = subprocess.run(
                cmd,
                input=json.dumps(job).encode(),
                capture_output=True,
                cwd=workspace,
                check=False,
            )
            wall_ms = round((time.monotonic() - started) * 1000)
            if proc.returncode:
                raise RuntimeError(
                    f"{driver} failed for {mode} turn {turn}, exit {proc.returncode}. Agent output suppressed for privacy."
                )
            if driver == "opencode-nvidia" and turn == 1:
                sid = session_id(proc.stdout)
            cursor, record = read_turn(db, cursor, driver, mode, turn)
            record["wall_ms"] = wall_ms
            results.append(record)
    finally:
        audit_db(db)
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", type=Path, default=ROOT / "transfusion")
    p.add_argument("--trajectory", type=Path, default=TRAJECTORY)
    p.add_argument("--results-dir", type=Path, default=ROOT / "bench/results")
    p.add_argument("--skip-live", action="store_true")
    p.add_argument("--driver", choices=DRIVERS)
    p.add_argument("--include-aggressive", action="store_true",
                   help="Also run the opt-in aggressive mode on the live driver")
    args = p.parse_args()
    if not args.skip_live and not args.driver:
        p.error("select --skip-live or an explicit --driver")
    binary = args.binary.resolve()
    live_modes = () if args.skip_live else MODES if args.include_aggressive else MODES[:3]
    turns = []
    with tempfile.TemporaryDirectory(prefix="tf-audit-") as tmp:
        root = Path(tmp).resolve()
        checks = prefix_checks(binary, args.trajectory.resolve(), root)
        report = {
            "part_a": checks,
            "part_b": {
                "skipped": args.skip_live,
                "driver": args.driver,
                "skipped_live_modes": [m for m in MODES if m not in live_modes],
            },
        }
        if not args.skip_live:
            if args.driver == "anthropic-http" and not os.environ.get(
                "ANTHROPIC_API_KEY"
            ):
                p.error("ANTHROPIC_API_KEY must be set")
            rows = [json.loads(x) for x in args.trajectory.read_text().splitlines()]
            if [r["turn"] for r in rows] != list(range(1, 16)):
                p.error("expected 15 ordered turns")
            base = root / "project"
            prepare(base, rows)
            for mode in live_modes:
                captured = live_mode(binary, args.driver, mode, rows, base, root)
                turns.extend(captured)
                report["part_b"][mode] = {
                    "turns": captured,
                    "first_turn_cache_read": captured[0]["api_cache_read"],
                    "secret_leaks": 0,
                    "totals": {
                        k: sum(t[k] for t in captured)
                        for k in METRICS + ["requests", "fail_open", "http_errors", "wall_ms"]
                    },
                }
    args.results_dir.mkdir(parents=True, exist_ok=True)
    (args.results_dir / "bench2_cache_audit.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    with (args.results_dir / "bench2_cache_turns.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(turns)
    if any(
        x.get("prefix_breaks", 0) or x.get("ok") is False for x in checks.values()
    ) or any(t["http_errors"] or t["fail_open"] or not t["tap_ok"] for t in turns):
        raise SystemExit(1)


if __name__ == "__main__":
    if sys.argv[1:] == ["--proxy-child"]:
        proxy_child()
    else:
        main()
