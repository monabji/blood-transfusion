"""Offline unit tests for bench/update_benchmarks.py and bench/run_v3_ab.py."""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import threading
import unittest
from unittest import mock

import bench.run_agent_eval as run_agent_eval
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

    def test_new_paid_models_and_pass_attribution_with_old_jsonl_compat(self):
        self.assertEqual(ub.NAMES["opus"], "Claude Opus 5.6")
        self.assertEqual(ub.NAMES["astra"], "GPT-6.3 Astra")
        self.assertEqual(ub.NAMES["deepseek"], "DeepSeek v4.1 Flash")
        self.assertEqual(ub.NAMES["ember"], "Muse Ember 1.1")
        self.assertEqual(ub.NAMES["flash-free"], "DeepSeek v4.1 Flash / Free")
        self.assertEqual(ub.NAMES["ember-free"], "Muse Ember 1.1 Free")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            paths = []

            # Old JSONL row missing prep_us, store_wait_us, saved_*_bytes, saved_cache_usd
            old_sonnet = tmp_dir / "v3_live_ab_sonnet.jsonl"
            old_sonnet.write_text("\n".join(json.dumps(r) for r in [
                _job("sonnet", "t1", "vanilla", True, 12.0, True, [_req(cost_usd=0.20, proxy_us=120)]),
                _job("sonnet", "t1", "transfusion", True, 11.0, True, [_req(cost_usd=0.18, proxy_us=260)]),
            ]) + "\n")
            paths.append(old_sonnet)

            # New JSONL rows with full attribution & latency breakdown for opus, astra, deepseek, ember
            for model, van_usd, tf_usd, logs_b, slicer_b in (
                ("opus", 0.50, 0.40, 4096, 12000),
                ("astra", 0.25, 0.20, 2048, 8000),
                ("deepseek", 0.04, 0.03, 1024, 3000),
                ("ember", 0.05, 0.04, 512, 1500),
            ):
                p = tmp_dir / f"v3_live_ab_{model}.jsonl"
                rows = [
                    _job(model, "t1", "vanilla", True, 15.0, True, [
                        _req(cost_usd=van_usd, proxy_us=110, prep_us=20, store_wait_us=0,
                             saved_logs_bytes=0, saved_dedup_bytes=0, saved_junk_bytes=0,
                             saved_slicer_bytes=0, saved_tools_bytes=0, saved_system_bytes=0,
                             saved_cache_usd=0.0),
                    ]),
                    _job(model, "t1", "transfusion", True, 14.0, True, [
                        _req(cost_usd=tf_usd, proxy_us=310, prep_us=180, store_wait_us=25,
                             saved_logs_bytes=logs_b, saved_dedup_bytes=640, saved_junk_bytes=128,
                             saved_slicer_bytes=slicer_b, saved_tools_bytes=256, saved_system_bytes=64,
                             saved_cache_usd=0.005),
                    ]),
                ]
                p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
                paths.append(p)

            live = ub.live_results(paths)
            for model in ("opus", "astra", "deepseek", "ember"):
                a, b, missing = live[model]
                self.assertEqual(missing, 0)
                self.assertIsNotNone(a["usd"])
                self.assertIsNotNone(b["usd"])
                self.assertEqual(b["prep_p95"], 180)
                self.assertEqual(b["store_wait_p95"], 25)
                self.assertAlmostEqual(b["saved_cache_usd"], 0.005)

            # Backward compat on old sonnet rows missing new fields
            s_a, s_b, _ = live["sonnet"]
            self.assertEqual(s_a["prep_p95"], ub.DASH)
            self.assertEqual(s_b["prep_p95"], ub.DASH)
            self.assertEqual(s_b["store_wait_p95"], ub.DASH)
            self.assertIsNone(s_b["saved_logs_bytes"])
            self.assertIsNone(s_b["saved_cache_usd"])

            rendered_live = ub.live_table(live)
            self.assertIn("Claude Opus 5.6", rendered_live)
            self.assertIn("GPT-6.3 Astra", rendered_live)
            self.assertIn("DeepSeek v4.1 Flash", rendered_live)
            self.assertIn("Muse Ember 1.1", rendered_live)
            self.assertIn("Per-pass attribution & latency breakdown", rendered_live)
            self.assertIn("12,000", rendered_live)
            self.assertIn("20 → 180", rendered_live)
            self.assertIn("0 → 25", rendered_live)
            self.assertIn(f"{ub.DASH} → {ub.DASH}", rendered_live)

            # Old-only JSONL should stay clean and omit the breakdown sub-table
            old_only = ub.live_table(ub.live_results([old_sonnet]))
            self.assertNotIn("Per-pass attribution & latency breakdown", old_only)
            self.assertIn("Claude Sonnet 5.6", old_only)

            # Scoreboard renders all new models cleanly with paid savings
            board = ub.scoreboard(live, {}, {"flash": [], "ember": []})
            self.assertIn("| Claude Opus 5.6 | 20.0% |", board)
            self.assertIn("| GPT-6.3 Astra | 20.0% |", board)
            self.assertIn("| DeepSeek v4.1 Flash | 25.0% |", board)
            self.assertIn("| Muse Ember 1.1 | 20.0% |", board)


