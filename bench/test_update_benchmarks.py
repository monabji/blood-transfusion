"""Offline unit tests for bench/update_benchmarks.py and bench/run_v3_ab.py."""
from contextlib import closing, redirect_stderr
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

import bench.run_v3_ab as run_v3_ab
import bench.update_benchmarks as ub


def _req(**overrides):
    base = {
        "status": 200,
        "api_input": 100,
        "api_cache_read": 900,
        "api_cache_write": 0,
        "api_output": 50,
        "cost_usd": 0.01,
        "saved_usd": 0.002,
        "ttft_ms": 400,
        "total_ms": 1200,
        "proxy_us": 250,
        "orig_est_tokens": 1200,
        "sent_est_tokens": 1000,
        "new_stripped_bytes": 800,
        "replayed_stripped_bytes": 0,
        "fail_open": 0,
        "tap_ok": 1,
    }
    base.update(overrides)
    return base


def _job(model="sonnet", task="py_01", arm="vanilla", solved=True, seconds=10.0,
         complete=True, requests=None, **extra):
    row = {
        "model": model,
        "task": task,
        "arm": arm,
        "solved": solved,
        "seconds": seconds,
        "complete": complete,
        "requests": [_req()] if requests is None else requests,
    }
    row.update(extra)
    return row


