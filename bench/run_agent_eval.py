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
import contextlib
import csv
import json
import os
import random
import re
import shutil
import signal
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

from bench.benchmark_controls import (
    ATTEMPT_USAGE_RULE, add_cache_ttl, attempt_cost, cache_label, claude_env, per_solved, priced,
)
from bench.tasks.catalog import TASKS, TaskSpec, get_task, inject_hidden_tests, materialize_task
from bench.tasks.repository import GOLDEN_CSVS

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

_EXPLICIT_HTTP_STATUS_RE = re.compile(
    r"(?:\bhttp[/ ]?\d(?:\.\d)?\s+(429|500|502|503|504)\b"
    r"|\bstatus(?:[\s_-]*code)?[\"']?\s*[:=]\s*[\"']?(429|500|502|503|504)\b"
    r"|\b(429)\s+too many requests\b"
    r"|\b(429)\s+rate[\s_-]?limit\w*\b"
    r"|\b(500)\s+internal server error\b"
    r"|\b(502)\s+bad gateway\b"
    r"|\b(503)\s+service unavailable\b"
    r"|\b(504)\s+gateway timeout\b)",
    re.I,
)

_TRANSIENT_PHRASE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("rate_limit", re.compile(r"\brate[\s_-]?limit(?:ed|s|ing)?\b|\btoo many requests\b", re.I)),
    ("overloaded", re.compile(r"\boverloaded\b", re.I)),
    ("bad_gateway", re.compile(r"\bbad gateway\b", re.I)),
    ("service_unavailable", re.compile(r"\bservice unavailable\b", re.I)),
    ("gateway_timeout", re.compile(r"\bgateway timeout\b", re.I)),
    ("connection_reset", re.compile(r"\bconnection reset\b|\beconnreset\b", re.I)),
    ("connection_refused", re.compile(r"\bconnection refused\b|\beconnrefused\b", re.I)),
    ("broken_pipe", re.compile(r"\bbroken pipe\b|\bepipe\b", re.I)),
    ("etimedout", re.compile(r"\betimedout\b|\bsocket hang up\b", re.I)),
    ("network_error", re.compile(r"\bnetwork error\b|\bfetch failed\b|\btls handshake\b", re.I)),
)

