"""Offline checks for cache policy variants and request-weighted latency."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import generate_report
import run_agent_eval as runner


class AgentLatencyTests(unittest.TestCase):
    def test_cache_flag_stays_on_proxy_side(self):
        cmd = runner._build_agent_cmd("tf", "claude", "model", "balanced-5m", Path("db"), "prompt")
        self.assertIn("--mode=balanced", cmd)
        self.assertLess(cmd.index("--short-cache"), cmd.index("--"))
        self.assertNotIn("--short-cache", runner._build_agent_cmd(
            "tf", "claude", "model", "balanced", Path("db"), "prompt"))
        with self.assertRaises(ValueError):
            runner._build_agent_cmd("tf", "opencode-nvidia", "model", "safe-5m", Path("db"), "prompt")

    def test_effort_only_changes_the_requested_claude_invocation(self):
        args = ("tf", "claude", "model")
        cmd = runner._build_agent_cmd(*args, "balanced-5m-low", Path("db"), "prompt")
        self.assertIn("--mode=balanced", cmd)
        self.assertLess(cmd.index("--short-cache"), cmd.index("--"))
        i = cmd.index("--effort")
        self.assertGreater(i, cmd.index("claude"))
        self.assertEqual(cmd[i + 1], "low")
        self.assertEqual(cmd[:i] + cmd[i+2:], runner._build_agent_cmd(
            *args, "balanced-5m", Path("db"), "prompt"))
        with self.assertRaises(ValueError):
            runner._build_agent_cmd("tf", "opencode-nvidia", "model", "safe-low", Path("db"), "prompt")

    def test_resumed_retries_and_unsolved_jobs_are_charged_once(self):
        job = dict(mode="safe", task_id="a", cache_ttl="5m", turns=1, tap_ok_count=1,
                   attempts=1, cost_provenance="proxy_priced",
                   attempt_usage_rule=runner.ATTEMPT_USAGE_RULE, attempt_usage_complete=True,
                   total_attempt_actual_billed_usd=2, total_attempt_wall_s=10, passed=True)
        failed = dict(job, transport_error=True, passed=False, attempts=3,
                      total_attempt_actual_billed_usd=5, total_attempt_wall_s=16)
        rows = [failed, job, dict(job, task_id="b", passed=False), dict(failed, task_id="c")]
        report, csv = runner.aggregate_results(rows, ["safe"])
        item = report["summary"]["safe"]
        self.assertEqual(item, csv[0])
        self.assertEqual(item["retries"], 5)
        self.assertEqual(item["usd_per_solved_task"], 14)
        self.assertEqual(item["wall_s_per_solved_task"], 52)
        self.assertEqual(job["attempts"], 1)
        legacy = dict(failed)
        del legacy["attempt_usage_rule"]
        _, mixed = runner.aggregate_results([job, dict(legacy, task_id="b")], ["safe"])
        self.assertIsNone(mixed[0]["total_attempt_actual_billed_usd"])
        self.assertEqual(mixed[0]["tasks_passed"], 1)
        self.assertEqual(mixed[0]["total_attempt_wall_s"], 26)
        for incomplete in [legacy, dict(failed, attempt_usage_complete=False),
                           dict(failed, cost_provenance="unpriced_or_free_tier")]:
            _, csv = runner.aggregate_results([incomplete, job], ["safe"])
            self.assertIsNone(csv[0]["total_attempt_actual_billed_usd"])
            self.assertIsNone(csv[0]["usd_per_solved_task"])
            self.assertEqual(csv[0]["wall_s_per_solved_task"], 26)

    def test_all_inference_statuses_count_toward_billing_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "usage.sqlite"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("""
                    CREATE TABLE requests (
                        status INTEGER, route TEXT, cost_usd REAL, tap_ok INTEGER, api_input INTEGER,
                        api_cache_read INTEGER, api_cache_write INTEGER, api_output INTEGER,
                        orig_est_tokens INTEGER, sent_est_tokens INTEGER, new_stripped_bytes INTEGER,
                        replayed_stripped_bytes INTEGER, saved_logs_bytes INTEGER, saved_dedup_bytes INTEGER,
                        saved_junk_bytes INTEGER, saved_slicer_bytes INTEGER, saved_tools_bytes INTEGER,
                        proxy_us INTEGER, ttft_ms INTEGER, fail_open INTEGER, sse_events INTEGER
                    )
                """)
                conn.executemany("""
                    INSERT INTO requests (status, route, cost_usd, tap_ok, api_input, proxy_us, sse_events)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, [
                    (200, "anthropic.messages", 0.02, 1, 10, 10, 1),
                    (429, "anthropic.messages", 0.0, 1, 0, 90, 1),
                    (503, "anthropic.count_tokens", None, 0, 0, 90, 0),
                    (503, "passthrough", None, 0, 0, 90, 0),
                ])
                conn.commit()
                metrics, transient = runner.extract_db_telemetry(db)
                self.assertTrue(transient)
                self.assertFalse(metrics["usage_complete"])
                self.assertEqual(metrics["actual_billed_usd"], 0.02)
                conn.execute("UPDATE requests SET cost_usd = 0.03, api_input = 20 WHERE status = 429")
                conn.commit()
                metrics, transient = runner.extract_db_telemetry(db)
                self.assertTrue(transient)
                self.assertTrue(metrics["usage_complete"])
                self.assertEqual(metrics["actual_billed_usd"], 0.05)
                self.assertEqual(metrics["api_input"], 30)
                self.assertEqual(metrics["turns"], 1)
                self.assertEqual(metrics["request_proxy_us"], [10])
                conn.execute("DELETE FROM requests WHERE status = 200")
                conn.commit()
                metrics, _ = runner.extract_db_telemetry(db)
                self.assertTrue(metrics["usage_complete"])
                self.assertEqual(metrics["turns"], 0)
                self.assertEqual(metrics["actual_billed_usd"], 0.03)

    def test_incomplete_costs_and_deltas_are_suppressed_in_report(self):
        base = dict(mode="passthrough", task_id="a", turns=1, tap_ok_count=1,
                    attempts=1, cost_provenance="proxy_priced",
                   attempt_usage_rule=runner.ATTEMPT_USAGE_RULE, attempt_usage_complete=False,
                    actual_billed_usd=2, usage_complete=False, total_attempt_actual_billed_usd=2,
                    total_attempt_wall_s=10, passed=True)
        safe = dict(base, mode="safe", attempt_usage_complete=True, usage_complete=True,
                    actual_billed_usd=1, total_attempt_actual_billed_usd=1)
        result, csv = runner.aggregate_results([base, safe], ["passthrough", "safe"])
        self.assertIsNone(csv[0]["total_attempt_actual_billed_usd"])
        self.assertIsNone(result["runs"][0]["total_attempt_actual_billed_usd"])
        self.assertIsNone(csv[0]["actual_billed_usd"])
        self.assertIsNone(csv[0]["usd_per_solved_task"])
        self.assertEqual(csv[1]["total_attempt_actual_billed_usd"], 1)
        # The old coverage flag could be true after a priced 200 and unpriced 429.
        legacy = dict(base, attempt_usage_complete=True, usage_complete=True)
        del legacy["attempt_usage_rule"]
        summary = result["summary"]["passthrough"]
        summary.update(legacy, usd_per_solved_task=2, wall_s_per_solved_task=10)
        result["runs"][0] = legacy
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_path = root / "bench3_agent_eval.json"
            report_path.write_text(json.dumps(result))
            md = generate_report.build_report(root, root, root / "out.md")
            # A versioned summary cannot override an unversioned contributing row.
            del result["runs"][1]["attempt_usage_rule"]
            report_path.write_text(json.dumps(result))
            mixed_md = generate_report.build_report(root, root, root / "out.md")
        self.assertIn("| Safe | n/a | n/a | n/a |", mixed_md)
        retry_table = md.split("### Cost and Time Including Retries", 1)[1].split("\n\n", 2)[1]
        self.assertIn("| Passthrough | n/a | n/a | n/a |", retry_table)
        self.assertIn("| Safe | $1.0000 | n/a | $0.0000 |", retry_table)
        self.assertIn("Observed final-attempt USD", md)
        self.assertIn("$2.0000", md)
        self.assertNotIn("$2.00000000", md)
        self.assertIn("| Passthrough | default | 1 | n/a | 10.000 |", md)

    def test_cache_policy_conflicts_rejected_before_execution(self):
        self.assertEqual(runner.main(["--cache-ttl", "5m"]), 2)
        self.assertEqual(runner.main(["--driver", "claude", "--cache-ttl", "1h",
                                      "--modes", "balanced-5m-low"]), 2)

    def test_latency_pools_requests_and_counts_missing_streams(self):
        rows = [
            dict(mode="safe", task_id="a", request_proxy_us=[100] * 20, stream_ttft_ms=[90, 0, 100]),
            dict(mode="safe", task_id="b", request_proxy_us=[5000], stream_ttft_ms=[800]),
        ]
        report, _ = runner.aggregate_results(rows, ["safe", "balanced"])
        safe = report["summary"]["safe"]
        self.assertEqual(safe["request_samples"], 21)
        self.assertEqual(safe["request_p95_proxy_us"], 100)
        self.assertEqual(safe["stream_samples"], 4)
        self.assertEqual(safe["streams_timed"], 3)
        self.assertEqual(safe["stream_median_ttft_ms"], 100)
        self.assertIsNone(report["summary"]["balanced"]["stream_median_ttft_ms"])

