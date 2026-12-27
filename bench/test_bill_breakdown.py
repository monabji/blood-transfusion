import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import bill_breakdown as bb

RESULTS = Path(__file__).resolve().parent / "results"
TURNS = RESULTS / "bench2_cache_turns_anthropic.csv"
AUDIT_JSON = RESULTS / "bench2_cache_audit_anthropic.json"
EVAL = RESULTS / "bench3_agent_eval.csv"


def turn(cost, **changes):
    # Known part: 1M input + 1M read + 1M output = 0.10 + 0.01 + 0.50 = 0.61 USD.
    return {"driver": "claude", "mode": "safe", "turn": "1", "requests": "2",
            "api_input": "1000000", "api_cache_read": "1000000",
            "api_cache_write": "1000000", "api_output": "1000000",
            "ttft_ms": "300", "total_ms": "900", "cost_usd": str(cost),
            "tap_ok": "1", "http_errors": "0", **changes}


def eval_mode(**changes):
    # 1M of each token type, all writes at 1h: 0.10 + 0.01 + 0.20 + 0.50 = 0.81 USD.
    kinds = ("input", "cache_read", "cache_write", "output")
    return {"mode": "passthrough", "cost_provenance": "proxy_priced",
            "tap_ok_rate_pct": "100", "tasks_total": "24", "tasks_evaluated": "24",
            "transport_excluded": "0", "tasks_passed": "22", "avg_turns": "5",
            "avg_wall_time_s": "16", "median_ttft_ms": "600", "retries": "0",
            "total_attempt_wall_s": "400", "actual_billed_usd": "0.81",
            "total_attempt_actual_billed_usd": "0.81",
            **{f"total_api_{k}": "1000000" for k in kinds},
            **{f"total_attempt_api_{k}": "1000000" for k in kinds}, **changes}