class TestUpdateBenchmarks(unittest.TestCase):
    def test_render_is_deterministic_and_clean(self):
        first = ub.render()
        second = ub.render()
        self.assertEqual(first, second)
        self.assertNotIn("NaN", first)
        self.assertNotIn("nan", first.lower().split())
        self.assertNotIn("Infinity", first)

        for heading in (
            "## At-a-Glance Scoreboard (By Model)",
            "## v3 Live Paired A/B Coding Benchmarks",
            "## Proxy Speed & Memory (`bench-spike` + Blood vs Node.js vs Python)",
            "## Prompt-Cache Prefix Integrity & Fail-Open Proof",
            "## Real-World Coding Spend Audit & Offline Replays",
            "## Prior Paired Studies (Consolidated Summary)",
            "## What Didn't Work (Honest Engineering Log)",
            "## Optimization Run Changelog",
        ):
            self.assertIn(heading, first)

        for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", first):
            if target.startswith(("http://", "https://", "#")):
                continue
            resolved = (ub.ROOT / target).resolve()
            self.assertTrue(resolved.exists(), f"broken link target in BENCHMARKS.md: {target}")

    def test_main_writes_deterministic_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_a = Path(tmp) / "a.md"
            out_b = Path(tmp) / "b.md"
            self.assertEqual(ub.main(["--out", str(out_a)]), 0)
            self.assertEqual(ub.main(["--out", str(out_b)]), 0)
            self.assertEqual(out_a.read_text(), out_b.read_text())

    def test_parse_spike_valid_and_latest_overwrite(self):
        text = "\n".join([
            "header line without timings",
            "bench-spike (200KB payload, n=500): p50=2us p95=5us p99=6us",
            "bench-phase3-cold-bal (n=50/50): p50=479µs p95=489µs p99=513µs",
            "bench-spike (200KB payload, n=500): p50=2us p95=3us p99=4us",
        ])
        parsed = ub.parse_spike(text)
        self.assertEqual(parsed["bench-spike"], {"p50_us": 2, "p95_us": 3, "p99_us": 4})
        self.assertEqual(parsed["bench-phase3-cold-bal"], {"p50_us": 479, "p95_us": 489, "p99_us": 513})

    def test_parse_spike_rejects_malformed_or_empty(self):
        with self.assertRaises(ValueError):
            ub.parse_spike("no timings here\n")
        with self.assertRaises(ValueError):
            ub.parse_spike("bench-bad: p50=abc p95=1us p99=2us\n")

    def test_audit_totals_filters_and_validates(self):
        raw = {
            "agents": [
                {"agent": "Claude Code", "sessions": 10, "requests": 100,
                 "unpriced_requests": 2, "cache_hit_pct": 94.5, "usd": 12.34, "secret": "drop"},
                {"agent": "UnknownAgent", "sessions": 1, "requests": 1,
                 "unpriced_requests": 0, "cache_hit_pct": 0.0, "usd": 0.0},
            ]
        }
        cleaned = ub.audit_totals(raw)
        self.assertEqual(len(cleaned["agents"]), 1)
        self.assertNotIn("secret", cleaned["agents"][0])
        self.assertEqual(cleaned["agents"][0]["agent"], "Claude Code")

        with self.assertRaises(ValueError):
            ub.audit_totals({"agents": [{"agent": "UnknownAgent"}]})
        with self.assertRaises(ValueError):
            ub.audit_totals({"agents": [
                {"agent": "Codex", "sessions": 1, "requests": 1,
                 "unpriced_requests": 0, "cache_hit_pct": float("nan"), "usd": 1.0}
            ]})

    def test_live_aggregation_incomplete_pairs_and_missing_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            sonnet_path = Path(tmp) / "v3_live_ab_sonnet.jsonl"
            sonnet_rows = [
                _job("sonnet", "t1", "vanilla", True, 12.0, True, [_req(cost_usd=0.10, proxy_us=100, ttft_ms=500)]),
                _job("sonnet", "t1", "transfusion", True, 10.0, True, [_req(cost_usd=0.08, proxy_us=300, ttft_ms=420)]),
                # Unmatched task (only vanilla recorded)
                _job("sonnet", "t2", "vanilla", True, 9.0, True, [_req(cost_usd=0.05)]),
            ]
            sonnet_path.write_text("\n".join(json.dumps(r) for r in sonnet_rows) + "\n")

            free_path = Path(tmp) / "v3_live_ab_flash-free.jsonl"
            free_rows = [
                _job("flash-free", "t1", "vanilla", True, 8.0, True, [_req(cost_usd=0.0)]),
                _job("flash-free", "t1", "transfusion", True, 7.0, True, [_req(cost_usd=None)]),
            ]
            free_path.write_text("\n".join(json.dumps(r) for r in free_rows) + "\n")

            unpriced_path = Path(tmp) / "v3_live_ab_gemini-helium.jsonl"
            unpriced_rows = [
                _job("gemini-helium", "t1", "vanilla", True, 5.0, True, [_req(cost_usd=0.0)]),
                _job("gemini-helium", "t1", "transfusion", False, 6.0, False,
                     [_req(status=500, tap_ok=0, api_output=0, cost_usd=0.0)]),
            ]
            unpriced_path.write_text("\n".join(json.dumps(r) for r in unpriced_rows) + "\n")

            live = ub.live_results([sonnet_path, free_path, unpriced_path])

            # Sonnet: 1 matched pair, 1 unmatched excluded
            s_van, s_tf, s_missing = live["sonnet"]
            self.assertEqual(s_van["n"], 1)
            self.assertEqual(s_tf["n"], 1)
            self.assertEqual(s_missing, 1)
            self.assertAlmostEqual(s_van["usd"], 0.10)
            self.assertAlmostEqual(s_tf["usd"], 0.08)
            self.assertEqual(ub.saving(s_van, s_tf), "20.0%")

            # Free model: USD stays None even with complete requests
            f_van, f_tf, f_missing = live["flash-free"]
            self.assertEqual(f_missing, 0)
            self.assertIsNone(f_van["usd"])
            self.assertIsNone(f_tf["usd"])
            self.assertEqual(ub.saving(f_van, f_tf), ub.DASH)

            # Unpriced / incomplete model: blanked metrics + note
            g_van, g_tf, _ = live["gemini-helium"]
            self.assertIsNone(g_van["usd"])
            self.assertFalse(g_tf["complete"])
            self.assertEqual(g_tf["hit"], ub.DASH)

            rendered = ub.live_table(live)
            self.assertNotIn("NaN", rendered)
            self.assertIn("Claude Sonnet 5.6 has 1 unmatched task(s) excluded.", rendered)
            self.assertIn("Gemini Helium has incomplete usage.", rendered)
            self.assertIn("-0.02000", rendered)

    def test_paired_rejects_duplicate_and_invalid_arm(self):
        with self.assertRaises(ValueError):
            ub.paired([_job(task="t1", arm="vanilla"), _job(task="t1", arm="vanilla")])
        with self.assertRaises(ValueError):
            ub.paired([_job(task="t1", arm="bogus")])

    def test_live_results_rejects_mixed_or_unknown_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "v3_live_ab_bad.jsonl"
            bad.write_text(json.dumps(_job(model="unknown")) + "\n")
            with self.assertRaises(ValueError):
                ub.live_results([bad])

            mixed = Path(tmp) / "v3_live_ab_mixed.jsonl"
            mixed.write_text("\n".join([
                json.dumps(_job(model="sonnet", task="t1", arm="vanilla")),
                json.dumps(_job(model="haiku", task="t1", arm="transfusion")),
            ]) + "\n")
            with self.assertRaises(ValueError):
                ub.live_results([mixed])

    def test_changelog_rendering_empty_and_sorted(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "run_changelog.jsonl"
            empty_out = ub.changelog(missing)
            self.assertIn("No optimization runs logged yet.", empty_out)

            entries = [
                {
                    "date": "2026-12-29T12:00:00+00:00",
                    "commit": "def5678",
                    "summary": "second | with pipe",
                    "spike_cold_bal_p95_us": 310,
                    "spike_warm_e2e_p95_us": 3,
                },
                {
                    "date": "2026-12-28T10:00:00+00:00",
                    "commit": "abc1234",
                    "summary": "first run",
                    "spike_cold_bal_p95_us": None,
                    "spike_warm_e2e_p95_us": None,
                },
            ]
            missing.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
            rendered = ub.changelog(missing)
            self.assertLess(rendered.index("abc1234"), rendered.index("def5678"))
            self.assertIn(r"second \| with pipe", rendered)
            self.assertIn(f"| abc1234 | first run | {ub.DASH} | {ub.DASH} |", rendered)
            self.assertIn("| def5678 | second \\| with pipe | 310 | 3 |", rendered)


class TestRunV3ABHelpers(unittest.TestCase):
    def test_pair_order_alternates(self):
        self.assertEqual(run_v3_ab.pair_order(0), ("vanilla", "transfusion"))
        self.assertEqual(run_v3_ab.pair_order(1), ("transfusion", "vanilla"))
        self.assertEqual(run_v3_ab.pair_order(2), ("vanilla", "transfusion"))
        self.assertEqual(run_v3_ab.pair_order(3), ("transfusion", "vanilla"))

    def test_default_tasks_balanced_and_valid(self):
        self.assertEqual(len(run_v3_ab.DEFAULT_TASKS), 12)
        self.assertEqual(len(set(run_v3_ab.DEFAULT_TASKS)), 12)
        langs = [run_v3_ab.get_task(tid).language for tid in run_v3_ab.DEFAULT_TASKS]
        self.assertEqual(langs.count("python"), 6)
        self.assertEqual(langs.count("node"), 6)

    def test_parse_args_defaults_and_validation(self):
        args = run_v3_ab.parse_args(["--model", "flash-free", "--limit", "3", "--resume", "--update-benchmarks"])
        self.assertEqual(args.model, "flash-free")
        self.assertEqual(len(args.tasks), 3)
        self.assertTrue(args.resume)
        self.assertTrue(args.update_benchmarks)
        self.assertEqual(args.out, run_v3_ab.ROOT / "bench/results/v3_live_ab_flash-free.jsonl")

        for bad_argv in (
            ["--limit", "0"],
            ["--timeout", "0"],
            ["--tasks", run_v3_ab.DEFAULT_TASKS[0], run_v3_ab.DEFAULT_TASKS[0]],
            ["--model", "not-a-model"],
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                run_v3_ab.parse_args(bad_argv)

    def test_agent_command_sonnet_autocompact_only_on_treatment(self):
        cmd_van, env_van = run_v3_ab.agent("sonnet", "vanilla", "http://127.0.0.1:9999", "Fix bug")
        cmd_tf, env_tf = run_v3_ab.agent("sonnet", "transfusion", "http://127.0.0.1:9999", "Fix bug")

        self.assertEqual(env_van["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9999")
        self.assertEqual(env_tf["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9999")
        self.assertEqual(env_tf["CLAUDE_CODE_PROMPT_CACHE_TTL"], "1h")
        self.assertNotIn("--autocompact", cmd_van)
        idx = cmd_tf.index("--autocompact")
        self.assertEqual(cmd_tf[idx + 1], "193000")
        for cmd in (cmd_van, cmd_tf):
            allowed_idx = cmd.index("--allowedTools")
            self.assertEqual(
                cmd[allowed_idx + 1:allowed_idx + 3],
                ["Bash(python3 -m unittest:*)", "Bash(node --test:*)"],
            )
            self.assertEqual(cmd[-2:], ["--", "Fix bug"])

    def test_agent_command_opencode_v2_tuning_only_on_treatment(self):
        for model, provider in (
            ("flash-free", "opencode"),
            ("ember-free", "opencode"),
            ("gemini-helium", "openrouter"),
        ):
            cmd_van, env_van = run_v3_ab.agent(model, "vanilla", "http://127.0.0.1:8888", "Fix bug")
            cmd_tf, env_tf = run_v3_ab.agent(model, "transfusion", "http://127.0.0.1:8888", "Fix bug")

            cfg_van = json.loads(env_van["OPENCODE_CONFIG_CONTENT"])
            cfg_tf = json.loads(env_tf["OPENCODE_CONFIG_CONTENT"])

            self.assertEqual(
                cfg_van["provider"][provider]["options"]["baseURL"],
                f"http://127.0.0.1:8888/up/{provider}/v1",
            )
            self.assertNotIn("tool_output", cfg_van)
            self.assertNotIn("compaction", cfg_van)
            self.assertEqual(cfg_tf["tool_output"], {"max_lines": 1000, "max_bytes": 32768})
            self.assertEqual(cfg_tf["compaction"], {"auto": True, "background": True})
            self.assertIn("--model", cmd_tf)
            self.assertEqual(cmd_tf[-1], "Fix bug")

    def test_telemetry_reads_numeric_fields_only_and_skips_count_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "run.sqlite"
            cols = ", ".join(f"{f} REAL" for f in run_v3_ab.FIELDS)
            with closing(sqlite3.connect(db)) as conn:
                conn.execute(f"CREATE TABLE requests (route TEXT, secret_prompt TEXT, {cols})")
                vals = [200, 10, 90, 0, 20, 0.01, 0.002, 300, 900, 150, 500, 400, 200, 0, 0, 1]
                placeholders = ", ".join(["?"] * (len(vals) + 2))
                conn.execute(f"INSERT INTO requests VALUES ({placeholders})",
                             ["anthropic.messages", "TOP_SECRET", *vals])
                conn.execute(f"INSERT INTO requests VALUES ({placeholders})",
                             ["anthropic.count_tokens", "SKIP", *vals])
                conn.execute(f"INSERT INTO requests VALUES ({placeholders})",
                             ["passthrough", "SKIP", *vals])
                conn.commit()

            rows = run_v3_ab.telemetry(db)
            self.assertEqual(len(rows), 1)
            self.assertEqual(set(rows[0].keys()), set(run_v3_ab.FIELDS))
            self.assertNotIn("secret_prompt", rows[0])


if __name__ == "__main__":
    unittest.main()
