#!/usr/bin/env python3
"""A/B coding-agent evaluation runner for TRANSFUSION (Phase 5 Benchmark 3).

Wraps `opencode-nvidia` or `claude` via `./transfusion run`, interleaves modes
per task to minimize temporal bias, retries ONLY transient transport errors,
extracts honest provider-billed telemetry from the ephemeral SQLite DB, parses
edit-tool error telemetry from JSON/JSONL event streams, deletes temp DBs and
workspaces, and aggregates JSONL results into JSON and CSV reports.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import os
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.tasks.catalog import TASKS, TaskSpec, get_task, inject_hidden_tests, materialize_task

DEFAULT_MODELS = {
    "opencode-nvidia": "nvidia/qwen/qwen4-35b-a3b",
    "claude": "claude-haiku-5-5",
}

EDIT_TOOL_NAMES = {
    "edit",
    "write",
    "patch",
    "apply_patch",
    "str_replace",
    "str_replace_editor",
    "multiedit",
    "edit_file",
    "write_file",
}

_TRANSIENT_HINTS = (
    "429",
    "rate limit",
    "too many requests",
    "500",
    "502",
    "503",
    "504",
    "overloaded",
    "service unavailable",
    "gateway timeout",
    "econnreset",
    "econnrefused",
    "etimedout",
    "connection reset",
    "connection refused",
    "socket hang up",
    "network error",
    "fetch failed",
    "tls handshake",
)

_OPENCODE_WRAPPER = (
    'OPENCODE_CONFIG_CONTENT="{\\"provider\\":{\\"nvidia\\":{\\"options\\":{\\"baseURL\\":\\"${TRANSFUSION_PROXY_URL}/v1\\"}}}}" '
    'exec opencode run --standalone --archived --auto --format json --model "$1" "$2"'
)


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    idx = (pct / 100.0) * (len(s) - 1)
    lo = int(idx)
    hi = min(len(s) - 1, lo + 1)
    frac = idx - lo
    return float(s[lo] * (1.0 - frac) + s[hi] * frac)


def _interleaved_modes(task_idx: int, modes: List[str]) -> List[str]:
    if len(modes) == 3 and set(modes) == {"passthrough", "safe", "balanced"}:
        rem = task_idx % 3
        if rem == 0:
            return ["passthrough", "safe", "balanced"]
        if rem == 1:
            return ["safe", "balanced", "passthrough"]
        return ["balanced", "passthrough", "safe"]
    shift = task_idx % len(modes)
    return modes[shift:] + modes[:shift]


def _build_agent_cmd(
    transfusion_bin: str,
    driver: str,
    model: str,
    mode: str,
    db_path: Path,
    prompt: str,
) -> List[str]:
    base = [transfusion_bin, "run", f"--mode={mode}", "--db", str(db_path), "--quiet"]
    if driver == "opencode-nvidia":
        return base + [
            "--openai-upstream",
            "https://integrate.api.nvidia.com",
            "--",
            "sh",
            "-c",
            _OPENCODE_WRAPPER,
            "opencode-wrapper",
            model,
            prompt,
        ]
    if driver == "claude":
        return base + [
            "--",
            "claude",
            "-p",
            "--model",
            model,
            "--dangerously-skip-permissions",
            "--output-format",
            "json",
            "--no-session-persistence",
            prompt,
        ]
    raise ValueError(f"Unsupported driver: {driver}")


def _is_edit_tool_name(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    norm = name.strip().lower()
    if norm in EDIT_TOOL_NAMES:
        return True
    base = norm.split(":")[-1].split(".")[-1].split("/")[-1]
    return base in EDIT_TOOL_NAMES


def _result_looks_failed(obj: Dict[str, Any]) -> bool:
    if obj.get("is_error") is True or obj.get("isError") is True:
        return True
    status = obj.get("status")
    if isinstance(status, str) and status.lower() in ("error", "failed", "failure"):
        return True
    err = obj.get("error")
    if err not in (None, False, "", {}, []):
        return True
    state = obj.get("state")
    if isinstance(state, dict):
        s_status = state.get("status")
        if isinstance(s_status, str) and s_status.lower() in ("error", "failed", "failure"):
            return True
        if state.get("error") not in (None, False, "", {}, []):
            return True
        meta = state.get("metadata")
        if isinstance(meta, dict):
            code = meta.get("exit")
            if code is None:
                code = meta.get("exitCode")
            if isinstance(code, int) and code != 0:
                return True
    for key in ("exit_code", "exitCode"):
        val = obj.get(key)
        if isinstance(val, int) and val != 0:
            return True
    return False


def parse_edit_telemetry(stdout_text: str) -> Tuple[int, int]:
    """Extract (edit_calls, failed_edit_calls) from Claude JSON or OpenCode JSONL output."""
    events: List[Any] = []
    stripped = stdout_text.strip()
    if not stripped:
        return 0, 0
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, list):
            events.extend(parsed)
        else:
            events.append(parsed)
    except json.JSONDecodeError:
        for line in stripped.splitlines():
            line = line.strip()
            if not line or not line.startswith(("{", "[")):
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    id_to_tool: Dict[str, str] = {}
    seen_call_ids: Set[str] = set()
    failed_call_ids: Set[str] = set()
    anon_calls = 0
    anon_failed = 0

    def walk(node: Any) -> None:
        nonlocal anon_calls, anon_failed
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return

        ntype = str(node.get("type", "")).lower()
        part = node.get("part") if isinstance(node.get("part"), dict) else None

        # OpenCode style: {"type":"tool_use","part":{"tool":"edit","callID":"...","state":{...}}}
        if part is not None and _is_edit_tool_name(part.get("tool") or part.get("name")):
            cid = str(part.get("callID") or part.get("id") or "")
            if cid:
                id_to_tool[cid] = str(part.get("tool") or part.get("name"))
                seen_call_ids.add(cid)
                if _result_looks_failed(part):
                    failed_call_ids.add(cid)
            else:
                anon_calls += 1
                if _result_looks_failed(part):
                    anon_failed += 1
            return

        # Claude / Anthropic style tool_use
        if ntype in ("tool_use", "tool_call", "function_call") and _is_edit_tool_name(node.get("name") or node.get("tool")):
            cid = str(node.get("id") or node.get("call_id") or node.get("tool_use_id") or "")
            if cid:
                id_to_tool[cid] = str(node.get("name") or node.get("tool"))
                seen_call_ids.add(cid)
                if _result_looks_failed(node):
                    failed_call_ids.add(cid)
            else:
                anon_calls += 1
                if _result_looks_failed(node):
                    anon_failed += 1
            return

        # Tool result referencing an earlier edit call ID
        if ntype in ("tool_result", "function_call_output"):
            cid = str(node.get("tool_use_id") or node.get("call_id") or node.get("id") or "")
            if cid and cid in id_to_tool and _result_looks_failed(node):
                failed_call_ids.add(cid)
            elif not cid and _is_edit_tool_name(node.get("name") or node.get("tool")) and _result_looks_failed(node):
                anon_failed += 1
            return

        # Generic dict with explicit tool field (avoid double-counting wrapper dicts)
        if "tool" in node and _is_edit_tool_name(node.get("tool")) and "part" not in node:
            cid = str(node.get("callID") or node.get("call_id") or node.get("id") or "")
            if cid:
                id_to_tool[cid] = str(node.get("tool"))
                seen_call_ids.add(cid)
                if _result_looks_failed(node):
                    failed_call_ids.add(cid)
            else:
                anon_calls += 1
                if _result_looks_failed(node):
                    anon_failed += 1
            return

        for v in node.values():
            walk(v)

    for ev in events:
        walk(ev)

    return len(seen_call_ids) + anon_calls, len(failed_call_ids) + anon_failed


def extract_db_telemetry(db_path: Path) -> Tuple[Dict[str, Any], bool]:
    """Read metrics from `requests` table. Returns (metrics_dict, saw_transient_http)."""
    empty: Dict[str, Any] = {
        "turns": 0,
        "api_input": 0,
        "api_cache_read": 0,
        "api_cache_write": 0,
        "api_output": 0,
        "orig_est_tokens": 0,
        "sent_est_tokens": 0,
        "new_stripped_bytes": 0,
        "replayed_stripped_bytes": 0,
        "saved_logs_bytes": 0,
        "saved_dedup_bytes": 0,
        "saved_junk_bytes": 0,
        "saved_slicer_bytes": 0,
        "saved_tools_bytes": 0,
        "proxy_p50_us": 0.0,
        "proxy_p95_us": 0.0,
        "ttft_median_ms": 0.0,
        "actual_billed_usd": 0.0,
        "equiv_sonnet4_usd": 0.0,
        "equiv_gpt41_usd": 0.0,
        "fail_open_count": 0,
        "tap_ok_count": 0,
    }
    if not db_path.exists():
        return empty, False

    saw_transient_http = False
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        err_row = cur.execute(
            """
            SELECT COUNT(*) AS n
            FROM requests
            WHERE (status = 429 OR (status >= 500 AND status <= 599))
              AND route != 'anthropic.count_tokens'
              AND route != 'passthrough'
            """
        ).fetchone()
        if err_row and int(err_row["n"] or 0) > 0:
            saw_transient_http = True

        rows = cur.execute(
            """
            SELECT
                api_input, api_cache_read, api_cache_write, api_output,
                orig_est_tokens, sent_est_tokens,
                new_stripped_bytes, replayed_stripped_bytes,
                saved_logs_bytes, saved_dedup_bytes, saved_junk_bytes,
                saved_slicer_bytes, saved_tools_bytes,
                proxy_us, ttft_ms, cost_usd, fail_open, tap_ok
            FROM requests
            WHERE status >= 200 AND status < 300
              AND route != 'anthropic.count_tokens'
              AND route != 'passthrough'
            """
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return empty, saw_transient_http

    proxy_us = [float(r["proxy_us"] or 0) for r in rows]
    ttft_ms = [float(r["ttft_ms"] or 0) for r in rows if (r["ttft_ms"] or 0) > 0]
    api_input = sum(int(r["api_input"] or 0) for r in rows)
    api_cache_read = sum(int(r["api_cache_read"] or 0) for r in rows)
    api_cache_write = sum(int(r["api_cache_write"] or 0) for r in rows)
    api_output = sum(int(r["api_output"] or 0) for r in rows)

    equiv_sonnet4 = (
        api_input * 3.0
        + api_cache_read * 0.30
        + api_cache_write * 3.75
        + api_output * 15.0
    ) / 1_000_000.0
    equiv_gpt41 = (
        api_input * 2.0
        + api_cache_read * 0.50
        + api_output * 8.0
    ) / 1_000_000.0

    metrics = {
        "turns": len(rows),
        "api_input": api_input,
        "api_cache_read": api_cache_read,
        "api_cache_write": api_cache_write,
        "api_output": api_output,
        "orig_est_tokens": sum(int(r["orig_est_tokens"] or 0) for r in rows),
        "sent_est_tokens": sum(int(r["sent_est_tokens"] or 0) for r in rows),
        "new_stripped_bytes": sum(int(r["new_stripped_bytes"] or 0) for r in rows),
        "replayed_stripped_bytes": sum(int(r["replayed_stripped_bytes"] or 0) for r in rows),
        "saved_logs_bytes": sum(int(r["saved_logs_bytes"] or 0) for r in rows),
        "saved_dedup_bytes": sum(int(r["saved_dedup_bytes"] or 0) for r in rows),
        "saved_junk_bytes": sum(int(r["saved_junk_bytes"] or 0) for r in rows),
        "saved_slicer_bytes": sum(int(r["saved_slicer_bytes"] or 0) for r in rows),
        "saved_tools_bytes": sum(int(r["saved_tools_bytes"] or 0) for r in rows),
        "proxy_p50_us": round(_percentile(proxy_us, 50.0), 2),
        "proxy_p95_us": round(_percentile(proxy_us, 95.0), 2),
        "ttft_median_ms": round(float(statistics.median(ttft_ms)), 2) if ttft_ms else 0.0,
        "actual_billed_usd": round(sum(float(r["cost_usd"] or 0.0) for r in rows), 8),
        "equiv_sonnet4_usd": round(equiv_sonnet4, 8),
        "equiv_gpt41_usd": round(equiv_gpt41, 8),
        "fail_open_count": sum(int(r["fail_open"] or 0) for r in rows),
        "tap_ok_count": sum(int(r["tap_ok"] or 0) for r in rows),
    }
    return metrics, saw_transient_http


def _detect_transport_error(
    returncode: int,
    turns: int,
    saw_transient_http: bool,
    stderr_text: str,
    timed_out: bool,
) -> Tuple[bool, str]:
    if timed_out:
        return False, "timeout"
    if saw_transient_http and (returncode != 0 or turns == 0):
        return True, "transient_http"
    low = stderr_text.lower()
    if turns == 0:
        for hint in _TRANSIENT_HINTS:
            if hint in low:
                return True, f"transport:{hint.replace(' ', '_')}"
        if returncode != 0:
            return True, f"startup_exit_{returncode}"
        return True, "zero_turns"
    if returncode != 0:
        for hint in _TRANSIENT_HINTS:
            if hint in low:
                return True, f"transient:{hint.replace(' ', '_')}"
    return False, ""


def _run_verification_tests(task: TaskSpec, workspace: Path) -> Tuple[bool, bool]:
    """Inject hidden tests AFTER agent finishes and run both visible and hidden suites."""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    vis = subprocess.run(
        list(task.test_cmd),
        cwd=str(workspace),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    inject_hidden_tests(task.task_id, workspace)
    if task.language == "python":
        hcmd = ["python3", "-m", "unittest", "discover", "-s", "tests", "-p", "test_hidden*.py", "-v"]
    else:
        hcmd = ["node", "--test", "--test-reporter=spec", "test/hidden.test.js"]
    hid = subprocess.run(
        hcmd,
        cwd=str(workspace),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return vis.returncode == 0, hid.returncode == 0


def _cleanup_db(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


def run_single(
    task: TaskSpec,
    mode: str,
    driver: str,
    model: str,
    transfusion_bin: str,
    timeout_s: int,
) -> Dict[str, Any]:
    max_attempts = 3  # 1 initial + up to 2 transient-transport retries
    last_record: Dict[str, Any] = {}

    for attempt in range(1, max_attempts + 1):
        tmp_root = Path(tempfile.mkdtemp(prefix=f"tf_agent_{task.task_id}_{mode}_"))
        workspace = tmp_root / "repo"
        db_path = tmp_root / "eval.sqlite"
        try:
            materialize_task(task.task_id, workspace)
            subprocess.run(["git", "init", "-q"], cwd=str(workspace), check=False, capture_output=True)
            subprocess.run(["git", "add", "-A"], cwd=str(workspace), check=False, capture_output=True)
            subprocess.run(
                [
                    "git", "-c", "user.name=eval", "-c", "user.email=eval@example.invalid",
                    "commit", "-q", "-m", "initial buggy repo",
                ],
                cwd=str(workspace),
                check=False,
                capture_output=True,
            )

            cmd = _build_agent_cmd(str(Path(transfusion_bin).resolve()), driver, model, mode, db_path, task.prompt)
            t0 = time.monotonic()
            timed_out = False
            stdout_text = ""
            stderr_text = ""
            rc = -1
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(workspace),
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
                rc = proc.returncode
                stdout_text = proc.stdout or ""
                stderr_text = proc.stderr or ""
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                stdout_text = (exc.stdout or "") if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
                stderr_text = (exc.stderr or "") if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
            except OSError:
                rc = -2
                stderr_text = "connection refused: process startup failure"
            wall_time_s = round(time.monotonic() - t0, 3)

            metrics, saw_transient_http = extract_db_telemetry(db_path)
            edit_calls, failed_edit_calls = parse_edit_telemetry(stdout_text)
            transport_error, error_kind = _detect_transport_error(
                rc, metrics["turns"], saw_transient_http, stderr_text, timed_out
            )

            visible_ok = False
            hidden_ok = False
            if not transport_error:
                try:
                    visible_ok, hidden_ok = _run_verification_tests(task, workspace)
                except subprocess.TimeoutExpired:
                    visible_ok, hidden_ok = False, False
                    error_kind = error_kind or "test_timeout"

            record: Dict[str, Any] = {
                "ts": int(time.time()),
                "task_id": task.task_id,
                "language": task.language,
                "driver": driver,
                "model": model,
                "mode": mode,
                "attempt": attempt,
                "agent_exit_code": rc,
                "timed_out": timed_out,
                "transport_error": transport_error,
                "error_kind": error_kind,
                "visible_passed": visible_ok,
                "hidden_passed": hidden_ok,
                "passed": bool(visible_ok and hidden_ok and not transport_error),
                "wall_time_s": wall_time_s,
                "edit_calls": edit_calls,
                "failed_edit_calls": failed_edit_calls,
                **metrics,
            }
            last_record = record
        finally:
            _cleanup_db(db_path)
            shutil.rmtree(tmp_root, ignore_errors=True)

        if not last_record.get("transport_error", False):
            return last_record
        if attempt < max_attempts:
            sleep_s = (1.5 ** attempt) + random.uniform(0.2, 1.2)
            time.sleep(sleep_s)

    return last_record


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _dedupe_latest(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    latest: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for rec in records:
        key = (str(rec.get("task_id", "")), str(rec.get("mode", "")))
        latest[key] = rec
    return sorted(latest.values(), key=lambda r: (str(r.get("task_id", "")), str(r.get("mode", ""))))


def aggregate_results(records: List[Dict[str, Any]], modes: List[str]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    deduped = _dedupe_latest(records)
    summary_by_mode: Dict[str, Any] = {}
    csv_rows: List[Dict[str, Any]] = []

    ordered_modes = list(modes)
    for r in deduped:
        m = str(r.get("mode", ""))
        if m and m not in ordered_modes:
            ordered_modes.append(m)

    for mode in ordered_modes:
        rows = [r for r in deduped if r.get("mode") == mode and not r.get("transport_error", False)]
        n = len(rows)
        passed = sum(1 for r in rows if r.get("passed", False))
        total_turns = sum(int(r.get("turns", 0)) for r in rows)
        total_in = sum(int(r.get("api_input", 0)) for r in rows)
        total_cr = sum(int(r.get("api_cache_read", 0)) for r in rows)
        total_cw = sum(int(r.get("api_cache_write", 0)) for r in rows)
        total_out = sum(int(r.get("api_output", 0)) for r in rows)
        cache_denom = total_in + total_cr + total_cw
        edit_calls = sum(int(r.get("edit_calls", 0)) for r in rows)
        failed_edit = sum(int(r.get("failed_edit_calls", 0)) for r in rows)
        tap_ok = sum(int(r.get("tap_ok_count", 0)) for r in rows)
        proxy_p50_vals = [float(r.get("proxy_p50_us", 0.0)) for r in rows if r.get("turns", 0) > 0]
        proxy_p95_vals = [float(r.get("proxy_p95_us", 0.0)) for r in rows if r.get("turns", 0) > 0]
        ttft_vals = [float(r.get("ttft_median_ms", 0.0)) for r in rows if float(r.get("ttft_median_ms", 0.0)) > 0]
        wall_vals = [float(r.get("wall_time_s", 0.0)) for r in rows]

        item = {
            "mode": mode,
            "tasks_total": n,
            "tasks_passed": passed,
            "pass_at_1_pct": round((passed / n) * 100.0, 2) if n else 0.0,
            "avg_turns": round(total_turns / n, 2) if n else 0.0,
            "total_api_input": total_in,
            "avg_api_input": round(total_in / n, 2) if n else 0.0,
            "total_api_cache_read": total_cr,
            "avg_api_cache_read": round(total_cr / n, 2) if n else 0.0,
            "total_api_cache_write": total_cw,
            "total_api_output": total_out,
            "avg_api_output": round(total_out / n, 2) if n else 0.0,
            "cache_hit_pct": round((total_cr / cache_denom) * 100.0, 2) if cache_denom else 0.0,
            "total_new_stripped_bytes": sum(int(r.get("new_stripped_bytes", 0)) for r in rows),
            "total_replayed_stripped_bytes": sum(int(r.get("replayed_stripped_bytes", 0)) for r in rows),
            "total_saved_logs_bytes": sum(int(r.get("saved_logs_bytes", 0)) for r in rows),
            "total_saved_dedup_bytes": sum(int(r.get("saved_dedup_bytes", 0)) for r in rows),
            "total_saved_junk_bytes": sum(int(r.get("saved_junk_bytes", 0)) for r in rows),
            "total_saved_slicer_bytes": sum(int(r.get("saved_slicer_bytes", 0)) for r in rows),
            "total_saved_tools_bytes": sum(int(r.get("saved_tools_bytes", 0)) for r in rows),
            "edit_calls": edit_calls,
            "failed_edit_calls": failed_edit,
            "failed_edit_rate_pct": round((failed_edit / edit_calls) * 100.0, 2) if edit_calls else 0.0,
            "median_proxy_us": round(float(statistics.median(proxy_p50_vals)), 2) if proxy_p50_vals else 0.0,
            "p95_proxy_us": round(_percentile(proxy_p95_vals, 95.0), 2) if proxy_p95_vals else 0.0,
            "median_ttft_ms": round(float(statistics.median(ttft_vals)), 2) if ttft_vals else 0.0,
            "avg_wall_time_s": round(float(statistics.mean(wall_vals)), 2) if wall_vals else 0.0,
            "actual_billed_usd": round(sum(float(r.get("actual_billed_usd", 0.0)) for r in rows), 8),
            "equiv_sonnet4_usd": round(sum(float(r.get("equiv_sonnet4_usd", 0.0)) for r in rows), 8),
            "equiv_gpt41_usd": round(sum(float(r.get("equiv_gpt41_usd", 0.0)) for r in rows), 8),
            "fail_open_count": sum(int(r.get("fail_open_count", 0)) for r in rows),
            "tap_ok_rate_pct": round((tap_ok / total_turns) * 100.0, 2) if total_turns else 0.0,
        }
        summary_by_mode[mode] = item
        csv_rows.append(item)

    report = {
        "pricing_note": (
            "actual_billed_usd is summed directly from provider-reported cost_usd in SQLite. "
            "equiv_sonnet4_usd and equiv_gpt41_usd are synthetic reference estimates at published list rates."
        ),
        "summary": summary_by_mode,
        "runs": deduped,
    }
    return report, csv_rows


def _write_reports(out_json: Path, out_csv: Path, report: Dict[str, Any], csv_rows: List[Dict[str, Any]]) -> None:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    tmp_json = out_json.with_suffix(out_json.suffix + ".tmp")
    tmp_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    tmp_json.replace(out_json)

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    if csv_rows:
        tmp_csv = out_csv.with_suffix(out_csv.suffix + ".tmp")
        with tmp_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(csv_rows[0].keys()))
            writer.writeheader()
            writer.writerows(csv_rows)
        tmp_csv.replace(out_csv)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run TRANSFUSION A/B coding-agent eval suite.")
    p.add_argument("--driver", choices=("opencode-nvidia", "claude"), default="opencode-nvidia")
    p.add_argument("--model", default=None, help="Override model ID for selected driver.")
    p.add_argument("--modes", default="passthrough,safe,balanced")
    p.add_argument("--tasks", default="all", help="'all' or comma-separated task IDs.")
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--transfusion-bin", default="./transfusion")
    p.add_argument("--jsonl", default="bench/results/eval_runs.jsonl")
    p.add_argument("--out-json", default="bench/results/bench3_agent_eval.json")
    p.add_argument("--out-csv", default="bench/results/bench3_agent_eval.csv")
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    model = args.model or DEFAULT_MODELS[args.driver]
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    if not modes:
        print("Error: --modes must specify at least one mode", file=sys.stderr)
        return 2
    if args.concurrency < 1:
        print("Error: --concurrency must be >= 1", file=sys.stderr)
        return 2

    if args.tasks.strip() == "all":
        selected_tasks = list(TASKS)
    else:
        wanted = [t.strip() for t in args.tasks.split(",") if t.strip()]
        selected_tasks = [get_task(tid) for tid in wanted]

    jsonl_path = Path(args.jsonl)
    out_json = Path(args.out_json)
    out_csv = Path(args.out_csv)
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)

    existing_records = _load_jsonl(jsonl_path) if args.resume else []
    completed: Set[Tuple[str, str]] = set()
    if args.resume:
        for rec in _dedupe_latest(existing_records):
            if not rec.get("transport_error", False):
                completed.add((str(rec["task_id"]), str(rec["mode"])))

    jobs: List[Tuple[TaskSpec, str]] = []
    for idx, task in enumerate(selected_tasks):
        for mode in _interleaved_modes(idx, modes):
            if (task.task_id, mode) in completed:
                continue
            jobs.append((task, mode))

    print(
        f"Eval plan: driver={args.driver} model={model} tasks={len(selected_tasks)} "
        f"modes={modes} pending_jobs={len(jobs)} skipped={len(completed)}"
    )

    lock = threading.Lock()
    all_records = list(existing_records)

    def execute(job: Tuple[TaskSpec, str]) -> Dict[str, Any]:
        task, mode = job
        rec = run_single(
            task=task,
            mode=mode,
            driver=args.driver,
            model=model,
            transfusion_bin=args.transfusion_bin,
            timeout_s=args.timeout,
        )
        with lock:
            with jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
            all_records.append(rec)
            status = "TRANSPORT_ERR" if rec["transport_error"] else ("PASS" if rec["passed"] else "FAIL")
            print(
                f"[{rec['task_id']} | {mode:<11}] {status:<13} "
                f"turns={rec['turns']} edits={rec['edit_calls']}(err={rec['failed_edit_calls']}) "
                f"wall={rec['wall_time_s']:.1f}s usd=${rec['actual_billed_usd']:.5f}"
            )
        return rec

    if jobs:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            futs = [pool.submit(execute, job) for job in jobs]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    report, csv_rows = aggregate_results(all_records, modes)
    _write_reports(out_json, out_csv, report, csv_rows)
    print(f"Wrote {out_json} and {out_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