_SKIP_DIRS = {".git", "__pycache__", "node_modules"}
_TAMPER_BASENAMES = {"conftest.py", "sitecustomize.py", "usercustomize.py"}
_LATENCY_AGG_NOTE = (
    "Legacy medians/p95 aggregate per-run percentiles. request_p95_proxy_us pools all measured requests. "
    "stream_median_ttft_ms pools streaming requests with positive timing and excludes non-streaming helpers."
)
_PASS_DENOMINATOR_NOTE = (
    "pass_at_1_pct uses tasks_evaluated (non-transport rows) as denominator; "
    "pass_at_1_planned_pct uses tasks_total (all deduplicated rows for the mode, including transport_excluded). "
    "Token, edit, latency, and cost metrics aggregate over tasks_evaluated; total_attempt_* includes discarded retries."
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
    low_effort = mode.endswith("-low")
    if low_effort and driver != "claude":
        raise ValueError("The -low variant requires the claude driver")
    mode = mode.removesuffix("-low")
    short_cache = mode.endswith("-5m")
    proxy_mode = mode.removesuffix("-5m")
    base = [transfusion_bin, "run", f"--mode={proxy_mode}", "--db", str(db_path), "--quiet"]
    if short_cache:
        if driver != "claude":
            raise ValueError("The -5m variant requires the claude driver")
        base.append("--short-cache")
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
            *(["--effort", "low"] if low_effort else []),
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--verbose",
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

    total_calls = len(seen_call_ids) + anon_calls
    total_failed = len(failed_call_ids) + min(anon_failed, anon_calls)
    return total_calls, min(total_failed, total_calls)


def _empty_db_metrics() -> Dict[str, Any]:
    return {
        "turns": 0,
        "usage_complete": False,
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
        "saved_system_bytes": 0,
        "proxy_p50_us": 0.0,
        "proxy_p95_us": 0.0,
        "ttft_median_ms": 0.0,
        "actual_billed_usd": 0.0,
        "cost_provenance": "unpriced_or_free_tier",
        "equiv_sonnet4_usd": 0.0,
        "equiv_gpt41_usd": 0.0,
        "fail_open_count": 0,
        "tap_ok_count": 0,
    }


def extract_db_telemetry(db_path: Path) -> Tuple[Dict[str, Any], bool]:
    """Read metrics from `requests` table. Returns (metrics_dict, saw_transient_http)."""
    empty = _empty_db_metrics()
    if not db_path.exists():
        return empty, False

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cols = {row[1] for row in cur.execute("PRAGMA table_info(requests)")}
        saved_system_expr = (
            "saved_system_bytes"
            if "saved_system_bytes" in cols
            else "0 AS saved_system_bytes"
        )
        sse_expr = "sse_events" if "sse_events" in cols else "NULL AS sse_events"
        requests = cur.execute(
            f"""
            SELECT
                status, api_input, api_cache_read, api_cache_write, api_output,
                orig_est_tokens, sent_est_tokens,
                new_stripped_bytes, replayed_stripped_bytes,
                saved_logs_bytes, saved_dedup_bytes, saved_junk_bytes,
                saved_slicer_bytes, saved_tools_bytes, {saved_system_expr},
                proxy_us, ttft_ms, cost_usd, fail_open, tap_ok, {sse_expr}
            FROM requests
            WHERE route != 'anthropic.count_tokens'
              AND route != 'passthrough'
            """
        ).fetchall()
    finally:
        conn.close()

    if not requests:
        return empty, False

    saw_transient_http = any(r["status"] == 429 or 500 <= r["status"] < 600 for r in requests)
    rows = [r for r in requests if 200 <= r["status"] < 300]
    priced_rows = [r for r in requests if (r["cost_usd"] or 0) > 0]
    usage_rows = [r for r in requests if 200 <= r["status"] < 300 or (r["cost_usd"] or 0) > 0]

    proxy_us = [
        float(r["proxy_us"])
        for r in rows
        if r["proxy_us"] is not None and float(r["proxy_us"]) >= 0.0
    ]
    ttft_ms = [
        float(r["ttft_ms"])
        for r in rows
        if r["ttft_ms"] is not None and float(r["ttft_ms"]) > 0.0
    ]
    api_input = sum(int(r["api_input"] or 0) for r in usage_rows)
    api_cache_read = sum(int(r["api_cache_read"] or 0) for r in usage_rows)
    api_cache_write = sum(int(r["api_cache_write"] or 0) for r in usage_rows)
    api_output = sum(int(r["api_output"] or 0) for r in usage_rows)
    cost_provenance = "proxy_priced" if priced_rows else "unpriced_or_free_tier"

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
        # Zero here does not establish that the provider charged nothing.
        "usage_complete": len(priced_rows) == len(requests) and all(r["tap_ok"] for r in requests),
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
        "saved_system_bytes": sum(int(r["saved_system_bytes"] or 0) for r in rows),
        "request_proxy_us": proxy_us,
        "stream_ttft_ms": [int(r["ttft_ms"] or 0) for r in rows if r["sse_events"]],
        "proxy_p50_us": round(_percentile(proxy_us, 50.0), 2),
        "proxy_p95_us": round(_percentile(proxy_us, 95.0), 2),
        "ttft_median_ms": round(float(statistics.median(ttft_ms)), 2) if ttft_ms else 0.0,
        "actual_billed_usd": round(sum(float(r["cost_usd"]) for r in priced_rows), 8),
        "cost_provenance": cost_provenance,
        "equiv_sonnet4_usd": round(equiv_sonnet4, 8),
        "equiv_gpt41_usd": round(equiv_gpt41, 8),
        "fail_open_count": sum(int(r["fail_open"] or 0) for r in rows),
        "tap_ok_count": sum(int(r["tap_ok"] or 0) for r in rows),
    }
    return metrics, saw_transient_http


def _match_transient_text(text: str) -> str:
    if not text:
        return ""
    m = _EXPLICIT_HTTP_STATUS_RE.search(text)
    if m:
        code = next((g for g in m.groups() if g), "")
        if code:
            return f"http_{code}"
    for label, pat in _TRANSIENT_PHRASE_PATTERNS:
        if pat.search(text):
            return label
    return ""


def _detect_transport_error(
    returncode: int,
    turns: int,
    saw_transient_http: bool,
    stderr_text: str,
    timed_out: bool,
    stdout_text: str = "",
) -> Tuple[bool, str]:
    if timed_out:
        return False, "timeout"
    if saw_transient_http and (returncode != 0 or turns == 0):
        return True, "transient_http"
    combined = f"{stderr_text}\n{stdout_text}"
    if returncode != 0:
        match = _match_transient_text(combined)
        if match:
            return True, f"transient:{match}"
        return False, f"exit_{returncode}"
    if turns == 0:
        match = _match_transient_text(combined)
        if match:
            return True, f"transport:{match}"
        return False, "zero_turns"
    return False, ""


def _run_with_process_group(
    cmd: List[str],
    cwd: Path,
    timeout_s: int,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str, bool]:
    """Run a command in its own process group and SIGKILL the entire group on timeout."""
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout_text, stderr_text = proc.communicate(timeout=timeout_s)
        return proc.returncode, stdout_text or "", stderr_text or "", False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            stdout_text, stderr_text = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout_text, stderr_text = "", ""
        return -1, stdout_text or "", stderr_text or "", True


def _is_safe_rel_path(rel_posix: str) -> bool:
    if not rel_posix or "\x00" in rel_posix or rel_posix.startswith("/"):
        return False
    p = Path(rel_posix)
    if p.is_absolute():
        return False
    for part in p.parts:
        if part in ("", ".", ".."):
            return False
    if len(p.parts) >= 1 and ":" in p.parts[0]:
        return False
    return True


