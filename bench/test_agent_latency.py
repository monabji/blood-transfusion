"""Offline checks for cache policy variants and request-weighted latency."""

import unittest
from pathlib import Path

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
                   attempts=1, cost_provenance="proxy_priced", attempt_usage_complete=True,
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
        for incomplete in [dict(failed, attempt_usage_complete=False),
                           dict(failed, cost_provenance="unpriced_or_free_tier")]:
            _, csv = runner.aggregate_results([incomplete, job], ["safe"])
            self.assertIsNone(csv[0]["usd_per_solved_task"])
            self.assertEqual(csv[0]["wall_s_per_solved_task"], 26)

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
    def test_failed_tasks_stay_in_cost_and_missing_pairs_are_rejected(self):
        from compare_agent_runs import paired

        base = dict(driver="claude", model="test", task_id="one", cost_provenance="proxy_priced",
                    transport_error=False, fail_open_count=0, tap_ok_count=2, turns=2,
                    total_attempt_actual_billed_usd=2, total_attempt_wall_s=10, mode="a", passed=True)
        variant = dict(base, mode="b", passed=False, total_attempt_actual_billed_usd=1)
        result = paired([base, variant], "a", "b", 1)
        self.assertEqual(result["cost_change_pct"], -50)
        self.assertEqual(result["lost"], ["one"])
        self.assertFalse(result["matched_cache_ttl"])
        self.assertIsNone(result["variant_metrics"]["usd_per_solved_task"])
        self.assertIsNone(result["variant_metrics"]["wall_s_per_solved_task"])
        self.assertEqual(result["baseline_metrics"]["usd_per_solved_task"], 2)
        matched = paired([dict(r, cache_ttl="5m") for r in (base, variant)], "a", "b", 1)
        self.assertTrue(matched["matched_cache_ttl"])
        for invalid in [dict(variant, task_id="two"), dict(variant, tap_ok_count=1),
                        dict(variant, transport_error=True), dict(variant, model="other")]:
            with self.assertRaises(ValueError):
                paired([base, invalid], "a", "b", 1)
