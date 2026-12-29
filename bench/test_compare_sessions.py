import unittest

import compare_sessions as stats


class Comparison(unittest.TestCase):
    def test_nearest_rank_and_missing(self):
        self.assertEqual(stats.percentile(list(range(1, 21)), .95), 19)
        self.assertIsNone(stats.percentile([], .95))

    def test_first_output_excludes_followup_waits(self):
        turns = [dict(requests=[dict(ttft_ms=100), dict(ttft_ms=900)]),
                 dict(requests=[dict(ttft_ms=300)])]
        self.assertEqual(stats.latency(turns), dict(first_request_median_ms=200,
                         request_median_ms=300, cumulative_wait_ms=1300))
        for bad in ({}, {"ttft_ms": 0}, {"ttft_ms": None}):
            self.assertEqual(stats.latency(turns + [dict(requests=[bad])]), {})

    def test_no_writes(self):
        self.assertIsNone(stats.change([(0, 0)]))
        self.assertEqual(stats.change([(10, 5)] * 4, 100), dict(change=-.5, low=-.5, high=-.5))

    def test_unpaired_duplicate_and_mismatch(self):
        row = dict(key=("click", 1), arm="balanced", turns=[dict(fix="one")])
        self.assertEqual(stats.compare([row]), {})
        with self.assertRaisesRegex(ValueError, "duplicate"):
            stats.compare([row, row])
        with self.assertRaisesRegex(ValueError, "mismatched"):
            stats.compare([row, dict(row, arm="passthrough", turns=[dict(fix="two")])])
        with self.assertRaisesRegex(ValueError, "usage mismatch"):
            stats.compare([row, dict(row, arm="passthrough", turns=[dict(fix="one", tokens_match=False)])])


if __name__ == "__main__":
    unittest.main()
