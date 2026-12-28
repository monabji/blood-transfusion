import unittest

import compare_sessions as stats


class Comparison(unittest.TestCase):
    def test_nearest_rank_and_missing(self):
        self.assertEqual(stats.percentile(list(range(1, 21)), .95), 19)
        self.assertIsNone(stats.percentile([], .95))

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
