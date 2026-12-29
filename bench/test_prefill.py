import json
import unittest

from compare_prefill import prefill, summarize
from run_prefill import CASES, correct


class PrefillTests(unittest.TestCase):
    def test_grade_only_final_answer(self):
        def event(answer):
            return json.dumps(dict(type="result", result=answer)).encode()

        self.assertTrue(correct(event("```json\n[1, 2]\n```"), [1, 2]))
        self.assertFalse(correct(event("answer [1, 2]"), [1, 2]))
        self.assertFalse(correct(event("[2,1]"), [1, 2]))

    def test_followup_does_not_replace_large_prefill(self):
        streams = [dict(req_bytes=n, status=200, fail_open=0, tap_ok=1, ttft_ms=t,
                        api_input=2, api_cache_read=3, api_cache_write=4, api_output=5)
                   for n, t in [(80000, 700), (160000, 800), (161000, 900)]]
        row = dict(reads=3, streams=streams, usage=[
            dict(input=2, read=3, write_5m=1, write_1h=3, output=5)] * 3)
        self.assertEqual(prefill(row)["ttft_ms"], 800)
        streams[2]["api_output"] = 4
        with self.assertRaises(ValueError):
            prefill(row)

    def test_all_jobs_count_toward_cost_per_correct_answer(self):
        stream = dict(req_bytes=10, status=200, fail_open=0, tap_ok=1, ttft_ms=50, proxy_us=1,
                      api_input=2, api_cache_read=3, api_cache_write=4, api_output=5)
        rows = [dict(mode=mode, task=task, round=0, cache_ttl="5m", passed=i == 0,
                     reads=3, calls=3, seconds=4, totals=dict(cost_usd=.25, output=10),
                     streams=[stream] * 2,
                     usage=[dict(input=2, read=3, write_5m=4, write_1h=0, output=5)] * 2)
                for i, task in enumerate(CASES) for mode in ("passthrough", "balanced")]
        result = summarize(rows, 1)["balanced"]
        self.assertEqual(result["usd_per_solved_task"], .25 * len(CASES))
        self.assertEqual(result["wall_s_per_solved_task"], 4 * len(CASES))
        rows[0]["cache_ttl"] = "1h"
        with self.assertRaises(ValueError):
            summarize(rows, 1)

    def test_missing_arm_rejected(self):
        with self.assertRaises(ValueError):
            summarize([], 1)
