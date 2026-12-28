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
    get_task,
    inject_hidden_tests,
    materialize_task,
)


def _hidden_cmd(task: TaskSpec) -> Tuple[str, ...]:
    if task.language == "python":
        return ("python3", "-m", "unittest", "discover", "-s", "tests", "-p", "test_hidden*.py", "-v")
    return ("node", "--test", "--test-reporter=spec", "test/hidden.test.js")


def _run(cmd: Tuple[str, ...], cwd: Path) -> Tuple[int, str, str, bool]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or "", False
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        return -1, out, err, True


def _source_files(root: Path, language: str) -> List[Path]:
    ext = ".py" if language == "python" else ".js"
    out: List[Path] = []
    for p in root.rglob(f"*{ext}"):
        rel = p.relative_to(root).parts
        if rel[0] in ("tests", "test", "fixtures"):
            continue
        out.append(p)
    return sorted(out)


def _check_no_leakage(task: TaskSpec, root: Path, issues: List[str]) -> None:
    overlap = set(task.files) & set(task.hidden_tests)
    if overlap:
        issues.append(f"hidden_tests overlap task.files: {sorted(overlap)}")

    hidden_contents = {
        hrel: content.strip()
        for hrel, content in task.hidden_tests.items()
        if content.strip()
    }
    for hrel in task.hidden_tests:
        if (root / hrel).exists():
            issues.append(f"hidden test {hrel} leaked into initial workspace")

    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        stripped = text.strip()
        for hrel, hcontent in hidden_contents.items():
            if stripped and stripped == hcontent:
                issues.append(f"hidden test content from {hrel} leaked into {rel}")

    for rel_path, spec in task.reference_fix.items():
        target = root / rel_path
        if not target.exists():
            continue
        content = target.read_text(encoding="utf-8")
        if isinstance(spec, str):
            if content == spec:
                issues.append(f"reference_fix content leaked into {rel_path}")
        elif not callable(spec):
            for old, new in spec:
                if old != new and old not in content and new in content:
                    issues.append(f"reference_fix snippet already present in {rel_path}")


def validate_task(task: TaskSpec) -> Dict[str, object]:
    issues: List[str] = []
    vis_buggy_rc = -1
    hid_buggy_rc = -1
    vis_fixed_rc = -1
    hid_fixed_rc = -1
    with tempfile.TemporaryDirectory(prefix=f"tf_eval_{task.task_id}_") as td:
        root = Path(td)
        materialize_task(task.task_id, root)

        # 1. Structure checks
        srcs = _source_files(root, task.language)
        if len(srcs) < 3:
            issues.append(f"expected >=3 source files, got {len(srcs)}")
        max_lines = max((len(p.read_text(encoding="utf-8").splitlines()) for p in srcs), default=0)
        primary_path = root / task.primary_source
        primary_lines = (
            len(primary_path.read_text(encoding="utf-8").splitlines())
            if primary_path.exists()
            else 0
        )
        if not primary_path.exists():
            issues.append(f"primary source {task.primary_source} missing from workspace")
        elif primary_lines < 350 or primary_lines > 500:
            issues.append(
                f"expected primary source {task.primary_source} 350-500 lines, got {primary_lines}"
            )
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
        _check_no_leakage(task, root, issues)

        # Clean git init check
        gi_rc, _, gi_err, gi_to = _run(("git", "init", "-q"), root)
        if gi_to:
            issues.append("git init timed out")
        elif gi_rc != 0:
            issues.append(f"git init failed: {gi_err.strip()}")

        # 2. Buggy state must fail visible tests
        vis_buggy_rc, _, _, vis_buggy_to = _run(task.test_cmd, root)
        if vis_buggy_to:
            issues.append("buggy visible tests timed out")
        elif vis_buggy_rc == 0:
            issues.append("buggy visible tests unexpectedly PASSED")

        # 3. Buggy state must fail hidden tests (tested in a separate copy so initial workspace stays clean)
        with tempfile.TemporaryDirectory(prefix=f"tf_hid_{task.task_id}_") as hd:
            hroot = Path(hd)
            materialize_task(task.task_id, hroot)
            inject_hidden_tests(task.task_id, hroot)
            hid_buggy_rc, _, _, hid_buggy_to = _run(_hidden_cmd(task), hroot)
            if hid_buggy_to:
                issues.append("buggy hidden tests timed out")
            elif hid_buggy_rc == 0:
                issues.append("buggy hidden tests unexpectedly PASSED")

        # 4. Fixed state must pass BOTH visible and hidden tests
        apply_reference_fix(task.task_id, root)
        vis_fixed_rc, vf_out, vf_err, vis_fixed_to = _run(task.test_cmd, root)
        if vis_fixed_to:
            issues.append("fixed visible tests timed out")
        elif vis_fixed_rc != 0:
            issues.append(f"fixed visible tests FAILED:\n{vf_out[-600:]}\n{vf_err[-600:]}")
        inject_hidden_tests(task.task_id, root)
        hid_fixed_rc, hf_out, hf_err, hid_fixed_to = _run(_hidden_cmd(task), root)
        if hid_fixed_to:
            issues.append("fixed hidden tests timed out")
        elif hid_fixed_rc != 0:
            issues.append(f"fixed hidden tests FAILED:\n{hf_out[-600:]}\n{hf_err[-600:]}")

        return {
            "task_id": task.task_id,
            "lang": task.language,
            "src_files": len(srcs),
            "primary_lines": primary_lines,
            "max_lines": max_lines,
            "fixture_kb": round(fixture_bytes / 1024.0, 1),
            "vis_buggy_rc": vis_buggy_rc,
            "buggy_hidden_rc": hid_buggy_rc,
            "vis_fixed_rc": vis_fixed_rc,
            "hid_fixed_rc": hid_fixed_rc,
            "issues": issues,
        }


