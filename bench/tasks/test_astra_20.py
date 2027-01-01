"""End-to-end offline qualification for Astra20. No agent credentials required."""
import ast
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from bench import run_astra20_ab as runner
from bench.run_agent_eval import _run_verification_tests
from bench.tasks import astra_20 as suite
from bench.tasks import catalog


def run_tests(task, root, hidden=False):
    cmd = task.test_cmd
    if hidden and task.language == "python":
        cmd = (*cmd, "tests.test_hidden")
    elif hidden:
        cmd = (*cmd, "test/hidden.test.js")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", NO_COLOR="1")
    for key in ("NODE_OPTIONS", "NODE_PATH", "PYTHONPATH", "FORCE_COLOR"):
        env.pop(key, None)
    start = time.monotonic()
    result = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=2)
    elapsed = time.monotonic() - start
    output = result.stdout + result.stderr
    if task.language == "python":
        count = int(re.search(r"Ran (\d+) tests?", output)[1])
        failures = len(re.findall(r"^FAIL: ", output, re.M))
        assert "ERROR:" not in output and "skipped=" not in output, output
    else:
        count = int(re.search(r"\btests (\d+)", output)[1])
        failures = int(re.search(r"\bfail (\d+)", output)[1])
        assert int(re.search(r"\bpass (\d+)", output)[1]) + failures == count, output
    assert result.returncode == (1 if failures else 0), output
    return count, failures, elapsed


class TestAstra20(unittest.TestCase):
    def test_order_and_isolation(self):
        self.assertEqual([t.task_id for t in suite.TASKS],
                         [f"{prefix}_{i:02d}" for i in range(1, 11) for prefix in ("py", "js")])
        self.assertEqual(len(catalog.TASKS), 24)
        self.assertEqual(len({t.prompt for t in suite.TASKS}), 20)
        self.assertEqual(len({t.primary_source for t in suite.TASKS}), 20)
        for task in suite.TASKS:
            self.assertIsInstance(task, catalog.TaskSpec)
            self.assertIs(task, catalog.get_task(task.task_id))
            self.assertEqual(task.language, "python" if task.task_id.startswith("py") else "node")
            self.assertTrue(task.files.keys().isdisjoint(task.hidden_tests))
            self.assertIn(" ".join(task.test_cmd), task.files["README.md"])
            self.assertIn(task.primary_source, task.reference_fix)

    def test_structure_and_dependencies(self):
        for task in suite.TASKS:
            with self.subTest(task=task.task_id):
                python = task.language == "python"
                files = {name: source for name, source in task.files.items()
                         if name.endswith((".py", ".js")) and not name.startswith(("tests/", "test/"))}
                self.assertEqual(len(files), 4)
                for name, source in files.items():
                    bounds = (400, 750) if name == task.primary_source else (150, 350)
                    self.assertTrue(bounds[0] <= len(source.splitlines()) <= bounds[1], name)
                content = task.files[task.fixture_path]
                lower, upper = (25, 50) if python else (30, 60)
                self.assertTrue(lower * 1024 <= len(content.encode()) <= upper * 1024)
                self.assertTrue(json.loads(content))
                if not python:
                    manifest = json.loads(task.files["package.json"])
                    self.assertFalse(manifest.get("dependencies") or manifest.get("devDependencies"))
                for name, source in {**task.files, **task.hidden_tests}.items():
                    if name.endswith(".py"):
                        allowed = sys.stdlib_module_names | {Path(p).stem for p in files}
                        for node in ast.walk(ast.parse(source)):
                            if isinstance(node, ast.Import):
                                for alias in node.names:
                                    self.assertIn(alias.name.split(".")[0], allowed)
                            if isinstance(node, ast.ImportFrom):
                                self.assertIn(node.module.split(".")[0], allowed)
                    if name.endswith(".js"):
                        for module in re.findall(r'require\("([^"]+)"\)', source):
                            self.assertTrue(module.startswith(("node:", "./", "../")), module)

    def test_materialization_and_grading(self):
        for task in suite.TASKS:
            with self.subTest(task=task.task_id), tempfile.TemporaryDirectory() as tmp:
                root = catalog.materialize_task(task.task_id, Path(tmp) / "agent")
                other = catalog.materialize_task(task.task_id, Path(tmp) / "repeat")
                for repo in (root, other):
                    self.assertEqual({p.relative_to(repo).as_posix(): p.read_bytes()
                                      for p in repo.rglob("*") if p.is_file()},
                                     {k: v.encode() for k, v in task.files.items()})
                visible, failures, before = run_tests(task, root)
                self.assertEqual(failures, 4)
                self.assertTrue(80 <= visible - failures <= 140)
                catalog.inject_hidden_tests(task.task_id, other)
                hidden, hidden_failures, _ = run_tests(task, other, hidden=True)
                self.assertGreaterEqual(hidden_failures, 2)
                self.assertGreaterEqual(hidden, 3)
                catalog.apply_reference_fix(task.task_id, root)
                start = time.monotonic()
                results = _run_verification_tests(task, root)
                verify = time.monotonic() - start
                self.assertEqual(results, (True, True, False, [task.primary_source], [], ""))
                self.assertLess(verify, 2)
                self.assertFalse(any((root / p).exists() for p in task.hidden_tests))
                catalog.apply_reference_fix(task.task_id, other)
                fixed, remaining, after = run_tests(task, other)
                self.assertEqual((fixed, remaining), (visible + hidden, 0))
                self.assertLess(max(before, after), 2)
                print(f"{task.task_id}: {visible - failures} passing, {failures} failing before, "
                      f"{fixed}/{fixed} fixed incl. {hidden} hidden, full grader {verify:.3f}s")

    def test_tamper_detection(self):
        for i, task in enumerate(suite.TASKS):
            with self.subTest(task=task.task_id), tempfile.TemporaryDirectory() as tmp:
                root = catalog.materialize_task(task.task_id, tmp)
                catalog.apply_reference_fix(task.task_id, root)
                rel = "tests/test_projection.py" if task.language == "python" else "test/policy.test.js"
                if i % 4 < 2:
                    (root / rel).write_text("")
                else:
                    (root / rel).unlink()
                # Pristine tests still run, but a changed suite can never score a pass.
                self.assertEqual(_run_verification_tests(task, root),
                                 (True, True, True, [task.primary_source], [rel], ""))