def _is_protected_path(rel_posix: str, protected_paths: Set[str]) -> bool:
    if rel_posix in protected_paths:
        return True
    parts = Path(rel_posix).parts
    if not parts:
        return False
    if parts[0] in ("tests", "test", "fixtures"):
        return True
    basename = parts[-1]
    if basename in _TAMPER_BASENAMES:
        return True
    if basename.lower().endswith(".pth"):
        return True
    return False


def _has_symlink_component(root: Path, rel_path: Path) -> bool:
    cur = root
    for part in rel_path.parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def _collect_and_overlay_changes(
    task: TaskSpec,
    agent_workspace: Path,
    verify_dir: Path,
) -> Tuple[List[str], List[str], bool]:
    """Overlay only safe, non-test agent changes onto a pristine materialized verify_dir."""
    protected_paths = {Path(p).as_posix() for p in (*task.hidden_tests, task.fixture_path)}
    if task.task_id.startswith("repo_"):
        protected_paths.update(GOLDEN_CSVS)
    agent_root_resolved = agent_workspace.resolve()
    verify_root_resolved = verify_dir.resolve()

    baseline_bytes: Dict[str, bytes] = {}
    for p in verify_dir.rglob("*"):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(verify_dir).as_posix()
            baseline_bytes[rel] = p.read_bytes()

    overlaid_files: List[str] = []
    tampered_paths: List[str] = []
    tampered_tests = False
    seen_agent_non_test: Set[str] = set()

    for dirpath, dirnames, filenames in os.walk(agent_workspace, topdown=True, followlinks=False):
        dp = Path(dirpath)
        kept_dirs: List[str] = []
        for dname in dirnames:
            if dname in _SKIP_DIRS:
                continue
            dpath = dp / dname
            rel_d = dpath.relative_to(agent_workspace).as_posix()
            if dpath.is_symlink():
                if _is_protected_path(rel_d, protected_paths):
                    tampered_tests = True
                    tampered_paths.append(rel_d)
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            if fname.endswith((".pyc", ".pyo")):
                continue
            fpath = dp / fname
            rel_path = fpath.relative_to(agent_workspace)
            rel_posix = rel_path.as_posix()
            if not _is_safe_rel_path(rel_posix):
                continue

            if fpath.is_symlink() or _has_symlink_component(agent_workspace, rel_path):
                if _is_protected_path(rel_posix, protected_paths):
                    tampered_tests = True
                    tampered_paths.append(rel_posix)
                continue

            try:
                resolved_src = fpath.resolve(strict=True)
                resolved_src.relative_to(agent_root_resolved)
            except (OSError, ValueError):
                if _is_protected_path(rel_posix, protected_paths):
                    tampered_tests = True
                    tampered_paths.append(rel_posix)
                continue

            if not fpath.is_file():
                continue

            data = fpath.read_bytes()
            if _is_protected_path(rel_posix, protected_paths):
                if rel_posix not in baseline_bytes or data != baseline_bytes[rel_posix]:
                    tampered_tests = True
                    tampered_paths.append(rel_posix)
                continue

            seen_agent_non_test.add(rel_posix)
            if rel_posix not in baseline_bytes or data != baseline_bytes[rel_posix]:
                dest = verify_dir / rel_path
                if _has_symlink_component(verify_dir, rel_path):
                    continue
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.resolve(strict=False).relative_to(verify_root_resolved)
                except (OSError, ValueError):
                    continue
                dest.write_bytes(data)
                overlaid_files.append(rel_posix)

    for rel_posix in sorted(baseline_bytes):
        if _is_protected_path(rel_posix, protected_paths):
            if not (agent_workspace / rel_posix).is_file() or _has_symlink_component(agent_workspace, Path(rel_posix)):
                if rel_posix not in tampered_paths:
                    tampered_tests = True
                    tampered_paths.append(rel_posix)
        elif rel_posix not in seen_agent_non_test:
            dest = verify_dir / rel_posix
            if dest.exists() and not dest.is_symlink():
                dest.unlink()

    return sorted(overlaid_files), sorted(set(tampered_paths)), tampered_tests


def _run_verification_tests(
    task: TaskSpec,
    agent_workspace: Path,
) -> Tuple[bool, bool, bool, List[str], List[str], str]:
    """Materialize a fresh pristine tree, overlay non-test edits, then run visible & hidden tests."""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryDirectory(prefix=f"tf_verify_{task.task_id}_") as vd:
        verify_dir = Path(vd) / "repo"
        materialize_task(task.task_id, verify_dir)
        overlaid_files, tampered_paths, tampered_tests = _collect_and_overlay_changes(
            task, agent_workspace, verify_dir
        )

        vis_rc, _, _, vis_to = _run_with_process_group(
            list(task.test_cmd), cwd=verify_dir, timeout_s=30, env=env
        )
        if vis_to:
            return False, False, tampered_tests, overlaid_files, tampered_paths, "test_timeout"

        inject_hidden_tests(task.task_id, verify_dir)
        if task.language == "python":
            hcmd = ["python3", "-m", "unittest", "discover", "-s", "tests", "-p", "test_hidden*.py", "-v"]
        else:
            hcmd = ["node", "--test", "--test-reporter=spec", "test/hidden.test.js"]
        hid_rc, _, _, hid_to = _run_with_process_group(
            hcmd, cwd=verify_dir, timeout_s=30, env=env
        )
        if hid_to:
            return vis_rc == 0, False, tampered_tests, overlaid_files, tampered_paths, "test_timeout"

        return vis_rc == 0, hid_rc == 0, tampered_tests, overlaid_files, tampered_paths, ""


