"""Offline checks of the live Claude driver. Nothing here starts Claude Code or a proxy."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_cache_audit as audit


def stream(*requests, before=(0, 0, 0, 0, 0.0), background=0):
    """Stream-json for one turn. Totals are cumulative, as Claude Code reports them."""
    events, totals = [], list(before)
    for read, write in requests:
        usage = {"input_tokens": 2, "cache_read_input_tokens": read,
                 "cache_creation_input_tokens": write,
                 "cache_creation": {"ephemeral_1h_input_tokens": write}}
        events += [{"type": "stream_event", "event": {"type": "message_start", "message": {"usage": usage}}},
                   {"type": "stream_event", "event": {"type": "message_delta", "usage": {"output_tokens": 7}}}]
        for i, n in enumerate((2, read, write, 7)):
            totals[i] += n
    totals[0] += background
    totals[4] += 0.01
    model = dict(zip(("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens"), totals))
    events.append({"type": "result", "total_cost_usd": totals[4], "modelUsage": {"m": model}})
    return "\n".join(["not json", "[]", *map(json.dumps, events)]), totals


class LiveClaudeTest(unittest.TestCase):
    def test_every_arm_loads_tools_normally(self):
        for arm in (audit.DIRECT, *audit.MODES):
            cmd = audit.claude_command("tf", arm, "x.db", "sid", True, "hello")
            self.assertNotIn("--tools", cmd)
            self.assertEqual(cmd[:2] == ["tf", "run"], arm != audit.DIRECT)
        strip = lambda c: c[c.index("claude"):]
        self.assertEqual(strip(cmd), audit.claude_command("tf", audit.DIRECT, "x.db", "sid", True, "hello"))
        with patch.dict(audit.os.environ, {"ENABLE_TOOL_SEARCH": "false", "ANTHROPIC_BASE_URL": "x"}):
            self.assertFalse({"ENABLE_TOOL_SEARCH", "ANTHROPIC_BASE_URL"} & set(audit.clean_env()))

    def test_matched_policy_is_applied_only_at_existing_breakpoints(self):
        for ttl in ("5m", "1h"):
            env = audit.clean_env(ttl)
            self.assertEqual(env["CLAUDE_CODE_PROMPT_CACHE_TTL"], ttl)
            self.assertEqual(env["CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL"], ttl)
            tool = dict(cache_control=dict(type="ephemeral"), input_schema=dict(cache_control={}))
            text = dict(cache_control=dict(type="ephemeral"))
            body = dict(tools=[tool], messages=[dict(content=[text]), dict(content="hello")])
            audit.set_breakpoint_ttl(body, ttl)
            self.assertEqual(tool["cache_control"]["ttl"], ttl)
            self.assertEqual(text["cache_control"]["ttl"], ttl)
            self.assertEqual(tool["input_schema"]["cache_control"], {})
            self.assertNotIn("cache_control", body)

    def test_background_usage_comes_from_cumulative_totals(self):
        raw, totals = stream((50_000, 10), background=1300)
        requests, said, _ = audit.parse_stream(raw)
        full, usd = audit.with_background(requests, said, {})
        self.assertEqual(full[1], dict(input=1300, read=0, write_5m=0, write_1h=0, output=0))
        again, said2, _ = audit.parse_stream(stream((50_010, 5), before=totals)[0])
        full, usd = audit.with_background(again, said2, said)
        self.assertEqual(len(full), 1)
        self.assertAlmostEqual(usd, 0.01)
        with self.assertRaisesRegex(RuntimeError, "lifetime"):
            audit.with_background(again, dict(said2, write=said2["write"] + 1), said)
        with self.assertRaises(RuntimeError):  # totals that are not cumulative must not pass
            audit.with_background(again, said, said)

    def test_warmth_flags_a_colder_arm(self):
        def arm(read, write):
            return [{"requests": [dict(input=2, read=read, write_5m=0, write_1h=write, output=1)]}]
        self.assertTrue(audit.warmth({"direct": arm(24_000, 500), "safe": arm(24_000, 400)})["comparable"])
        self.assertFalse(audit.warmth({"direct": arm(24_000, 500), "safe": arm(0, 24_500)})["comparable"])

    def test_run_primes_all_arms_first_and_prices_direct_with_the_tier(self):
        calls, state = [], {}

        def fake_turn(binary, arm, workspace, db, sid, first, prompt, tools=None, cache_ttl="default"):
            self.assertEqual(cache_ttl, "1h")
            calls.append((arm, workspace.name.startswith("prime-"), first))
            raw, state[sid] = stream((99_000, 1500), before=state.get(sid, (0, 0, 0, 0, 0.0)))
            return audit.parse_stream(raw)

        def fake_read(path, cursor, driver, mode, turn):
            return cursor + 1, {**dict.fromkeys(audit.METRICS, 1), "driver": driver, "mode": mode,
                                "turn": turn, "requests": 1, "tap_ok": 1, "fail_open": 0,
                                "http_errors": 0, "api_input": 2, "api_cache_read": 99_000,
                                "api_cache_write": 1500, "api_output": 7}

        with tempfile.TemporaryDirectory() as tmp:
            argv = ["audit", "--driver", "claude", "--cache-ttl", "1h", "--include-aggressive", "--results-dir", tmp]
            with patch.object(audit, "claude_turn", fake_turn), \
                    patch.object(audit, "read_turn", fake_read), \
                    patch.object(audit, "prefix_checks", lambda *a: {}), \
                    patch.object(sys, "argv", argv), contextlib.redirect_stderr(io.StringIO()) as err:
                audit.main()
            part = json.loads((Path(tmp) / "bench2_cache_audit.json").read_text())["part_b"]
            usage = json.loads((Path(tmp) / "bench2_cache_requests.json").read_text())["arms"]
            rows = (Path(tmp) / "bench2_cache_turns.csv").read_text().splitlines()
        arms = [audit.DIRECT, *audit.MODES]
        self.assertEqual(calls[:5], [(a, True, True) for a in arms])
        self.assertFalse(any(primed for _, primed, _ in calls[5:]))
        self.assertEqual((list(usage), len(rows), err.getvalue()), (arms, 76, ""))
        self.assertTrue(part["setup"]["comparable"] and part["setup"]["primed"])
        # 100,502 prompt tokens per request, so every rate is the long-prompt one.
        want = 15 * (2 * 0.50 + 99_000 * 0.05 + 1500 * 1.00 + 7 * 2.50) / 1e6
        for arm in arms:
            self.assertAlmostEqual(part[arm]["totals"]["cost_usd"], want)
        self.assertIsNone(part["direct"]["totals"]["ttft_ms"])


if __name__ == "__main__":
    unittest.main()
