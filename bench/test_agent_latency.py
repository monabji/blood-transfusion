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
