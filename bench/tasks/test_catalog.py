#!/usr/bin/env python3
"""Offline validator for the 24-task coding eval suite in bench/tasks/catalog.py.

Runnable both as `python3 bench/tasks/test_catalog.py` and via `python3 -m unittest`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Tuple

# Allow direct execution via `python3 bench/tasks/test_catalog.py`
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.tasks.catalog import (
    TASKS,
    TaskSpec,
    apply_reference_fix,
    inject_hidden_tests,
    materialize_task,
)


def _hidden_cmd(task: TaskSpec) -> Tuple[str, ...]:
    if task.language == "python":
        return ("python3", "-m", "unittest", "discover", "-s", "tests", "-p", "test_hidden*.py", "-v")
    return ("node", "--test", "--test-reporter=spec", "test/hidden.test.js")


def _run(cmd: Tuple[str, ...], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _source_files(root: Path, language: str) -> List[Path]:
    ext = ".py" if language == "python" else ".js"
    out: List[Path] = []
    for p in root.rglob(f"*{ext}"):
        rel = p.relative_to(root).parts
        if rel[0] in ("tests", "test", "fixtures"):
            continue
        out.append(p)
    return sorted(out)


def validate_task(task: TaskSpec) -> Dict[str, object]:
    issues: List[str] = []
    with tempfile.TemporaryDirectory(prefix=f"tf_eval_{task.task_id}_") as td:
        root = Path(td)
        materialize_task(task.task_id, root)

        # 1. Structure checks
        srcs = _source_files(root, task.language)
        if len(srcs) < 3:
            issues.append(f"expected >=3 source files, got {len(srcs)}")
        max_lines = max((len(p.read_text(encoding="utf-8").splitlines()) for p in srcs), default=0)
        if max_lines < 350 or max_lines > 500:
            issues.append(f"expected primary source 350-500 lines, max={max_lines}")
        fixture = root / task.fixture_path
        fixture_bytes = fixture.stat().st_size if fixture.exists() else 0
        if fixture_bytes < 16384:
            issues.append(f"expected fixture {task.fixture_path} >=16KB, got {fixture_bytes} bytes")
        if task.task_id == "py_04_csv_dialect" and fixture_bytes <= 20480:
            issues.append(f"expected CSV fixture >20KB, got {fixture_bytes} bytes")
        if task.task_id == "py_06_json_patch" and fixture_bytes <= 20480:
            issues.append(f"expected JSON fixture >20KB, got {fixture_bytes} bytes")
        if task.language == "node" and fixture_bytes <= 25600:
            issues.append(f"expected package-lock.json >25KB, got {fixture_bytes} bytes")
        for hrel in task.hidden_tests:
            if (root / hrel).exists():
                issues.append(f"hidden test {hrel} leaked into initial workspace")

        # Clean git init check
        gi = _run(("git", "init", "-q"), root)
        if gi.returncode != 0:
            issues.append(f"git init failed: {gi.stderr.strip()}")

        # 2. Buggy state must fail visible tests
        vis_buggy = _run(task.test_cmd, root)
        if vis_buggy.returncode == 0:
            issues.append("buggy visible tests unexpectedly PASSED")

        # 3. Buggy state must fail hidden tests (tested in a separate copy so initial workspace stays clean)
        with tempfile.TemporaryDirectory(prefix=f"tf_hid_{task.task_id}_") as hd:
            hroot = Path(hd)
            materialize_task(task.task_id, hroot)
            inject_hidden_tests(task.task_id, hroot)
            hid_buggy = _run(_hidden_cmd(task), hroot)
            if hid_buggy.returncode == 0:
                issues.append("buggy hidden tests unexpectedly PASSED")

        # 4. Fixed state must pass BOTH visible and hidden tests
        apply_reference_fix(task.task_id, root)
        vis_fixed = _run(task.test_cmd, root)
        if vis_fixed.returncode != 0:
            issues.append(f"fixed visible tests FAILED:\n{vis_fixed.stdout[-600:]}\n{vis_fixed.stderr[-600:]}")
        inject_hidden_tests(task.task_id, root)
        hid_fixed = _run(_hidden_cmd(task), root)
        if hid_fixed.returncode != 0:
            issues.append(f"fixed hidden tests FAILED:\n{hid_fixed.stdout[-600:]}\n{hid_fixed.stderr[-600:]}")

        return {
            "task_id": task.task_id,
            "lang": task.language,
            "src_files": len(srcs),
            "max_lines": max_lines,
            "fixture_kb": round(fixture_bytes / 1024.0, 1),
            "vis_buggy_rc": vis_buggy.returncode,
            "vis_fixed_rc": vis_fixed.returncode,
            "hid_fixed_rc": hid_fixed.returncode,
            "issues": issues,
        }


def run_all_validations() -> int:
    print(f"Validating {len(TASKS)} tasks...")
    header = f"{'Task ID':<24} {'Lang':<6} {'Src':>3} {'MaxL':>5} {'FixKB':>6} {'BugVis':>6} {'OkVis':>5} {'OkHid':>5}  Status"
    print(header)
    print("-" * len(header))
    failures: List[Dict[str, object]] = []
    for task in TASKS:
        res = validate_task(task)
        status = "PASS" if not res["issues"] else "FAIL"
        print(
            f"{res['task_id']:<24} {res['lang']:<6} {res['src_files']:>3} "
            f"{res['max_lines']:>5} {res['fixture_kb']:>6.1f} {res['vis_buggy_rc']:>6} "
            f"{res['vis_fixed_rc']:>5} {res['hid_fixed_rc']:>5}  {status}"
        )
        if res["issues"]:
            failures.append(res)

    print("-" * len(header))
    passed = len(TASKS) - len(failures)
    print(f"Summary: {passed}/{len(TASKS)} tasks passed all offline checks.")
    if failures:
        print("\nFailures:")
        for f in failures:
            print(f"  * {f['task_id']}:")
            for msg in f["issues"]:  # type: ignore[union-attr]
                print(f"      - {msg}")
        return 1
    return 0


class TestCatalogSuite(unittest.TestCase):
    def test_catalog_count_and_uniqueness(self) -> None:
        self.assertEqual(len(TASKS), 24)
        ids = [t.task_id for t in TASKS]
        self.assertEqual(len(ids), len(set(ids)))
        py_count = sum(1 for t in TASKS if t.language == "python")
        js_count = sum(1 for t in TASKS if t.language == "node")
        self.assertEqual(py_count, 12)
        self.assertEqual(js_count, 12)

    def test_all_tasks_offline(self) -> None:
        rc = run_all_validations()
        self.assertEqual(rc, 0, "One or more catalog tasks failed offline validation")


if __name__ == "__main__":
    raise SystemExit(run_all_validations())