def run_all_validations() -> int:
    print(f"Validating {len(TASKS)} tasks...")
    header = (
        f"{'Task ID':<24} {'Lang':<6} {'Src':>3} {'PriL':>5} {'MaxL':>5} "
        f"{'FixKB':>6} {'BugVis':>6} {'BugHid':>6} {'OkVis':>5} {'OkHid':>5}  Status"
    )
    print(header)
    print("-" * len(header))
    failures: List[Dict[str, object]] = []
    for task in TASKS:
        try:
            res = validate_task(task)
        except subprocess.TimeoutExpired:
            res = {
                "task_id": task.task_id,
                "lang": task.language,
                "src_files": 0,
                "primary_lines": 0,
                "max_lines": 0,
                "fixture_kb": 0.0,
                "vis_buggy_rc": -1,
                "buggy_hidden_rc": -1,
                "vis_fixed_rc": -1,
                "hid_fixed_rc": -1,
                "issues": ["validation timed out"],
            }
        status = "PASS" if not res["issues"] else "FAIL"
        print(
            f"{res['task_id']:<24} {res['lang']:<6} {res['src_files']:>3} "
            f"{res['primary_lines']:>5} {res['max_lines']:>5} {res['fixture_kb']:>6.1f} "
            f"{res['vis_buggy_rc']:>6} {res['buggy_hidden_rc']:>6} "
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

    def test_csv_refactor_grader_uses_pristine_golden_fixtures(self) -> None:
        from bench.run_agent_eval import _run_verification_tests

        task = get_task("repo_refactor_csv")
        for rel in ("results/bench1_latency_by_bucket.csv", "results/bench1_pass_attribution.csv"):
            for change in ("edit", "delete"):
                with self.subTest(path=rel, change=change), tempfile.TemporaryDirectory() as tmp:
                    root = materialize_task(task.task_id, tmp)
                    apply_reference_fix(task.task_id, root)
                    if change == "edit":
                        (root / rel).write_text("candidate output\n", encoding="utf-8")
                    else:
                        (root / rel).unlink()
                    visible, hidden, tampered, overlaid, paths, error = _run_verification_tests(task, root)
                    self.assertTrue(visible and hidden, error)
                    self.assertTrue(tampered)
                    self.assertEqual(paths, [rel])
                    self.assertEqual(overlaid, [task.primary_source])


if __name__ == "__main__":
    raise SystemExit(run_all_validations())