class TestRunV3ABHelpers(unittest.TestCase):
    def test_hy4_and_subq_model_ids_and_report_names(self):
        self.assertEqual(run_v3_ab.MODELS["hy4-flash-free"], "opencode/hy4-flash-free")
        self.assertEqual(ub.NAMES["hy4-flash-free"], "Hy4.1 Flash Free")
        self.assertEqual(run_v3_ab.MODELS["subq-savant"], "opencode/subq-savant-1.5")
        self.assertEqual(ub.NAMES["subq-savant"], "SubQ Savant 1.5")
        self.assertEqual(run_v3_ab.MODELS["subq-savant-or"], "openrouter/subquadratic/subq-savant-1.5")
        self.assertEqual(ub.NAMES["subq-savant-or"], "SubQ Savant 1.5 (OpenRouter)")
        self.assertEqual(run_v3_ab.MODELS["hy4"], "opencode/hy4")
        self.assertEqual(ub.NAMES["hy4"], "Hy4")

    def test_scoreboard_distinguishes_subq_providers(self):
        stats = ub.stats([_job(model="subq-savant-or")])
        board = ub.scoreboard({"subq-savant-or": (stats, stats, 0)}, {}, {})
        rows = [line for line in board.splitlines() if line.startswith("| SubQ Savant")]
        self.assertEqual(len(rows), 1)
        self.assertIn("(OpenRouter)", rows[0])
        self.assertIn("v3 live", rows[0])
        self.assertNotIn("No paired run", board)

    def test_scoreboard_only_shows_recorded_targets(self):
        empty = ub.scoreboard({}, {}, {})
        for model in ("hy4-flash-free", "subq-savant", "subq-savant-or", "hy4"):
            with self.subTest(model=model):
                label = f"| {ub.NAMES[model]} |"
                self.assertNotIn(label, empty)
                stats = ub.stats([_job(model=model)])
                self.assertIn(label, ub.scoreboard({model: (stats, stats, 0)}, {}, {}))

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
        self.assertIsNone(args.max_usd)
        self.assertFalse(args.standard_tier)
        self.assertEqual(args.out, run_v3_ab.ROOT / "bench/results/v3_live_ab_flash-free.jsonl")

        for model in ("opus", "astra", "deepseek", "ember"):
            parsed = run_v3_ab.parse_args(["--model", model, "--max-usd", "1.5", "--standard-tier"])
            self.assertEqual(parsed.model, model)
            self.assertAlmostEqual(parsed.max_usd, 1.5)
            self.assertTrue(parsed.standard_tier)
            self.assertEqual(parsed.out, run_v3_ab.ROOT / f"bench/results/v3_live_ab_{model}.jsonl")

        for bad_argv in (
            ["--limit", "0"],
            ["--reps", "0"],
            ["--concurrency", "0"],
            ["--all-tasks", "--tasks", run_v3_ab.DEFAULT_TASKS[0]],
            ["--timeout", "0"],
            ["--max-usd", "0"],
            ["--max-usd", "-0.5"],
            ["--max-usd", "nan"],
            ["--max-usd", "inf"],
            ["--tasks", run_v3_ab.DEFAULT_TASKS[0], run_v3_ab.DEFAULT_TASKS[0]],
            ["--model", "not-a-model"],
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                run_v3_ab.parse_args(bad_argv)

    def test_proxy_cmd_astra_upstream_and_standard_tier_opt_in(self):
        van = run_v3_ab.proxy_cmd(Path("/bin/tf"), Path("/tmp/a.db"), "vanilla", model="astra")
        tf_default = run_v3_ab.proxy_cmd(Path("/bin/tf"), Path("/tmp/a.db"), "transfusion", model="astra")
        tf_std = run_v3_ab.proxy_cmd(Path("/bin/tf"), Path("/tmp/a.db"), "transfusion", model="astra", standard_tier=True)
        van_std = run_v3_ab.proxy_cmd(Path("/bin/tf"), Path("/tmp/a.db"), "vanilla", model="astra", standard_tier=True)
        opus_tf = run_v3_ab.proxy_cmd(Path("/bin/tf"), Path("/tmp/a.db"), "transfusion", model="opus")

        self.assertIn("--passthrough", van)
        self.assertIn("--openai-upstream", van)
        self.assertEqual(van[van.index("--openai-upstream") + 1], "https://chatgpt.com/backend-api/codex")
        self.assertNotIn("--standard-tier", van)
        self.assertNotIn("--standard-tier", van_std)

        self.assertIn("--mode=balanced", tf_default)
        self.assertIn("--openai-upstream", tf_default)
        self.assertNotIn("--standard-tier", tf_default)

        self.assertIn("--mode=balanced", tf_std)
        self.assertIn("--standard-tier", tf_std)

        self.assertNotIn("--openai-upstream", opus_tf)
        self.assertIn("--mode=balanced", opus_tf)

    def test_agent_command_sonnet_and_opus_autocompact_only_on_treatment(self):
        for model, expected_model_id, expected_compact in (
            ("sonnet", "claude-sonnet-5-6", "193000"),
            ("opus", "claude-opus-5-6", "200000"),
        ):
            cmd_van, env_van = run_v3_ab.agent(model, "vanilla", "http://127.0.0.1:9999", "Fix bug")
            cmd_tf, env_tf = run_v3_ab.agent(model, "transfusion", "http://127.0.0.1:9999", "Fix bug")

            self.assertEqual(env_van["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9999")
            self.assertEqual(env_tf["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9999")
            self.assertEqual(env_tf["CLAUDE_CODE_PROMPT_CACHE_TTL"], "1h")
            self.assertEqual(cmd_van[cmd_van.index("--model") + 1], expected_model_id)
            self.assertEqual(cmd_tf[cmd_tf.index("--model") + 1], expected_model_id)
            self.assertNotIn("--autocompact", cmd_van)
            idx = cmd_tf.index("--autocompact")
            self.assertEqual(cmd_tf[idx + 1], expected_compact)
            for cmd in (cmd_van, cmd_tf):
                allowed_idx = cmd.index("--allowedTools")
                self.assertEqual(
                    cmd[allowed_idx + 1:allowed_idx + 3],
                    ["Bash(python3 -m unittest:*)", "Bash(node --test:*)"],
                )
                self.assertEqual(cmd[-2:], ["--", "Fix bug"])

    def test_agent_command_claude_settings_override_base_url(self):
        url = "http://127.0.0.1:9999"
        for model in ("opus", "sonnet"):
            for arm in ("vanilla", "transfusion"):
                with self.subTest(model=model, arm=arm):
                    cmd, _ = run_v3_ab.agent(model, arm, url, "Fix bug")
                    self.assertEqual(cmd.count("--settings"), 1)
                    idx = cmd.index("--settings")
                    self.assertLess(idx + 1, cmd.index("--"))
                    self.assertEqual(json.loads(cmd[idx + 1]), {"env": {"ANTHROPIC_BASE_URL": url}})

    def test_agent_command_astra_codex_bwrap_and_codex_home_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            (fake_home / ".codex").mkdir(parents=True)
            host_auth = fake_home / ".codex/auth.json"
            host_auth.write_text('{"token":"fake-local-test"}')
            work = root / "repo"
            work.mkdir()
            state_bwrap = root / "state_bwrap"
            state_fallback = root / "state_fallback"

            with mock.patch.object(Path, "home", return_value=fake_home):
                cmd_bwrap, env_bwrap = run_v3_ab.agent(
                    "astra", "transfusion", "http://127.0.0.1:7777", "Fix bug",
                    work=work, state=state_bwrap, use_bwrap=True,
                )
                self.assertEqual(cmd_bwrap[0], "bwrap")
                self.assertIn("--ro-bind", cmd_bwrap)
                self.assertIn(str(host_auth), cmd_bwrap)
                self.assertIn(str(state_bwrap), cmd_bwrap)
                self.assertIn(str(work), cmd_bwrap)
                self.assertNotIn("CODEX_HOME", env_bwrap)
                exec_idx = cmd_bwrap.index("exec")
                codex_args = cmd_bwrap[exec_idx:]
                self.assertEqual(codex_args[:11], [
                    "exec", "--sandbox", "workspace-write", "--web-search", "disabled",
                    "--no-subagents", "--ignore-user-config", "--skip-git-repo-check",
                    "-m", "gpt-6.3-astra", "--effort",
                ])
                self.assertIn('model_provider="tf"', codex_args)
                self.assertIn(
                    'model_providers.tf={name="Transfusion",base_url="http://127.0.0.1:7777/v1",'
                    'wire_api="responses",requires_openai_auth=true,supports_websockets=false}',
                    codex_args,
                )
                self.assertEqual(codex_args[-2:], ["--json", "Fix bug"])

                cmd_fb, env_fb = run_v3_ab.agent(
                    "astra", "vanilla", "http://127.0.0.1:7777", "Fix bug",
                    work=work, state=state_fallback, use_bwrap=False,
                )
                self.assertNotEqual(cmd_fb[0], "bwrap")
                self.assertEqual(env_fb["CODEX_HOME"], str(state_fallback))
                copied_auth = state_fallback / "auth.json"
                self.assertTrue(copied_auth.exists())
                self.assertEqual(copied_auth.read_text(), '{"token":"fake-local-test"}')
                self.assertEqual(stat.S_IMODE(copied_auth.stat().st_mode), 0o600)
                self.assertEqual(cmd_fb[-2:], ["--json", "Fix bug"])

    def test_agent_command_opencode_v2_tuning_only_on_treatment(self):
        for model, provider, expected_model_id in (
            ("flash-free", "opencode", "opencode/deepseek-v4.1-flash-free"),
            ("ember-free", "opencode", "opencode/muse-ember-1.1-free"),
            ("deepseek", "opencode", "opencode/deepseek-v4.1-flash"),
            ("ember", "opencode", "opencode/muse-ember-1.1"),
            ("gemini-helium", "opencode", "opencode/gemini-helium"),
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
            self.assertEqual(cmd_tf[cmd_tf.index("--model") + 1], expected_model_id)
            self.assertEqual(cmd_tf[-1], "Fix bug")

    def test_telemetry_reads_all_fields_includes_responses_and_skips_count_tokens(self):
        expected_new = {
            "saved_logs_bytes", "saved_dedup_bytes", "saved_junk_bytes",
            "saved_slicer_bytes", "saved_tools_bytes", "saved_system_bytes",
            "prep_us", "store_wait_us", "saved_cache_usd",
        }
        self.assertTrue(expected_new.issubset(set(run_v3_ab.FIELDS)))

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "run.sqlite"
            cols = ", ".join(f"{f} REAL" for f in run_v3_ab.FIELDS)
            with closing(sqlite3.connect(db)) as conn:
                conn.execute(f"CREATE TABLE requests (route TEXT, secret_prompt TEXT, {cols})")
                vals = [
                    200, 10, 90, 0, 20, 0.01, 0.002, 300, 900, 150, 500, 400, 200, 0, 0, 1,
                    128, 64, 32, 512, 16, 8, 95, 12, 0.001,
                ]
                self.assertEqual(len(vals), len(run_v3_ab.FIELDS))
                placeholders = ", ".join(["?"] * (len(vals) + 2))
                conn.execute(f"INSERT INTO requests VALUES ({placeholders})",
                             ["anthropic.messages", "TOP_SECRET", *vals])
                conn.execute(f"INSERT INTO requests VALUES ({placeholders})",
                             ["openai.responses", "TOP_SECRET_2", *vals])
                conn.execute(f"INSERT INTO requests VALUES ({placeholders})",
                             ["anthropic.count_tokens", "SKIP", *vals])
                conn.execute(f"INSERT INTO requests VALUES ({placeholders})",
                             ["passthrough", "SKIP", *vals])
                conn.commit()

            rows = run_v3_ab.telemetry(db)
            self.assertEqual(len(rows), 2)
            self.assertEqual(set(rows[0].keys()), set(run_v3_ab.FIELDS))
            self.assertNotIn("secret_prompt", rows[0])
            self.assertEqual(rows[1]["saved_slicer_bytes"], 512)
            self.assertEqual(rows[1]["prep_us"], 95)
            self.assertEqual(rows[1]["store_wait_us"], 12)
            self.assertAlmostEqual(rows[1]["saved_cache_usd"], 0.001)

    def test_max_usd_stops_cleanly_before_next_pair_and_prints_summary(self):
        tasks = run_v3_ab.DEFAULT_TASKS[:3]
        calls = []

        def fake_attempt(args, task, arm):
            calls.append((task.task_id, arm))
            cost = 0.60 if arm == "vanilla" else 0.50
            return _job(
                model=args.model, task=task.task_id, arm=arm, solved=True, seconds=5.0, complete=True,
                requests=[_req(cost_usd=cost, ttft_ms=400 if arm == "vanilla" else 350,
                               proxy_us=100 if arm == "vanilla" else 250,
                               prep_us=30 if arm == "vanilla" else 140,
                               store_wait_us=0 if arm == "vanilla" else 20)],
            )

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "v3_live_ab_opus.jsonl"
            stdout = io.StringIO()
            with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_attempt), redirect_stdout(stdout):
                run_v3_ab.main(["--model", "opus", "--tasks", *tasks, "--max-usd", "1.0", "--out", str(out_path)])

            # Pair 1 costs $1.10 >= $1.00, so pair 2 and 3 must not start (no half-pairs!).
            self.assertEqual(calls, [(tasks[0], "vanilla"), (tasks[0], "transfusion")])
            written = [json.loads(line) for line in out_path.read_text().splitlines() if line.strip()]
            self.assertEqual(len(written), 2)

            output = stdout.getvalue()
            self.assertIn(f"Stopping before {tasks[1]}", output)
            self.assertIn("Summary (opus): 1/3 pairs", output)
            self.assertIn("solved 1/1 → 1/1", output)
            self.assertIn("total USD $1.10000 ($0.60000 → $0.50000, savings 16.7%)", output)
            self.assertIn("median TTFT 400 → 350 ms", output)
            self.assertIn("proxy p95 100 → 250 µs", output)
            self.assertIn("prep p95 30 → 140 µs", output)
            self.assertIn("store_wait p95 0 → 20 µs", output)

            # Resuming with the same cap must stop immediately without starting pair 2.
            calls.clear()
            stdout2 = io.StringIO()
            with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_attempt), redirect_stdout(stdout2):
                run_v3_ab.main(["--model", "opus", "--tasks", *tasks, "--max-usd", "1.0",
                                "--resume", "--out", str(out_path)])
            self.assertEqual(calls, [])
            self.assertIn(f"Stopping before {tasks[1]}", stdout2.getvalue())

    def test_format_summary_backward_compatible_with_missing_new_fields(self):
        done = {
            ("t1", 0, "vanilla"): _job("sonnet", "t1", "vanilla", True, 10.0, True, [_req(cost_usd=0.10)]),
            ("t1", 0, "transfusion"): _job("sonnet", "t1", "transfusion", True, 9.0, True, [_req(cost_usd=0.08)]),
        }
        summary = run_v3_ab.format_summary("sonnet", done, [("t1", 0)])
        self.assertIn("Summary (sonnet): 1/1 pairs", summary)
        self.assertIn("savings 20.0%", summary)
        self.assertIn(f"prep p95 {run_v3_ab.DASH} → {run_v3_ab.DASH}", summary)
        self.assertIn(f"store_wait p95 {run_v3_ab.DASH} → {run_v3_ab.DASH}", summary)

    def test_max_usd_stops_on_incomplete_or_unpriced_paid_rows_only(self):
        tasks = run_v3_ab.DEFAULT_TASKS[:2]

        for label, complete, cost_usd in (
            ("incomplete", False, 0.05),
            ("unpriced", True, 0.0),
        ):
            calls = []

            def fake_paid(args, task, arm, _complete=complete, _cost=cost_usd):
                calls.append((task.task_id, arm))
                return _job(
                    model=args.model, task=task.task_id, arm=arm, solved=_complete, seconds=2.0,
                    complete=_complete, requests=[_req(cost_usd=_cost)],
                )

            with tempfile.TemporaryDirectory() as tmp:
                out_path = Path(tmp) / f"v3_live_ab_deepseek_{label}.jsonl"
                stdout = io.StringIO()
                with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_paid), redirect_stdout(stdout):
                    run_v3_ab.main([
                        "--model", "deepseek", "--tasks", *tasks, "--max-usd", "5.0", "--out", str(out_path),
                    ])
                self.assertEqual(calls, [(tasks[0], "vanilla"), (tasks[0], "transfusion")], msg=label)
                self.assertIn(f"Stopping before {tasks[1]}", stdout.getvalue())

        # Free models with $0 cost must NOT trigger the paid unpriced stop
        free_calls = []

        def fake_free(args, task, arm):
            free_calls.append((task.task_id, arm))
            return _job(
                model=args.model, task=task.task_id, arm=arm, solved=True, seconds=2.0,
                complete=True, requests=[_req(cost_usd=0.0)],
            )

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "v3_live_ab_flash-free.jsonl"
            stdout = io.StringIO()
            with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_free), redirect_stdout(stdout):
                run_v3_ab.main([
                    "--model", "flash-free", "--tasks", *tasks, "--max-usd", "5.0", "--out", str(out_path),
                ])
            self.assertEqual(len(free_calls), 4)
            self.assertNotIn("Stopping before", stdout.getvalue())

    def test_all_tasks_reps_and_limit_expand_to_pairs(self):
        args = run_v3_ab.parse_args(["--all-tasks", "--reps", "3", "--limit", "50"])
        self.assertEqual(len(args.pairs), 50)
        self.assertEqual(len(set(args.pairs)), 50)
        self.assertEqual([rep for _, rep in args.pairs], [0] * 24 + [1] * 24 + [2] * 2)
        first = [task_id for task_id, _ in args.pairs[:24]]
        self.assertEqual([t[:5] for t in first],
                         [f"{lang}_{n:02d}" for n in range(1, 13) for lang in ("py", "js")])
        self.assertEqual(set(first), {t.task_id for t in run_v3_ab.TASKS})
        self.assertEqual([t for t, _ in args.pairs[24:48]], first)
        self.assertEqual([t for t, _ in args.pairs[48:]], first[:2])

        # Without the new flags the schedule is unchanged.
        default = run_v3_ab.parse_args([])
        self.assertEqual(default.pairs, [(t, 0) for t in run_v3_ab.DEFAULT_TASKS])
        self.assertEqual(default.concurrency, 1)
        limited = run_v3_ab.parse_args(["--limit", "3"])
        self.assertEqual(limited.pairs, [(t, 0) for t in run_v3_ab.DEFAULT_TASKS[:3]])

    def test_resume_treats_legacy_rows_as_rep_zero(self):
        tasks = run_v3_ab.DEFAULT_TASKS[:2]
        calls = []

        def fake_attempt(args, task, arm):
            calls.append((task.task_id, arm))
            return _job(model=args.model, task=task.task_id, arm=arm)

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "ab.jsonl"
            # Task 0 is complete; task 1 has only one arm. Neither row carries "rep".
            legacy = [_job(task=tasks[0], arm="vanilla"), _job(task=tasks[0], arm="transfusion"),
                      _job(task=tasks[1], arm="transfusion")]
            out_path.write_text("".join(json.dumps(r) + "\n" for r in legacy))
            argv = ["--tasks", *tasks, "--reps", "2", "--resume", "--out", str(out_path)]
            stdout = io.StringIO()
            with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_attempt), redirect_stdout(stdout):
                run_v3_ab.main(argv)
            self.assertEqual(calls, [
                (tasks[1], "vanilla"),
                (tasks[0], "transfusion"), (tasks[0], "vanilla"),
                (tasks[1], "vanilla"), (tasks[1], "transfusion"),
            ])
            rows = [json.loads(line) for line in out_path.read_text().splitlines()]
            self.assertEqual(rows[:3], legacy)
            self.assertEqual([r["rep"] for r in rows[3:]], [0, 1, 1, 1, 1])
            self.assertIn("Summary (sonnet): 4/4 pairs", stdout.getvalue())
            matched, unmatched = ub.paired(rows)
            self.assertEqual((len(matched[0]), unmatched), (4, 0))

            calls.clear()
            with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_attempt), redirect_stdout(io.StringIO()):
                run_v3_ab.main(argv)
            self.assertEqual(calls, [])

    def test_arm_order_flips_across_reps_with_even_task_list(self):
        all_tasks = [t.task_id for t in run_v3_ab.TASKS]
        self.assertEqual(len(all_tasks), 24)
        two = list(run_v3_ab.DEFAULT_TASKS[:2])
        for tasks, task_argv in ((two, ["--tasks", *two]), (all_tasks, ["--all-tasks"])):
            with self.subTest(tasks=len(tasks)), tempfile.TemporaryDirectory() as tmp:
                out_path = Path(tmp) / "ab.jsonl"

                def fake_attempt(args, task, arm):
                    return _job(model=args.model, task=task.task_id, arm=arm)

                with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_attempt), \
                        redirect_stdout(io.StringIO()):
                    run_v3_ab.main([*task_argv, "--reps", "2", "--out", str(out_path)])
                order = {}
                for line in out_path.read_text().splitlines():
                    row = json.loads(line)
                    order.setdefault((row["task"], row["rep"]), []).append(row["arm"])

                self.assertEqual(len(order), 2 * len(tasks))
                first = run_v3_ab.parse_args(task_argv).pairs[0][0]
                self.assertEqual(order[first, 0], ["vanilla", "transfusion"])
                self.assertEqual(order[first, 1], ["transfusion", "vanilla"])
                for task_id in tasks:
                    self.assertEqual(order[task_id, 1], order[task_id, 0][::-1], msg=task_id)

    def _run_concurrent(self, extra_argv, tasks):
        """Run with --concurrency 3; the barrier only opens if three pairs are really in flight."""
        barrier = threading.Barrier(3)
        guard = threading.Lock()
        started, active, overlaps = {}, set(), []

        def fake_attempt(args, task, arm):
            with guard:
                if task.task_id in active:
                    overlaps.append(task.task_id)
                active.add(task.task_id)
                arms = started.setdefault(task.task_id, [])
                arms.append(arm)
                first = len(arms) == 1
            if first:
                barrier.wait(timeout=10)
            with guard:
                active.remove(task.task_id)
            return _job(model=args.model, task=task.task_id, arm=arm, note="x" * 50_000,
                        requests=[_req(cost_usd=0.5)])

        stdout = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "ab.jsonl"
            with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_attempt), redirect_stdout(stdout):
                run_v3_ab.main(["--tasks", *tasks, "--concurrency", "3", "--out", str(out_path), *extra_argv])
            text = out_path.read_text()
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(overlaps, [])
        for task_id, arms in started.items():
            self.assertEqual(tuple(arms), run_v3_ab.pair_order(tasks.index(task_id)))
        return [json.loads(line) for line in text.splitlines()], stdout.getvalue()

    def test_concurrency_runs_pairs_in_parallel_with_intact_jsonl(self):
        tasks = run_v3_ab.DEFAULT_TASKS[:6]
        rows, output = self._run_concurrent([], tasks)
        self.assertEqual({run_v3_ab.row_key(r) for r in rows},
                         {(t, 0, arm) for t in tasks for arm in run_v3_ab.ARMS})
        self.assertEqual(len(rows), 12)
        self.assertEqual(sorted(line.split()[0] for line in output.splitlines()[:6]),
                         [f"{n}/6" for n in range(1, 7)])
        self.assertIn("Summary (sonnet): 6/6 pairs", output)

    def test_concurrency_max_usd_finishes_in_flight_pairs_and_starts_no_more(self):
        tasks = run_v3_ab.DEFAULT_TASKS[:9]
        rows, output = self._run_concurrent(["--max-usd", "0.9"], tasks)
        self.assertEqual({run_v3_ab.row_key(r) for r in rows},
                         {(t, 0, arm) for t in tasks[:3] for arm in run_v3_ab.ARMS})
        self.assertEqual(output.count("Stopping before"), 1)
        self.assertIn("Summary (sonnet): 3/9 pairs", output)

    def test_attempt_error_stops_new_pairs_and_propagates(self):
        tasks = run_v3_ab.DEFAULT_TASKS[:6]
        for concurrency in ("1", "2"):
            barrier = threading.Barrier(int(concurrency))
            calls = []

            def fake_attempt(args, task, arm):
                calls.append((task.task_id, arm))
                if task.task_id == tasks[0]:
                    barrier.wait(timeout=10)
                    raise RuntimeError("proxy failed")
                if len([c for c in calls if c[0] == task.task_id]) == 1:
                    barrier.wait(timeout=10)
                    # Let the failing pair raise before this one frees its worker.
                    threading.Event().wait(0.2)
                return _job(model=args.model, task=task.task_id, arm=arm)

            with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
                out_path = Path(tmp) / "ab.jsonl"
                with mock.patch.object(run_v3_ab, "attempt", side_effect=fake_attempt), \
                        self.assertRaisesRegex(RuntimeError, "proxy failed"):
                    run_v3_ab.main(["--tasks", *tasks, "--concurrency", concurrency, "--out", str(out_path)])
                rows = [json.loads(line) for line in out_path.read_text().splitlines()]
            in_flight = [] if concurrency == "1" else [tasks[1]] * 2
            self.assertEqual([r["task"] for r in rows], in_flight)
            self.assertEqual({c[0] for c in calls}, set(tasks[:int(concurrency)]))

    def test_format_summary_aggregates_reps(self):
        pairs = [(t, rep) for rep in range(3) for t in ("t1", "t2")]
        done = {}
        for i, (task, rep) in enumerate(pairs[:5]):  # the sixth pair is only half done
            for arm, cost in (("vanilla", 0.10 * (i + 1)), ("transfusion", 0.05 * (i + 1))):
                extra = {"rep": rep} if rep else {}
                row = _job("sonnet", task, arm, solved=arm == "vanilla" or rep != 1,
                           requests=[_req(cost_usd=cost)], **extra)
                done[run_v3_ab.row_key(row)] = row
        half = _job("sonnet", "t2", "vanilla", rep=2, requests=[_req(cost_usd=99.0)])
        done[run_v3_ab.row_key(half)] = half
        summary = run_v3_ab.format_summary("sonnet", done, pairs)
        self.assertIn("Summary (sonnet): 5/6 pairs | solved 5/5 → 3/5", summary)
        self.assertIn("total USD $2.25000 ($1.50000 → $0.75000, savings 50.0%)", summary)

    def test_stderr_secret_redaction(self):
        samples = [
            "error: sk-ant-api03-SecretKey_12345 failed",
            "google key AIzaSyD-Secret_9876543210 rejected",
            "Authorization: Bearer eyJhbGciOi.secret.token",
            "Authorization: Basic dXNlcjpwYXNz",
            '{"access_token": "tok_secret_123", "refresh_token": "ref_secret_456"}',
            "x-api-key: my-secret-header",
            "api_key=super_secret_val api-key: another_secret",
        ]
        for raw in samples:
            redacted = run_v3_ab._redact_stderr(raw)
            self.assertIn("[REDACTED]", redacted, msg=raw)
            for secret in (
                "SecretKey_12345",
                "AIzaSyD-Secret_9876543210",
                "eyJhbGciOi.secret.token",
                "dXNlcjpwYXNz",
                "tok_secret_123",
                "ref_secret_456",
                "my-secret-header",
                "super_secret_val",
                "another_secret",
            ):
                self.assertNotIn(secret, redacted, msg=raw)

    def test_run_with_process_group_closes_stdin_devnull(self):
        import subprocess as _sp

        with tempfile.TemporaryDirectory() as tmp:
            rc, out, err, timed_out = run_agent_eval._run_with_process_group(
                ["python3", "-c", "import sys; data = sys.stdin.read(); print(repr(data))"],
                cwd=Path(tmp),
                timeout_s=5,
            )
            self.assertEqual(rc, 0)
            self.assertFalse(timed_out)
            self.assertEqual(out.strip(), "''")
            self.assertEqual(err, "")

            with mock.patch.object(run_agent_eval.subprocess, "Popen") as mock_popen:
                proc = mock.MagicMock()
                proc.communicate.return_value = ("ok", "")
                proc.returncode = 0
                mock_popen.return_value = proc
                run_agent_eval._run_with_process_group(["true"], cwd=Path(tmp), timeout_s=5)
                self.assertEqual(mock_popen.call_args.kwargs.get("stdin"), _sp.DEVNULL)


if __name__ == "__main__":
    unittest.main()