class BreakdownTest(unittest.TestCase):
    def setUp(self):
        self.rates = bb.load_rates()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bb.main(["--turns", str(TURNS), "--eval", str(EVAL), *args])
        return code, out.getvalue(), err.getvalue()

    def test_rates_come_from_haiku_5_block(self):
        self.assertEqual(self.rates, {"input": 0.10, "read": 0.01, "write_5m": 0.125,
                                      "write_1h": 0.20, "output": 0.50})

    def test_wrong_model_rejected(self):
        for model in ("claude-haiku-4-5", "claude-haiku-5-50", "claude-sonnet-4", ""):
            with self.subTest(model), self.assertRaises(bb.BreakdownError):
                bb.load_rates(model)
        code, out, err = self.run_cli("--model", "gpt-5")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("unsupported model", err)

    def test_missing_pricing_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pricing.blood"
            path.write_text("namespace transfusion\n")
            with self.assertRaises(bb.BreakdownError):
                bb.load_rates(path=path)

    def test_write_ttl_mixes_accepted(self):
        for write in (0.125, 0.16, 0.20):  # all 5m, mixed, all 1h
            with self.subTest(write):
                mode = bb.summarize_turns([turn(0.61 + write)], self.rates)["safe"]
                self.assertAlmostEqual(mode["usd"]["write"], write)
                self.assertAlmostEqual(sum(mode["usd"].values()), mode["total"])

    def test_unreconciled_turns_rejected(self):
        bad = {"below 5m": turn(0.61 + 0.124), "above 1h": turn(0.61 + 0.201),
               "unpriced": turn(0), "nan": turn("nan"), "blank": turn(""),
               "driver": turn(0.81, driver="opencode-nvidia"),
               "tap": turn(0.81, tap_ok="0")}
        for name, row in bad.items():
            with self.subTest(name), self.assertRaises(bb.BreakdownError):
                bb.summarize_turns([row], self.rates)
        with self.assertRaises(bb.BreakdownError):
            bb.summarize_turns([turn(0.81), turn(0.81)], self.rates)

    def test_eval_guards(self):
        for changes in ({"cost_provenance": "unpriced_or_free_tier"},
                        {"actual_billed_usd": "0.5"}, {"tap_ok_rate_pct": "99"},
                        {"total_attempt_actual_billed_usd": "0.2"},
                        {"total_attempt_api_output": "1"}):
            with self.subTest(changes), self.assertRaises(bb.BreakdownError):
                bb.summarize_eval([eval_mode(**changes)], self.rates)

    def test_all_attempt_cost_stays_separate(self):
        row = eval_mode(total_attempt_actual_billed_usd="0.95")
        mode = bb.summarize_eval([row], self.rates)["passthrough"]
        for kind, usd in {"input": 0.10, "read": 0.01, "write": 0.20, "output": 0.50}.items():
            self.assertAlmostEqual(mode["usd"][kind], usd)
        self.assertAlmostEqual(sum(mode["usd"].values()), 0.81)
        self.assertEqual(mode["total"], 0.81)
        self.assertEqual(mode["attempt_total"], 0.95)

    def test_retry_and_wall_columns_are_optional(self):
        old = bb.summarize_turns([turn(0.81)], self.rates)
        self.assertIsNone(old["safe"]["wall_ms"])
        rows = [turn(0.81, wall_ms="1500"), turn(0.81, turn="2", wall_ms="2500")]
        new = bb.summarize_turns(rows, self.rates)
        self.assertEqual(new["safe"]["wall_ms"], 4000)
        rows[0]["wall_ms"] = ""  # partly recorded must not become a partial sum
        self.assertIsNone(bb.summarize_turns(rows, self.rates)["safe"]["wall_ms"])

        blank = eval_mode(retries="", total_attempt_wall_s="")
        full = eval_mode(mode="safe", retries="2", total_attempt_wall_s="61.5")
        evals = bb.summarize_eval([blank, full], self.rates)
        self.assertIsNone(evals["passthrough"]["retries"])
        text = bb.render(new, evals, self.rates)
        self.assertIn("| 4.0 s | 0 |", text)
        self.assertIn("| n/a | n/a | 0 |", text)
        self.assertIn("| 2 | 61.5 s | 0 |", text)
        with self.assertRaises(bb.BreakdownError):
            bb.summarize_eval([eval_mode(retries="-1")], self.rates)

    def test_recorded_results_reconcile_deterministically(self):
        # Expected modes, tokens and totals come from the runners' JSON, not the CSVs.
        audit = json.loads(AUDIT_JSON.read_text(encoding="utf-8"))["part_b"]
        summary = json.loads(EVAL.with_suffix(".json").read_text(encoding="utf-8"))["summary"]
        turns = {m: v["totals"] for m, v in audit.items()
                 if isinstance(v, dict) and "totals" in v}
        cases = (
            (bb.summarize_turns(bb.read_rows(TURNS), self.rates), turns, "api_", "cost_usd"),
            (bb.summarize_eval(bb.read_rows(EVAL), self.rates), summary,
             "total_api_", "actual_billed_usd"),
        )
        for modes, expected, prefix, cost in cases:
            self.assertEqual(list(modes), ["passthrough", "safe", "balanced", "aggressive"])
            self.assertEqual(list(modes), list(expected))
            for name, mode in modes.items():
                with self.subTest(prefix=prefix, mode=name):
                    want = expected[name]
                    self.assertEqual(mode["tokens"], {
                        "input": want[prefix + "input"], "read": want[prefix + "cache_read"],
                        "write": want[prefix + "cache_write"], "output": want[prefix + "output"]})
                    self.assertAlmostEqual(mode["total"], want[cost], places=9)
                    self.assertAlmostEqual(sum(mode["usd"].values()), want[cost], places=9)
                    self.assertAlmostEqual(
                        mode["usd"]["write"], mode["tokens"]["write"] * 0.20 / 1e6, places=7)
        first = self.run_cli()
        self.assertEqual(first[0], 0)
        self.assertEqual(first, self.run_cli())


if __name__ == "__main__":
    unittest.main()
