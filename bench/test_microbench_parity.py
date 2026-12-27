import unittest
from copy import deepcopy

from run_microbench import check_measured_runs


class MeasuredParityTest(unittest.TestCase):
    def setUp(self):
        row = dict(id="a", sha256="a" * 64, orig_bytes=10, sent_bytes=8,
                   fail_open=False, passes=["logs"])
        report = dict(corpus_count=2, deterministic=True, determinism_mismatches=0,
                      fail_open_count=0, per_payload=[row, dict(row, id="b")])
        self.runs = {name: deepcopy(report) for name in ("blood", "node", "python")}

    def check(self):
        check_measured_runs("balanced", self.runs, ["a", "b"])

    def test_reordered_reports(self):
        self.runs["node"]["per_payload"].reverse()
        self.check()

    def test_same_byte_count_different_content(self):
        self.runs["python"]["per_payload"][1]["sha256"] = "b" * 64
        self.assertRaisesRegex(ValueError, "balanced/python.*for b", self.check)

    def test_duplicate_id_even_when_all_engines_agree(self):
        for report in self.runs.values():
            report["per_payload"][1]["id"] = "a"
        self.assertRaisesRegex(ValueError, "duplicate", self.check)

    def test_fail_open_even_when_bytes_match(self):
        self.runs["blood"]["fail_open_count"] = 1
        self.assertRaisesRegex(ValueError, "fail-open", self.check)