def job(cost=0.01, seconds=3, **overrides):
    request = dict(status=200, tap_ok=1, api_input=10, api_cache_read=80, api_cache_write=10,
                   api_output=5, cost_usd=cost, orig_est_tokens=120, sent_est_tokens=100,
                   proxy_us=60, ttft_ms=100, fail_open=0, **dict.fromkeys(runner.PASS_FIELDS, 5))
    request.update(overrides)
    return dict(seconds=seconds, rc=0, timeout=False, visible=True, hidden=True, tampered=False,
                complete=True, solved=True, requests=[request])


class TestRunner(unittest.TestCase):
    def test_isolation_and_medium_effort(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, OPENROUTER_API_KEY="offline"):
            root = Path(tmp)
            url = "http://127.0.0.1:1001"
            cmd, env = runner.agent("gemini-helium-medium", url, "fix", root, root / "state")
            self.assertIn("openrouter/google/gemini-helium#medium", cmd)
            self.assertEqual(cmd[-1], "fix")
            config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
            self.assertEqual(config["provider"]["openrouter"]["options"]["baseURL"], url + "/up/openrouter/v1")
            self.assertNotIn("tool_output", config)
            self.assertNotIn("compaction", config)
            self.assertEqual(env["HOME"], str(root / "state"))
            with patch.object(runner.v3, "_bwrap_available", return_value=True):
                cmd, env = runner.agent("luna-medium", url, "fix", root, root / "codex")
            self.assertEqual(cmd[0], "bwrap")
            self.assertEqual(cmd[cmd.index("-m") + 1:cmd.index("-m") + 4],
                             ["gpt-6-luna", "--effort", "medium"])
            self.assertIn("--ignore-user-config", cmd)
            self.assertNotIn("CODEX_HOME", env)
            self.assertIn(runner.v3.CODEX_UPSTREAM, runner.v3.proxy_cmd("tf", "db", "vanilla", "astra"))

    def test_metrics(self):
        a = job(cost=1, seconds=12)
        b = job(cost=0.5, seconds=9, ttft_ms=75, fail_open=1)
        result = runner.comparison([a], [b])
        self.assertEqual(result["delta"]["cost_usd_saved_pct"], 50)
        self.assertEqual(result["delta"]["wall_s_speedup_pct"], 25)
        self.assertEqual(result["delta"]["ttft_median_ms_speedup_pct"], 25)
        self.assertEqual(result["transfusion"]["fail_open"], 1)
        self.assertEqual(result["transfusion"]["cache_hit_pct"], 80)
        self.assertEqual(result["transfusion"]["estimated_tokens_trimmed"], 20)
        self.assertEqual(result["vanilla"]["pass_at_1"], "1/1")
        self.assertEqual(result["delta"]["saved_tools_bytes"], 0)
        per_arm = runner.stats([a, b, job(ttft_ms=20, proxy_us=560)])
        self.assertEqual(per_arm["ttft_median_ms"], 75)
        self.assertEqual(per_arm["ttft_p95_ms"], 100)
        self.assertEqual(per_arm["ttft_mean_ms"], 65)
        self.assertEqual(per_arm["proxy_p95_us"], 560)
        for incomplete in (job(cost=0), job(cost=None), job(tap_ok=0), job(api_output=0)):
            comparison = runner.comparison([a], [incomplete])
            self.assertIsNone(comparison["transfusion"]["cost_usd"])
            self.assertIsNone(comparison["delta"]["cost_usd_saved_pct"])

    def test_alternation_resume_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            out = Path(tmp) / "test.jsonl"
            argv = ["--suite", "astra20", "--model", "luna-medium", "--mode", "balanced",
                    "--out", str(out), "--binary", sys.executable, "--limit", "4"]
            with patch.object(runner, "attempt", side_effect=lambda *_: job()) as attempt:
                first = runner.run(runner.parse_args([*argv, "--max-usd", "0.015"]))
                self.assertEqual(first["matched_pairs"], 1)
                self.assertEqual(attempt.call_count, 2)
                runner.run(runner.parse_args([*argv, "--resume", "--max-usd", "0.015"]))
                self.assertEqual(attempt.call_count, 2)
                out.write_text(out.read_text().splitlines()[0] + "\n")
                result = runner.run(runner.parse_args([*argv, "--resume", "--concurrency", "2"]))
                self.assertEqual(result["matched_pairs"], 4)
                self.assertEqual(attempt.call_count, 9)
                self.assertEqual(result, json.loads(out.with_suffix(".summary.json").read_text()))
                rows = [json.loads(line) for line in out.read_text().splitlines()]
                for i, task in enumerate(suite.TASKS[:4]):
                    arms = [row["arm"] for row in rows if row["task"] == task.task_id]
                    self.assertEqual(tuple(arms), runner.v3.pair_order(i))
                with self.assertRaises(ValueError):
                    runner.run(runner.parse_args([*argv, "--resume", "--model", "gemini-helium-medium"]))

    def test_unpriced_resume_stops_and_unmatched_excluded(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            out = Path(tmp) / "test.jsonl"
            args = runner.parse_args(["--model", "luna-medium", "--out", str(out),
                                      "--binary", sys.executable, "--max-usd", "1"])
            with patch.object(runner, "attempt", side_effect=lambda *_: job(cost=0)) as attempt:
                runner.run(args)
                self.assertEqual(attempt.call_count, 2)
                args.resume = True
                out.write_text(out.read_text().splitlines()[0] + "\n")
                result = runner.run(args)
                self.assertEqual(attempt.call_count, 2)
                self.assertEqual(result["matched_pairs"], 0)
                self.assertIsNone(result["totals"]["vanilla"]["cost_usd"])


if __name__ == "__main__":
    unittest.main()
