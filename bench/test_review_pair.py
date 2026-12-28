import copy
import json
from pathlib import Path
import unittest

from review_pair import compare


class ReviewPairTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(Path(__file__).with_name("results").joinpath("compact", "long-haiku.json").read_text())

    def test_price_includes_all_turns_and_cached_input_has_its_own_denominator(self):
        left, right = compare(self.data, self.data, "passthrough")
        self.assertEqual((left["requests"], right["requests"]), (27, 39))
        self.assertEqual(right["hits"], 39)
        self.assertAlmostEqual(right["cached_pct"], 96.0837, places=4)
        self.assertAlmostEqual(right["usd"], .195185, places=6)
        self.assertEqual(right["output"], 4225)

    def test_mismatched_or_partial_attempts_cannot_be_compared(self):
        for field in ("model", "cache_ttl", "source_sha256", "python", "planned_turns"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(self.data, dict(self.data, **{field: None}))
        for field, value in (("tap_ok", 0), ("http_errors", 1), ("requests", []), ("turn", 9)):
            other = copy.deepcopy(self.data)
            next(run for run in other["runs"] if run["arm"] == "balanced")["turns"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(self.data, other)