class PairedComparisonTests(unittest.TestCase):
    def baseline(self):
        return dict(driver="claude", model="test", task_id="one", cost_provenance="proxy_priced",
                    transport_error=False, fail_open_count=0, tap_ok_count=2, turns=2, attempts=1,
                    attempt_usage_rule=runner.ATTEMPT_USAGE_RULE, attempt_usage_complete=True,
                    actual_billed_usd=1.5, total_attempt_actual_billed_usd=2,
                    total_attempt_wall_s=10, mode="a", passed=True)

    def test_failed_tasks_stay_in_cost_and_missing_pairs_are_rejected(self):
        from compare_agent_runs import paired

        base = self.baseline()
        variant = dict(base, mode="b", passed=False, total_attempt_actual_billed_usd=1)
        result = paired([base, variant], "a", "b", 1)
        self.assertEqual(result["cost_change_pct"], -50)
        self.assertEqual(result["cost_change_bootstrap_95_pct"], [-50, -50])
        self.assertEqual(result["cheaper_tasks"], 1)
        self.assertEqual(result["lost"], ["one"])
        self.assertFalse(result["matched_cache_ttl"])
        self.assertIsNone(result["variant_metrics"]["usd_per_solved_task"])
        self.assertIsNone(result["variant_metrics"]["wall_s_per_solved_task"])
        self.assertEqual(result["baseline_metrics"]["usd_per_solved_task"], 2)
        matched = paired([dict(r, cache_ttl="5m") for r in (base, variant)], "a", "b", 1)
        self.assertTrue(matched["matched_cache_ttl"])
        for invalid in [dict(variant, task_id="two"), dict(variant, fail_open_count=1),
                        dict(variant, transport_error=True), dict(variant, model="other")]:
            with self.assertRaises(ValueError):
                paired([base, invalid], "a", "b", 1)

    def test_legacy_artifact_preserves_observed_cost_wall_and_correctness(self):
        from compare_agent_runs import paired

        legacy = self.baseline()
        del legacy["attempt_usage_rule"]
        variant = dict(legacy, mode="b", actual_billed_usd=1, total_attempt_wall_s=12, passed=False)
        result = paired([legacy, variant], "a", "b", 1)
        for key in ("cost_change_pct", "cost_change_bootstrap_95_pct", "cheaper_tasks"):
            self.assertIsNone(result[key])
        for arm, observed in (("baseline_metrics", 1.5), ("variant_metrics", 1)):
            self.assertIsNone(result[arm]["total_attempt_actual_billed_usd"])
            self.assertIsNone(result[arm]["usd_per_solved_task"])
            self.assertEqual(result[arm]["observed_final_attempt_usd"], observed)
        self.assertEqual(result["baseline_metrics"]["wall_s_per_solved_task"], 10)
        self.assertEqual(result["wall_change_pct"], 20)
        self.assertEqual(result["lost"], ["one"])

    def test_mixed_coverage_hides_only_incomplete_arm_cost_and_paired_cost_metrics(self):
        from compare_agent_runs import paired

        base = self.baseline()
        second = dict(base, task_id="two")
        variant = dict(base, mode="b")
        for coverage in (dict(attempt_usage_rule="unknown"), dict(attempt_usage_complete=False),
                         dict(total_attempt_actual_billed_usd=None)):
            incomplete = dict(second, mode="b", **coverage)
            result = paired([base, second, variant, incomplete], "a", "b", 2)
            self.assertEqual(result["baseline_metrics"]["total_attempt_actual_billed_usd"], 4)
            self.assertEqual(result["baseline_metrics"]["usd_per_solved_task"], 2)
            self.assertIsNone(result["variant_metrics"]["total_attempt_actual_billed_usd"])
            self.assertIsNone(result["variant_metrics"]["usd_per_solved_task"])
            self.assertIsNone(result["cost_change_pct"])
            self.assertIsNone(result["cost_change_bootstrap_95_pct"])
            self.assertIsNone(result["cheaper_tasks"])
