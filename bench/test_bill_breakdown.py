import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

import bill_breakdown as bb
from benchmark_controls import ATTEMPT_USAGE_RULE

RESULTS = Path(__file__).resolve().parent / "results"
TURNS = RESULTS / "bench2_cache_turns_anthropic.csv"
REQUESTS = RESULTS / "bench2_cache_requests_anthropic.json"
AUDIT_JSON = RESULTS / "bench2_cache_audit_anthropic.json"
EVAL = RESULTS / "bench3_agent_eval.csv"


def req(input=0, read=0, write_5m=0, write_1h=0, output=0):
    return dict(input=input, read=read, write_5m=write_5m, write_1h=write_1h, output=output)


# 60,000 and 100,001 prompt tokens: one request at each price.
REQS = [req(input=10_000, read=50_000, output=1000),
        req(input=1, read=90_000, write_5m=4000, write_1h=6000, output=2000)]
SHORT_USD = (10_000 * 0.10 + 50_000 * 0.01 + 1000 * 0.50) / 1e6
LONG_USD = (1 * 0.50 + 90_000 * 0.05 + 4000 * 0.625 + 6000 * 1.00 + 2000 * 2.50) / 1e6


def usage(reqs=REQS, turn=1, **changes):
    return {"safe": {turn: {"turn": turn, "requests": reqs, "claude_reported_usd": 0.02, **changes}}}


def turn(**changes):
    return {"driver": "claude", "mode": "safe", "turn": "1", "requests": "2",
            "api_input": "10001", "api_cache_read": "140000",
            "api_cache_write": "10000", "api_output": "3000",
            "ttft_ms": "300", "total_ms": "900", "cost_usd": "0.007",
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
            "attempt_usage_rule": ATTEMPT_USAGE_RULE, "attempt_usage_complete": "True",
            **{f"total_api_{k}": "1000000" for k in kinds},
            **{f"total_attempt_api_{k}": "1000000" for k in kinds}, **changes}