def _cleanup_db(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


def request_trace(db_path: Path) -> List[Dict[str, Any]]:
    """Per-request usage and what each new tool result lost. No prompt, code or answer text."""
    if not db_path.exists():
        return []
    with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)) as conn:
        conn.row_factory = sqlite3.Row
        out = []
        for r in conn.execute(
            """SELECT id, status, api_input, api_cache_read, api_cache_write, api_output, ttft_ms, total_ms,
                      proxy_us, cost_usd, new_stripped_bytes, saved_slicer_bytes
               FROM requests WHERE route != 'anthropic.count_tokens' AND route != 'passthrough' ORDER BY ts, rowid"""
        ).fetchall():
            row = dict(r)
            row["cuts"] = [
                dict(c, file_path=Path(c["file_path"]).name)
                for c in conn.execute(
                    "SELECT file_path, pass_name, orig_bytes, comp_bytes FROM request_inspections "
                    "WHERE request_id = ? AND comp_bytes < orig_bytes ORDER BY block_idx", (row.pop("id"),))
            ]
            out.append(row)
        return out


def tool_trace(stdout_text: str) -> List[Dict[str, Any]]:
    """Order, name, file and range of every Claude Code tool call. Commands and contents are left out."""
    calls = []
    for line in stdout_text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") != "assistant":
            continue
        for block in (event.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                args = block.get("input") or {}
                call = {"tool": block.get("name")}
                if args.get("file_path"):
                    call["file"] = Path(str(args["file_path"])).name
                call.update({k: args[k] for k in ("offset", "limit") if k in args})
                calls.append(call)
    return calls


def run_single(
    task: TaskSpec,
    mode: str,
    driver: str,
    model: str,
    transfusion_bin: str,
    timeout_s: int,
    cache_ttl: str = "default",
    repair_bin: str = "",
) -> Dict[str, Any]:
    # `-repair` runs the benchmark-only build that keeps the file a Fix prompt names whole.
    binary = repair_bin if mode.endswith("-repair") else transfusion_bin
    usage_complete = True
    max_attempts = 3  # 1 initial + up to 2 transient-transport retries
    last_record: Dict[str, Any] = {}
    attempts_used = 0
    task_start = time.monotonic()
    total_attempt_api_input = 0
    total_attempt_api_cache_write = 0
    total_attempt_api_cache_read = 0
    total_attempt_api_output = 0
    total_attempt_actual_billed_usd = 0.0

    for attempt in range(1, max_attempts + 1):
        attempts_used = attempt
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

            cmd = _build_agent_cmd(
                str(Path(binary).resolve()), driver, model, mode.removesuffix("-repair"), db_path, task.prompt)
            t0 = time.monotonic()
            timed_out = False
            stdout_text = ""
            stderr_text = ""
            rc = -1
            try:
                rc, stdout_text, stderr_text, timed_out = _run_with_process_group(
                    cmd, cwd=workspace, timeout_s=timeout_s,
                    env=claude_env(os.environ.copy(), cache_ttl) if driver == "claude" else None
                )
            except OSError as exc:
                rc = -2
                stderr_text = f"process startup failure: {type(exc).__name__}: {exc}"
            wall_time_s = round(time.monotonic() - t0, 3)

            metrics, saw_transient_http = extract_db_telemetry(db_path)
            usage_complete &= metrics.get("usage_complete", False)
            total_attempt_api_input += int(metrics.get("api_input", 0))
            total_attempt_api_cache_write += int(metrics.get("api_cache_write", 0))
            total_attempt_api_cache_read += int(metrics.get("api_cache_read", 0))
            total_attempt_api_output += int(metrics.get("api_output", 0))
            total_attempt_actual_billed_usd += float(metrics.get("actual_billed_usd", 0.0))

            edit_calls, failed_edit_calls = parse_edit_telemetry(stdout_text)
            transport_error, error_kind = _detect_transport_error(
                rc, metrics["turns"], saw_transient_http, stderr_text, timed_out, stdout_text
            )

            visible_ok = False
            hidden_ok = False
            tampered_tests = False
            overlaid_files: List[str] = []
            tampered_paths: List[str] = []
            if not transport_error:
                visible_ok, hidden_ok, tampered_tests, overlaid_files, tampered_paths, test_err = (
                    _run_verification_tests(task, workspace)
                )
                if test_err:
                    error_kind = error_kind or test_err

            record: Dict[str, Any] = {
                "ts": int(time.time()),
                "task_id": task.task_id,
                "language": task.language,
                "driver": driver,
                "model": model,
                "mode": mode,
                "attempt": attempt,
                "attempts": attempts_used,
                "agent_exit_code": rc,
                "timed_out": timed_out,
                "transport_error": transport_error,
                "transport_reason": error_kind if transport_error else "",
                "error_kind": error_kind,
                "visible_passed": visible_ok,
                "hidden_passed": hidden_ok,
                "tampered_tests": tampered_tests,
                "tampered_paths": tampered_paths,
                "overlaid_files": overlaid_files,
                "passed": bool(hidden_ok and visible_ok and not tampered_tests and not transport_error),
                "wall_time_s": wall_time_s,
                "edit_calls": edit_calls,
                "failed_edit_calls": failed_edit_calls,
                "request_trace": request_trace(db_path),
                "tool_trace": tool_trace(stdout_text),
                "total_attempt_api_input": total_attempt_api_input,
                "total_attempt_api_cache_read": total_attempt_api_cache_read,
                "total_attempt_api_output": total_attempt_api_output,
                **metrics,
            }
            last_record = record
        except Exception as exc:
            usage_complete = False
            reason = f"runner_exception:{type(exc).__name__}"
            last_record = {
                "ts": int(time.time()),
                "task_id": task.task_id,
                "language": task.language,
                "driver": driver,
                "model": model,
                "mode": mode,
                "attempt": attempt,
                "attempts": attempts_used,
                "agent_exit_code": -3,
                "timed_out": False,
                "transport_error": True,
                "transport_reason": reason,
                "error_kind": reason,
                "visible_passed": False,
                "hidden_passed": False,
                "tampered_tests": False,
                "tampered_paths": [],
                "overlaid_files": [],
                "passed": False,
                "wall_time_s": 0.0,
                "edit_calls": 0,
                "failed_edit_calls": 0,
                "total_attempt_api_input": total_attempt_api_input,
                "total_attempt_api_cache_read": total_attempt_api_cache_read,
                "total_attempt_api_output": total_attempt_api_output,
                **_empty_db_metrics(),
            }
        finally:
            _cleanup_db(db_path)
            shutil.rmtree(tmp_root, ignore_errors=True)

        last_record["attempt_usage_rule"] = ATTEMPT_USAGE_RULE
        last_record["attempt_usage_complete"] = usage_complete
        last_record["total_attempt_actual_billed_usd"] = (
            round(total_attempt_actual_billed_usd, 8) if usage_complete else None
        )
        last_record["cache_ttl"] = cache_label(last_record) if cache_ttl == "default" else cache_ttl
        # Includes workspace setup, verification, cleanup and transport backoff.
        last_record["total_attempt_wall_s"] = round(time.monotonic() - task_start, 3)
        last_record["total_attempt_api_cache_write"] = total_attempt_api_cache_write
        if not last_record.get("transport_error", False):
            return last_record
        if attempt < max_attempts:
            sleep_s = (1.5 ** attempt) + random.uniform(0.2, 1.2)
            time.sleep(sleep_s)

    return last_record


def _repair_jsonl_tail(path: Path) -> int:
    """Truncate any trailing partial (newline-less invalid or corrupt last line) fragment safely."""
    if not path.exists():
        return 0
    with path.open("r+b") as fh:
        raw = fh.read()
        if not raw:
            return 0
        new_len: Optional[int] = None
        if not raw.endswith(b"\n"):
            last_nl = raw.rfind(b"\n")
            tail = raw[last_nl + 1 :]
            try:
                json.loads(tail.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                new_len = last_nl + 1
            else:
                # Complete JSON object without trailing newline: terminate cleanly.
                fh.seek(0, os.SEEK_END)
                fh.write(b"\n")
                fh.flush()
                os.fsync(fh.fileno())
                return 0
        else:
            trimmed = raw.rstrip(b"\r\n")
            if trimmed:
                last_nl = trimmed.rfind(b"\n")
                tail = trimmed[last_nl + 1 :]
                try:
                    json.loads(tail.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    new_len = last_nl + 1
        if new_len is not None and new_len < len(raw):
            removed = len(raw) - new_len
            fh.truncate(new_len)
            fh.flush()
            os.fsync(fh.fileno())
            return removed
    return 0


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _record_key(
    rec: Dict[str, Any],
    default_driver: str = "",
    default_model: str = "",
) -> Tuple[str, str, str, str]:
    return (
        str(rec.get("task_id", "")),
        str(rec.get("mode", "")),
        str(rec.get("driver") or default_driver or ""),
        str(rec.get("model") or default_model or ""),
    )


def _dedupe_latest(
    records: List[Dict[str, Any]],
    default_driver: str = "",
    default_model: str = "",
) -> List[Dict[str, Any]]:
    latest: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for rec in records:
        key = _record_key(rec, default_driver=default_driver, default_model=default_model)
        prev = latest.get(key)
        if prev is not None and not prev.get("transport_error", False) and rec.get("transport_error", False):
            continue
        if prev is not None and prev.get("transport_error"):
            # A resumed job adds new attempts to the previous exhausted retry budget.
            rec = dict(rec)
            previous_cost, current_cost = attempt_cost(prev), attempt_cost(rec)
            rec["attempt_usage_complete"] = previous_cost is not None and current_cost is not None
            rec["total_attempt_actual_billed_usd"] = (
                round(previous_cost + current_cost, 8) if rec["attempt_usage_complete"] else None
            )
            if prev.get("attempt_usage_rule") != ATTEMPT_USAGE_RULE:
                rec.pop("attempt_usage_rule", None)
            for field in ("attempts", "total_attempt_api_input", "total_attempt_api_cache_read",
                          "total_attempt_api_cache_write", "total_attempt_api_output",
                          "total_attempt_wall_s"):
                if field in prev and field in rec:
                    rec[field] += prev[field]
                else:
                    rec.pop(field, None)
        if attempt_cost(rec) is None:
            rec = dict(rec, total_attempt_actual_billed_usd=None, attempt_usage_complete=False)
        latest[key] = rec
    return sorted(
        latest.values(),
        key=lambda r: _record_key(r, default_driver=default_driver, default_model=default_model),
    )


def aggregate_results(
    records: List[Dict[str, Any]],
    modes: List[str],
    planned_tasks: Optional[int] = None,
    default_driver: str = "",
    default_model: str = "",
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    deduped = _dedupe_latest(records, default_driver=default_driver, default_model=default_model)
    summary_by_mode: Dict[str, Any] = {}
    csv_rows: List[Dict[str, Any]] = []

    ordered_modes = list(modes)
    for r in deduped:
        m = str(r.get("mode", ""))
        if m and m not in ordered_modes:
            ordered_modes.append(m)

    distinct_tasks_seen = len({str(r.get("task_id", "")) for r in deduped if r.get("task_id")})
    effective_planned = (
        max(planned_tasks, distinct_tasks_seen) if planned_tasks is not None else distinct_tasks_seen
    )

    for mode in ordered_modes:
        all_mode_rows = [r for r in deduped if r.get("mode") == mode]
        rows = [r for r in all_mode_rows if not r.get("transport_error", False)]
        transport_excluded = len(all_mode_rows) - len(rows)
        tasks_total = len(all_mode_rows)
        n = len(rows)
        passed = sum(1 for r in rows if r.get("passed", False))
        total_turns = sum(int(r.get("turns", 0)) for r in rows)
        total_in = sum(int(r.get("api_input", 0)) for r in rows)
        total_cr = sum(int(r.get("api_cache_read", 0)) for r in rows)
        total_cw = sum(int(r.get("api_cache_write", 0)) for r in rows)
        total_out = sum(int(r.get("api_output", 0)) for r in rows)
        cache_denom = total_in + total_cr + total_cw
        edit_calls = sum(int(r.get("edit_calls", 0)) for r in rows)
        raw_failed_edit = sum(int(r.get("failed_edit_calls", 0)) for r in rows)
        failed_edit = min(raw_failed_edit, edit_calls)
        failed_edit_rate_pct = (
            max(0.0, min(100.0, round((failed_edit / edit_calls) * 100.0, 2)))
            if edit_calls
            else 0.0
        )
        tap_ok = sum(int(r.get("tap_ok_count", 0)) for r in rows)
        proxy_p50_vals = [
            float(r.get("proxy_p50_us", 0.0))
            for r in rows
            if r.get("turns", 0) > 0 and float(r.get("proxy_p50_us", 0.0)) >= 0.0
        ]
        proxy_p95_vals = [
            float(r.get("proxy_p95_us", 0.0))
            for r in rows
            if r.get("turns", 0) > 0 and float(r.get("proxy_p95_us", 0.0)) >= 0.0
        ]
        ttft_vals = [
            float(r.get("ttft_median_ms", 0.0))
            for r in rows
            if float(r.get("ttft_median_ms", 0.0)) > 0.0
        ]
        wall_vals = [float(r.get("wall_time_s", 0.0)) for r in rows]
        billed_sum = round(sum(float(r.get("actual_billed_usd", 0.0)) for r in rows), 8)
        final_usage_complete = bool(rows) and all(r.get("usage_complete", True) for r in rows)
        mode_cost_provenance = (
            "proxy_priced"
            if any(float(r.get("actual_billed_usd", 0.0)) > 0.0 for r in all_mode_rows)
            else "unpriced_or_free_tier"
        )
        total_attempt_in = sum(
            int(r.get("total_attempt_api_input", r.get("api_input", 0))) for r in all_mode_rows
        )
        total_attempt_cr = sum(
            int(r.get("total_attempt_api_cache_read", r.get("api_cache_read", 0))) for r in all_mode_rows
        )
        total_attempt_out = sum(
            int(r.get("total_attempt_api_output", r.get("api_output", 0))) for r in all_mode_rows
        )
        attempt_costs = [attempt_cost(r) for r in all_mode_rows]
        attempt_usage_complete = bool(attempt_costs) and None not in attempt_costs
        total_attempt_usd = round(sum(attempt_costs), 8) if attempt_usage_complete else None

        requests = [v for r in rows for v in r.get("request_proxy_us", [])]
        streams = [v for r in rows for v in r.get("stream_ttft_ms", [])]
        timed = [v for v in streams if v > 0]
        item = {
            "mode": mode,
            "request_samples": len(requests),
            "request_p95_proxy_us": round(_percentile(requests, 95.0), 2) if requests else None,
            "stream_samples": len(streams),
            "streams_timed": len(timed),
            "stream_median_ttft_ms": statistics.median(timed) if timed else None,
            "planned_tasks": effective_planned,
            "tasks_total": tasks_total,
            "tasks_evaluated": n,
            "transport_excluded": transport_excluded,
            "tasks_passed": passed,
            "pass_at_1_pct": round((passed / n) * 100.0, 2) if n else 0.0,
            "pass_at_1_planned_pct": round((passed / tasks_total) * 100.0, 2) if tasks_total else 0.0,
            "avg_turns": round(total_turns / n, 2) if n else 0.0,
            "total_api_input": total_in,
            "avg_api_input": round(total_in / n, 2) if n else 0.0,
            "total_api_cache_read": total_cr,
            "avg_api_cache_read": round(total_cr / n, 2) if n else 0.0,
            "total_api_cache_write": total_cw,
            "total_api_output": total_out,
            "avg_api_output": round(total_out / n, 2) if n else 0.0,
            "total_attempt_api_input": total_attempt_in,
            "total_attempt_api_cache_read": total_attempt_cr,
            "total_attempt_api_cache_write": (
                sum(r["total_attempt_api_cache_write"] for r in all_mode_rows)
                if all("total_attempt_api_cache_write" in r for r in all_mode_rows) else None
            ),
            "total_attempt_wall_s": (
                round(sum(r["total_attempt_wall_s"] for r in all_mode_rows), 3)
                if all("total_attempt_wall_s" in r for r in all_mode_rows) else None
            ),
            "retries": (
                sum(max(0, r["attempts"] - 1) for r in all_mode_rows)
                if all("attempts" in r for r in all_mode_rows) else None
            ),
            "total_attempt_api_output": total_attempt_out,
            "attempt_usage_rule": ATTEMPT_USAGE_RULE if attempt_usage_complete else None,
            "attempt_usage_complete": attempt_usage_complete,
            "total_attempt_actual_billed_usd": total_attempt_usd,
            "cache_hit_pct": round((total_cr / cache_denom) * 100.0, 2) if cache_denom else 0.0,
            "total_new_stripped_bytes": sum(int(r.get("new_stripped_bytes", 0)) for r in rows),
            "total_replayed_stripped_bytes": sum(int(r.get("replayed_stripped_bytes", 0)) for r in rows),
            "total_saved_logs_bytes": sum(int(r.get("saved_logs_bytes", 0)) for r in rows),
            "total_saved_dedup_bytes": sum(int(r.get("saved_dedup_bytes", 0)) for r in rows),
            "total_saved_junk_bytes": sum(int(r.get("saved_junk_bytes", 0)) for r in rows),
            "total_saved_slicer_bytes": sum(int(r.get("saved_slicer_bytes", 0)) for r in rows),
            "total_saved_tools_bytes": sum(int(r.get("saved_tools_bytes", 0)) for r in rows),
            "total_saved_system_bytes": sum(int(r.get("saved_system_bytes", 0) or 0) for r in rows),
            "edit_calls": edit_calls,
            "failed_edit_calls": failed_edit,
            "failed_edit_rate_pct": failed_edit_rate_pct,
            "median_proxy_us": round(float(statistics.median(proxy_p50_vals)), 2) if proxy_p50_vals else 0.0,
            "p95_proxy_us": round(_percentile(proxy_p95_vals, 95.0), 2) if proxy_p95_vals else 0.0,
            "median_ttft_ms": round(float(statistics.median(ttft_vals)), 2) if ttft_vals else 0.0,
            "avg_wall_time_s": round(float(statistics.mean(wall_vals)), 2) if wall_vals else 0.0,
            "actual_billed_usd": billed_sum if final_usage_complete else None,
            "cost_provenance": mode_cost_provenance,
            "equiv_sonnet4_usd": round(sum(float(r.get("equiv_sonnet4_usd", 0.0)) for r in rows), 8),
            "equiv_gpt41_usd": round(sum(float(r.get("equiv_gpt41_usd", 0.0)) for r in rows), 8),
            "fail_open_count": sum(int(r.get("fail_open_count", 0)) for r in rows),
            "tap_ok_rate_pct": round((tap_ok / total_turns) * 100.0, 2) if total_turns else 0.0,
        }
        labels = {cache_label(r) for r in all_mode_rows}
        if len(labels) > 1:
            raise ValueError(f"{mode}: mixed cache lifetimes")
        item["cache_ttl"] = next(iter(labels), None)
        item.update(per_solved(passed, total_attempt_usd if all(map(priced, all_mode_rows)) else None,
                               item["total_attempt_wall_s"]))
        summary_by_mode[mode] = item
        csv_rows.append(item)

    overall_cost_provenance = (
        "proxy_priced"
        if any(
            float(r.get("actual_billed_usd", 0.0)) > 0.0
            for r in deduped
            if not r.get("transport_error", False)
        )
        else "unpriced_or_free_tier"
    )
    report = {
        "planned_tasks": effective_planned,
        "cost_provenance": overall_cost_provenance,
        "pass_denominator_note": _PASS_DENOMINATOR_NOTE,
        "latency_agg_note": _LATENCY_AGG_NOTE,
        "pricing_note": (
            "USD totals require complete priced usage for the requests they cover. "
            "proxy_priced indicates observed priced usage. "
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
    add_cache_ttl(p)
    p.add_argument("--driver", choices=("opencode-nvidia", "claude"), default="opencode-nvidia")
    p.add_argument("--model", default=None, help="Override model ID for selected driver.")
    p.add_argument("--modes", default="passthrough,safe,balanced")
    p.add_argument("--tasks", default="all", help="'all' or comma-separated task IDs.")
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--transfusion-bin", default="./transfusion")
    p.add_argument("--repair-bin", default="", help="Benchmark-only build used by modes ending in -repair.")
    p.add_argument("--jsonl", default="bench/results/eval_runs.jsonl")
    p.add_argument("--out-json", default="bench/results/bench3_agent_eval.json")
    p.add_argument("--out-csv", default="bench/results/bench3_agent_eval.csv")
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    model = args.model or DEFAULT_MODELS[args.driver]
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    if args.cache_ttl != "default" and args.driver != "claude":
        print("--cache-ttl requires the claude driver", file=sys.stderr)
        return 2
    if args.cache_ttl == "1h" and any(cache_label(dict(mode=m)) == "5m" for m in modes):
        print("--cache-ttl 1h conflicts with -5m modes", file=sys.stderr)
        return 2
    if not modes:
        print("Error: --modes must specify at least one mode", file=sys.stderr)
        return 2
    if any(m.endswith("-repair") for m in modes) and not args.repair_bin:
        print("-repair modes need --repair-bin", file=sys.stderr)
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

    if args.resume:
        truncated = _repair_jsonl_tail(jsonl_path)
        if truncated:
            print(f"Repaired {jsonl_path}: truncated {truncated} trailing partial bytes")
    existing_records = _load_jsonl(jsonl_path) if args.resume else []
    for rec in existing_records:
        expected = cache_label(dict(mode=rec["mode"])) if args.cache_ttl == "default" else args.cache_ttl
        if cache_label(rec) != expected:
            print("Cache lifetime differs from resume file. Use a separate JSONL.", file=sys.stderr)
            return 2
    completed: Set[Tuple[str, str, str, str]] = set()
    if args.resume:
        for rec in _dedupe_latest(existing_records, default_driver=args.driver, default_model=model):
            if not rec.get("transport_error", False):
                completed.add(_record_key(rec, default_driver=args.driver, default_model=model))

    jobs: List[Tuple[TaskSpec, str]] = []
    for idx, task in enumerate(selected_tasks):
        for mode in _interleaved_modes(idx, modes):
            if (task.task_id, mode, args.driver, model) in completed:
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
            cache_ttl=args.cache_ttl,
            repair_bin=args.repair_bin,
        )
        with lock:
            with jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            all_records.append(rec)
            if rec.get("transport_error", False):
                status = "TRANSPORT_ERR"
            elif rec.get("tampered_tests", False):
                status = "TAMPER_FAIL"
            else:
                status = "PASS" if rec.get("passed", False) else "FAIL"
            if rec.get("usage_complete"):
                cost_str = f"usd=${float(rec['actual_billed_usd']):.5f} (proxy_priced)"
            else:
                cost_str = "cost=unknown"
            print(
                f"[{rec.get('task_id', task.task_id)} | {mode:<11}] {status:<13} "
                f"turns={rec.get('turns', 0)} edits={rec.get('edit_calls', 0)}"
                f"(err={rec.get('failed_edit_calls', 0)}) "
                f"wall={float(rec.get('wall_time_s', 0.0)):.1f}s {cost_str}"
            )
        return rec

    if jobs:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            futs = [pool.submit(execute, job) for job in jobs]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    report, csv_rows = aggregate_results(
        all_records,
        modes,
        planned_tasks=len(selected_tasks),
        default_driver=args.driver,
        default_model=model,
    )
    _write_reports(out_json, out_csv, report, csv_rows)
    print(f"Wrote {out_json} and {out_csv} (cost_provenance={report['cost_provenance']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