class BreakdownTest(unittest.TestCase):
    def setUp(self):
        self.rates, self.tier = bb.load_rates(), bb.load_tier()

    def turns(self, rows, requests=None):
        return bb.summarize_turns(rows, requests or usage(), self.rates, self.tier)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bb.main(["--turns", str(TURNS), "--requests", str(REQUESTS), "--eval", str(EVAL), *args])
        return code, out.getvalue(), err.getvalue()

    def test_rates_come_from_haiku_5_block(self):
        self.assertEqual(self.rates, {"input": 0.10, "read": 0.01, "write_5m": 0.125,
                                      "write_1h": 0.20, "output": 0.50})
        self.assertEqual(self.tier, (100_000, {"input": 0.50, "read": 0.05, "write_5m": 0.625,
                                               "write_1h": 1.00, "output": 2.50}))

    def test_threshold_is_exclusive_per_request_and_ignores_output(self):
        at = req(input=10_000, read=60_000, write_5m=10_000, write_1h=20_000, output=50_000)
        self.assertEqual(bb.prompt_tokens(at), 100_000)
        low = bb.request_cost(at, self.rates)
        self.assertAlmostEqual(bb.request_cost(at, self.rates, self.tier), low, places=12)
        for kind in ("input", "read", "write_5m", "write_1h"):
            over = {**at, kind: at[kind] + 1}
            with self.subTest(kind):
                self.assertAlmostEqual(bb.request_cost(over, self.rates, self.tier),
                                       5 * bb.request_cost(over, self.rates), places=12)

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
            with self.assertRaises(bb.BreakdownError):
                bb.load_tier(path=path)

    def test_turns_are_priced_per_request(self):
        mode = self.turns([turn()])["safe"]
        self.assertAlmostEqual(mode["total"], SHORT_USD + LONG_USD, places=12)
        self.assertAlmostEqual(sum(mode["usd"].values()), mode["total"], places=12)
        self.assertEqual((mode["over"], mode["largest"], mode["recorded"], mode["reported"]),
                         (1, 100_001, 0.007, 0.02))
        self.assertIsNone(self.turns([turn()], usage(claude_reported_usd=None))["safe"]["reported"])
        self.assertIn("| safe | 2 | 1 | 100,001 | $0.0070 |", "\n".join(bb.reprice_table({"safe": mode})))

    def test_unreconciled_turns_rejected(self):
        bad = {"input": turn(api_input="10002"), "read": turn(api_cache_read="1"),
               "write": turn(api_cache_write="9999"), "output": turn(api_output="0"),
               "requests": turn(requests="1"), "nan": turn(api_input="nan"),
               "blank": turn(cost_usd=""), "driver": turn(driver="opencode-nvidia"),
               "tap": turn(tap_ok="0"), "unrecorded turn": turn(turn="2")}
        for name, row in bad.items():
            with self.subTest(name), self.assertRaises(bb.BreakdownError):
                self.turns([row])
        with self.assertRaises(bb.BreakdownError):
            self.turns([turn(), turn()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "requests.json"
            for text in ("", "[]", '{"arms": 1}'):
                path.write_text(text)
                with self.subTest(text), self.assertRaises(bb.BreakdownError):
                    bb.read_requests(path)

    def test_eval_write_ttl_mixes_accepted(self):
        for write in (0.125, 0.16, 0.20):  # all 5m, mixed, all 1h
            with self.subTest(write):
                usd = str(0.61 + write)
                row = eval_mode(actual_billed_usd=usd, total_attempt_actual_billed_usd=usd)
                self.assertAlmostEqual(
                    bb.summarize_eval([row], self.rates)["passthrough"]["usd"]["write"], write)

    def test_eval_prompts_stay_below_the_threshold(self):
        bounds = bb.eval_prompt_bounds(RESULTS / "eval_runs.jsonl")
        self.assertEqual(list(bounds), ["passthrough", "safe", "balanced", "aggressive"])
        self.assertLess(max(bounds.values()), self.tier[0])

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

    def test_mixed_csv_reports_only_versioned_complete_attempts(self):
        rows = [
            eval_mode(total_attempt_actual_billed_usd="0.95"),
            eval_mode(mode="safe", attempt_usage_rule="", total_attempt_actual_billed_usd="19"),
            eval_mode(mode="balanced", attempt_usage_rule="unknown"),
            eval_mode(mode="aggressive", attempt_usage_complete="False",
                      total_attempt_actual_billed_usd=""),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mixed.csv"
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            code, output, errors = self.run_cli("--eval", str(path))
        self.assertEqual((code, errors), (0, ""))
        self.assertIn("| passthrough | 22/24 | 5.00 | 16.00 s | 600 ms | 0.950000 | 0.140000 |", output)
        for mode in ("safe", "balanced", "aggressive"):
            self.assertIn(f"| {mode} | 22/24 | 5.00 | 16.00 s | 600 ms | n/a | n/a | 0 | 400.0 s |", output)
        self.assertEqual(output.count("| 0.810000 | 100.0% |"), len(rows))

    def test_retry_and_wall_columns_are_optional(self):
        old = self.turns([turn()])
        self.assertIsNone(old["safe"]["wall_ms"])
        rows = [turn(wall_ms="1500"), turn(turn="2", wall_ms="2500")]
        both = {"safe": {**usage()["safe"], **usage(turn=2)["safe"]}}
        new = self.turns(rows, both)
        self.assertEqual(new["safe"]["wall_ms"], 4000)
        rows[0]["wall_ms"] = ""  # partly recorded must not become a partial sum
        self.assertIsNone(self.turns(rows, both)["safe"]["wall_ms"])

        blank = eval_mode(retries="", total_attempt_wall_s="")
        full = eval_mode(mode="safe", retries="2", total_attempt_wall_s="61.5")
        evals = bb.summarize_eval([blank, full], self.rates)
        self.assertIsNone(evals["passthrough"]["retries"])
        text = bb.render(new, evals, self.rates, self.tier)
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
            (self.turns(bb.read_rows(TURNS), bb.read_requests(REQUESTS)), turns, "api_", None),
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
                    if cost is None:  # stored at one flat rate, so only "untiered" matches it
                        self.assertAlmostEqual(mode["untiered"], want["cost_usd"], places=9)
                        continue
                    self.assertIsNone(mode["attempt_total"])
                    self.assertAlmostEqual(mode["total"], want[cost], places=9)
                    self.assertAlmostEqual(sum(mode["usd"].values()), want[cost], places=9)
                    self.assertAlmostEqual(
                        mode["usd"]["write"], mode["tokens"]["write"] * 0.20 / 1e6, places=7)
        # Claude Code priced the same requests itself. Both must agree on every turn.
        for arm, recorded in bb.read_requests(REQUESTS).items():
            for number, t in recorded.items():
                with self.subTest(arm=arm, turn=number):
                    cost = sum(bb.request_cost(q, self.rates, self.tier) for q in t["requests"])
                    self.assertAlmostEqual(cost, t["claude_reported_usd"], places=9)
        first = self.run_cli()
        self.assertEqual(first[0], 0)
        self.assertIn("observed final-attempt cost", first[1])
        self.assertEqual(first[1].count("| n/a | n/a | 0 |"), len(summary))
        self.assertEqual(first, self.run_cli())


if __name__ == "__main__":
    unittest.main()
