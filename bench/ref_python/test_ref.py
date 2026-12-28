"""Offline pass contracts, replay invariants and audit plumbing."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bench import generate_corpus as corpus
from bench import run_cache_audit as audit
from bench.generate_trajectory_15turn import trajectory
from bench.ref_python import transfusion_ref as ref

SAMPLE = corpus.ROOT / "bench/fixtures/sample_corpus.jsonl"
ROUTE = corpus.ROUTES[0]


def run_actions(actions, mode="balanced", cache=None, route=ROUTE, tools=None):
    raw = ref.wire(corpus.envelope(route, actions, tools))
    sent, credit, replayed, failed = (cache or ref.Replay()).process(
        raw, route, "s1", mode
    )
    if failed:
        raise AssertionError("unexpected fail-open")
    return raw, sent, credit, replayed


class PassTests(unittest.TestCase):
    def test_opencode_json(self):
        def wrapped(n):
            return '<file>\r\n1: {\r\n2:\r\n3:   "items": [' + "0," * n + '1]\r\n4: }\r\n</file>'

        data = wrapped(4200)
        out = ref.junk(data, "items.json", "read_file")
        self.assertIn(f"1 top-level keys, {len(data)} bytes", out)
        self.assertIn('"items": array[4201]', out)
        self.assertIsNone(ref.json_summary(wrapped(4079)))
        self.assertIsNone(ref.gutter(["1:no space", "2:no space"]))

    def test_numeric_yaml_keys(self):
        yaml = "1: foo\n2: bar\n3: baz\n4: qux"
        self.assertIsNone(ref.gutter(yaml.splitlines()))
        self.assertEqual(ref.extract_unguttered_bytes(yaml), yaml)
        self.assertIsNone(ref.logs(yaml))
        self.assertIsNone(ref.junk(yaml, "items.yaml", "read_file"))

    def test_opencode_runners(self):
        passes = ["ok", "skipped 'slow'", "expected failure"] * 10
        tail = ["test_f (X) ... FAIL", "test_e (X) ... ERROR", "FAIL: test_f",
                "Traceback (most recent call last):", "test_inside (X) ... ok",
                "Ran 32 tests in 0.1s", "FAILED (failures=1, errors=1)"]
        out = ref.logs("\n".join([f"test_{i} (X) ... {v}" for i, v in enumerate(passes)] + tail))
        self.assertEqual(out, "[transfusion: 30 passing/progress lines omitted]\n" + "\n".join(tail))
        node = "\n".join(f"✔ case {i}" for i in range(30)) + "\n✖ boom"
        self.assertEqual(ref.logs(node), "[transfusion: 30 passing/progress lines omitted]\n✖ boom")

    def test_shell_range_chains(self):
        for cmd in ('FOO="a|b" cat file | head -20', "head -n 3 file", "run | tail -20 && X=y cat file | head -5",
                    "run || nl file | sort | tail -n 5", "run; bat file | tail -2",
                    "run | tail -2\nget-content a | head -3"):
            self.assertTrue(ref.is_shell_range_command(cmd), cmd)
        for cmd in ("python3 -m unittest -v 2>&1 | tail -20", "node --test | tail -40",
                    "cat file && run 'x; cat' | head -n 5", 'run "a || cat" | tail -3'):
            self.assertFalse(ref.is_shell_range_command(cmd), cmd)

    def test_runners(self):
        for i in range(len(corpus.RUNNERS)):
            with self.subTest(i=i):
                data = corpus.logs(i, 100)[2]
                out = ref.logs(data, "bash")
                self.assertTrue(out)
                self.assertNotIn("\x1b", out)
                if i == 0:
                    self.assertIn("AssertionError", out)
                    self.assertIn("2 third-party/stdlib stack frames omitted", out)
                if i == 9:
                    self.assertTrue(out.endswith(corpus.PATCH))
                if i == 10:
                    self.assertIn("×100", out)
        self.assertIsNone(ref.logs(corpus.PATCH))
        self.assertIsNone(
            ref.logs("".join(f"{i + 1}| PASS result\n" for i in range(20)))
        )
        self.assertEqual(
            ref.logs("discard this\rprogress complete\n" + "same long output\n" * 10),
            "progress complete\nsame long output  [×10]\n",
        )

    def test_dedup_bound_to_transcript(self):
        text = "".join(f"  {i}→    amount = {i}\n" for i in range(10, 90))
        read = ("Read", {"file_path": "rates.py"}, text)
        edit = (*read[:2], text.replace("amount = 50", "amount = 51"))
        for route in corpus.ROUTES:
            cache = ref.Replay()
            _, sent, _, _ = run_actions([read, read], cache=cache, route=route)
            self.assertIn("unchanged since turn", sent)
            _, sent, _, replayed = run_actions(
                [read, read, edit], cache=cache, route=route
            )
            self.assertGreater(replayed, 0)
            self.assertIn("@@ -47,7 +47,7 @@", sent)
            self.assertIn("-    amount = 50", sent)
            self.assertIn("+    amount = 51", sent)
            body = corpus.envelope(route, [read, edit])
            msgs = body.get("messages", body.get("input"))
            del msgs[-4:-2]
            raw = ref.wire(body)
            self.assertEqual(cache.process(raw, route, "s1", "safe")[0], raw)

    def test_myers_bound_and_newline(self):
        self.assertIsNone(ref.myers(["a"] * 129, ["b"] * 129))
        old = "abc\n" * 100
        self.assertIn(
            "No newline at end of file",
            ref.dedup(old.rstrip(), "x", 2, (old, 1, ref.sha(old))),
        )

    def test_junk(self):
        for i, label in enumerate(
            (
                "lockfile",
                "JSON array",
                "minified",
                "SVG path",
                "base64 bytes",
                "lockfile",
                "lockfile",
                "minified",
                "JSON object",
                "CSV",
                "TSV",
                "base64 blob",
            )
        ):
            name, args, data = corpus.junk(i, 650)
            self.assertIn(label, ref.junk(data, args["file_path"], name.lower()))
        self.assertIn("binary/non-text", ref.junk("\0" * 1200))
        self.assertIsNone(ref.junk("\0" * 1023))

    def test_slicer(self):
        for lang in corpus.LANGS:
            src = corpus.source(lang, 40)
            path = "pricing." + lang
            out = ref.slice_code(
                src,
                path,
                ("apply_rate", "line 166", f"line {325 if lang == 'py' else 357}"),
            )
            self.assertIn("omitted by transfusion", out)
            for i in (
                (166 - 1 - (2 if lang in ("go", "blood") else 0))
                // (10 if lang == "py" else 11),
                22,
                32,
            ):
                self.assertIn(src.split("\n\n")[i + int(lang in ("blood", "go"))], out)
            self.assertIsNone(ref.slice_code(src[:500], path, ()))
            self.assertIsNone(ref.slice_code(src, path + ".md", ()))
            _, sent, credit, _ = run_actions([("Read", {"path": path}, src)] * 2, mode="aggressive")
            self.assertNotIn("dedup", credit)
            self.assertIn("offset and limit", sent)

    def test_lexical_guards(self):
        for lang, line in (
            ("ts", "const item = \x60{\x24{(/}/).test(x) ? \x60}\x60 : x}\x60;"),
            ("go", "value := \x60\\{\x60"),
            ("rs", 'let text = r###"{ " } {"###;'),
            ("cpp", 'auto text = R"key( " { )key";'),
        ):
            self.assertIsNotNone(ref.brace_lines([line], lang))
            src = corpus.source(lang, 40)
            self.assertIsNone(
                ref.slice_code(src + "/* unclosed", "pricing." + lang, ())
            )
        self.assertIsNone(ref.brace_lines(["const bad = \x60open"], "ts"))

    def test_node_runner(self):
        details = "✖ failed\nℹ tests 15\n✖ failing tests:\n" + "✔ evidence\n" * 4
        trace = "    at run (node:internal/test_runner)\n" * 3
        out = ref.logs("✔ passed test\n" * 14 + details + trace, "bash")
        self.assertIn("14 passing/progress lines omitted", out)
        self.assertIn(details, out)
        self.assertIn("3 third-party/stdlib stack frames omitted", out)

    def test_slicer_callees_and_windows(self):
        def function(i):
            call = {8: "helper16", 16: "helper20"}.get(i, "other")
            return f"function helper{i}() {{\n" + f"  {call}({i});\n" * 10 + "}\n"

        src = "".join(map(function, range(30)))
        out = ref.slice_code(src, "sample.js", ("helper8",))
        for i in (2, 8, 16, 29):
            self.assertIn(function(i), out)
        self.assertNotIn(function(20), out)
        self.assertIn("lines 37-96 omitted by transfusion: function helper3 37-48, helper4 49-60, helper5", out)
        self.assertIn("helper19 229-240, helper20 241-252,", out)

    def test_test_title_labels(self):
        tests = [
            f'it("handles: value-{i}", () => {{\n' + "  verify();\n" * 9 + "});\n"
            for i in range(30)
        ]
        src = 'describe("core rules", () => {\n' + "".join(tests) + "});\n"
        out = ref.slice_code(src, "sample.ts", ("", "", ""))
        self.assertIn("test core_rules.handles_value_4 ", out)
        self.assertIn(tests[-1], out)
        self.assertIsNone(ref.slice_code(src, "sample.ts", ("core_rules",)))

    def test_minify_and_pin(self):
        schemas = corpus.tools(ROUTE, 2)
        literals = {
            k: {"description": "  literal  spaces   "}
            for k in ("const", "default", "enum", "examples", "cache_control")
        }
        schemas[0]["input_schema"].update(literals)
        schema = schemas[0]["input_schema"]
        schema.update({"$comment": "notes", "title": "Search"})
        schema["properties"]["title"] = {"description": "long " * 60}
        for mode in ("safe", "balanced", "passthrough"):
            self.assertEqual(ref.minify(schemas, mode), schemas)
            raw, sent, credit, _ = run_actions([], mode, tools=schemas)
            self.assertEqual(raw, sent)
            self.assertFalse(credit)
        result = ref.minify(schemas)[0]
        compact = result["input_schema"]
        for key in ("$comment", "title", "examples"):
            self.assertNotIn(key, compact)
        for key, value in literals.items():
            if key != "examples":
                self.assertEqual(compact[key], value)
        self.assertLessEqual(ref.size(result["description"]), 100)
        self.assertLessEqual(ref.size(compact["properties"]["title"]["description"]), 50)
        self.assertEqual(ref.description("Search across all documents. <Example>demo</example> Keep.", 100),
                         "Search across all documents. Keep.")
        cache = ref.Replay()
        raw, sent, credit, _ = run_actions([], "aggressive", cache, tools=schemas)
        self.assertNotEqual(raw, sent)
        self.assertGreater(credit["tools"], 0)
        _, again, new, reused = run_actions([], "safe", cache, tools=schemas)
        self.assertEqual(again, sent)
        self.assertFalse(new)
        self.assertEqual(reused, credit["tools"])

    def test_bypass(self):
        data = corpus.junk(1, 230)[2]
        for key in ref.RANGES:
            raw, sent, *_ = run_actions(
                [("Read", {"file_path": "rates.json", key: 0}, data)]
            )
            self.assertEqual(sent, raw)
        for command in ("sed -n 1,5p", "head -3", "tail -n 20", "awk 'NR > 5'"):
            raw, sent, *_ = run_actions([("Bash", {"command": command}, data)])
            self.assertEqual(sent, raw)
        for path in (
            ".env",
            "folder/.env.local",
            "file:///tmp/%2Eenv:2-4",
            "C:\\users\\.ssh\\config",
            "/proc/self/environ",
            "id_rsa",
        ):
            raw, sent, *_ = run_actions([("Read", {"file_path": path}, data)])
            self.assertEqual(sent, raw)
        self.assertTrue(ref.SECRET.search("Bearer " + "x" * 12))
        self.assertRaises(ValueError, corpus.screened, {"body": "Bearer " + "x" * 12})


class ReplayTests(unittest.TestCase):
    @staticmethod
    def pinned_body():
        schemas = corpus.tools(ROUTE, 1)
        body = corpus.envelope(ROUTE, [corpus.logs(0, 80), corpus.logs(1, 80)], schemas)
        tool = {"type": "tool_definition", "definition": schemas[0]}
        addition = {"type": "tool_addition", "tool": tool}
        body["messages"].insert(1, {"role": "system", "content": [addition]})
        return body

    def test_capacity_only_bounds_recomputable_memos(self):
        body = self.pinned_body()
        raw = ref.wire(body)
        body["messages"].append({"role": "assistant", "content": "done"})
        later = ref.wire(body)
        for capacity in (0, 1, 2):
            cache = ref.Replay(capacity)
            first = cache.process(raw, ROUTE, "original", "aggressive")
            self.assertGreater(first[1]["tools"], 0)
            self.assertGreater(first[1]["logs"], 0)
            for client in ("second", "third"):
                self.assertEqual(cache.process(raw, ROUTE, client, "aggressive"), first)
                self.assertLessEqual(len(cache.prompt_memo), capacity)
            sent, _, _, failed = cache.process(later, ROUTE, "original", "safe")
            self.assertFalse(failed)
            expected = json.loads(first[0])
            expected["messages"].append(body["messages"][-1])
            self.assertEqual(sent, ref.wire(expected))

    def test_store_exceptions_preserve_wire_and_prior_session(self):
        raw = json.dumps(self.pinned_body(), indent=2).encode()
        for attr, method, index in (
            ("cache", "__contains__", 2),
            ("cache", "__setitem__", 2),
            ("prompt_memo", "__contains__", 1),
            ("prompt_memo", "__setitem__", 2),
            ("prompt_memo", "popitem", 2),
        ):
            with self.subTest(attr=attr, method=method, index=index):
                cache = ref.Replay(2)
                first = cache.process(raw, ROUTE, "old", "aggressive")
                self.assertNotEqual(first[0], raw)
                before = cache.cache.copy(), cache.prompt_memo.copy(), cache.prompt_bytes
                original = getattr(cache, attr)
                calls = 0

                def fault(store, *args, **kwargs):
                    nonlocal calls
                    value = getattr(type(original), method)(store, *args, **kwargs)
                    calls += 1
                    if calls == index:
                        raise OSError("injected store error")
                    return value

                store = type("FaultStore", (type(original),), {})(original)
                setattr(type(store), method, fault)
                setattr(cache, attr, store)
                self.assertEqual(cache.process(raw, ROUTE, "new", "aggressive"), (raw, {}, 0, True))
                self.assertEqual((cache.cache, cache.prompt_memo, cache.prompt_bytes), before)
                self.assertEqual(cache.process(raw, ROUTE, "new", "aggressive"), first)
                self.assertEqual(cache.process(raw, ROUTE, "old", "safe")[0], first[0])

    def test_fingerprint(self):
        def key(system, tools):
            return ref.fingerprint(ROUTE, "s", [system], tools, "user")

        self.assertEqual(
            key("hello", [{"a": 1, "b": 2}]),
            key(
                [
                    {"type": "text", "text": "x-anthropic-billing-header: volatile"},
                    {"type": "text", "text": "hello", "cache_control": {}},
                ],
                [{"b": 2, "cache_control": {}, "a": 1}],
            ),
        )
        self.assertNotEqual(key("hello", []), key("different", []))

    def test_prompt_policies_and_replay(self):
        body = corpus.envelope(ROUTE, [])
        text = "  Keep     this   rule.\n" * 80
        block = {"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}
        body["system"] = [block]
        tool = {"type": "tool_definition", "definition": corpus.tools(ROUTE, 1)[0]}
        addition = {"type": "tool_addition", "tool": tool}
        body["messages"].append({"role": "system", "content": [addition]})
        raw = ref.wire(body)
        for mode in ref.MODES:
            cache = ref.Replay()
            sent, credit, reused, failed = cache.process(raw, ROUTE, "s", mode)
            self.assertFalse(failed or reused)
            self.assertEqual(json.loads(sent)["system"], [block])
            self.assertFalse(credit["system"])
            if mode == "passthrough":
                self.assertEqual(raw, sent)
                continue
            if mode == "aggressive":
                self.assertGreater(credit["tools"], 0)
            else:
                self.assertEqual(raw, sent)
            for later in ("aggressive", "balanced", "safe"):
                again, new, reused, failed = cache.process(raw, ROUTE, "s", later)
                self.assertEqual(sent, again)
                self.assertFalse(new or failed)
                self.assertEqual(reused, sum(credit.values()))

    def test_genuine_user_parts(self):
        reminder = "<system-reminder>hidden</system-reminder>"
        parts = [{"type": "text", "text": t} for t in ("first", reminder, reminder * 2 + " second")]
        for route in corpus.ROUTES:
            body = corpus.envelope(route, [])
            msgs = body["input" if route == "openai.responses" else "messages"]
            msgs[-1]["content"] = parts
            msgs.append({"role": "user", "content": reminder})
            self.assertEqual(ref.scan(body, route)[3][0], "first\nsecond")

    def test_unmodified_wire_spans(self):
        body = corpus.envelope(ROUTE, [corpus.logs(0, 80)])
        body["system"] = "preserve ✓"
        body["temperature"] = 1.0
        raw = json.dumps(body, indent=4).encode()
        original = body["messages"][-1]["content"][0]["content"]
        expected = raw.replace(
            json.dumps(original).encode(), ref.wire(ref.logs(original)).encode()
        )
        self.assertEqual(ref.Replay().process(raw, ROUTE, "s", "safe")[0], expected)

    def test_benchmark_preserves_body_wire_bytes(self):
        body = corpus.envelope(ROUTE, [corpus.logs(0, 80)])
        body.update(system="preserve ✓", temperature=1.0)
        raw = json.dumps(body)
        original = body["messages"][-1]["content"][0]["content"]
        expected = raw.replace(json.dumps(original), ref.wire(ref.logs(original)))
        self.assertNotEqual(raw, expected)
        metadata = dict(id="p", category="logs", size_bucket="small", route=ROUTE,
                        session_id="s", nested={"body": {}})
        line = ref.wire(metadata)[:-1] + ', "body" : ' + raw + ', "turn": 1}'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wire.jsonl"
            path.write_text(line + "\n")
            report = ref.benchmark(path, "safe", 1, 0)
        payload, = report["per_payload"]
        self.assertEqual(payload["orig_bytes"], ref.size(raw))
        self.assertEqual(payload["sha256"], ref.sha(expected))
        self.assertEqual(payload["passes"], ["logs"])

    def test_credential_like_tools_recomputed_without_retaining_text(self):
        tools = [dict(name="Read", description="Use api_key=sk-ant-REDACTED here",
                      input_schema={"type": "object"})]
        raw = json.dumps(corpus.envelope(ROUTE, [], tools))
        expected = raw.replace(json.dumps(tools), ref.wire(tools))
        delta = ref.size(raw) - ref.size(expected)
        self.assertGreater(delta, 0)
        cache = ref.Replay()
        for turn, mode in enumerate(("aggressive", "safe", "aggressive")):
            sent, credit, reused, failed = cache.process(raw, ROUTE, "s", mode)
            self.assertFalse(failed)
            self.assertEqual(sent, expected)
            self.assertEqual(credit["tools"], 0 if turn else delta)
            self.assertEqual(reused, delta if turn else 0)
            self.assertFalse(cache.prompt_memo)
            self.assertNotIn("sk-ant-REDACTED", repr(cache.cache))

    def test_fail_open(self):
        for raw in ("{", b"\xff\x00", '{"messages":[],"messages":[]}', ""):
            sent, credit, reused, failed = ref.Replay().process(raw, ROUTE, "s", "safe")
            self.assertEqual(sent, raw)
            self.assertEqual(bool(raw), failed)
            self.assertFalse(credit or reused)

    def test_trajectory(self):
        rows = list(trajectory())
        self.assertEqual(len(rows), 15)
        self.assertEqual(
            audit.TRAJECTORY.read_text(), "".join(map(corpus.screened, rows))
        )
        for previous, current in zip(rows, rows[1:]):
            before, after = previous["body"], current["body"]
            self.assertEqual(before["tools"], after["tools"])
            self.assertEqual(before["system"], after["system"])
            self.assertEqual(
                ref.wire(before["messages"]), ref.wire(after["messages"][:-2])
            )
        checkpoints = [
            i // 2 + 1
            for i, message in enumerate(rows[-1]["body"]["messages"])
            if "cache_control" in message["content"][-1]
        ]
        self.assertEqual(checkpoints, [2, 7, 13])
        for mode in ref.MODES:
            cache = ref.Replay()
            historical = []
            for row in rows:
                raw = ref.wire(row["body"])
                sent, credit, _, failed = cache.process(
                    raw, ROUTE, row["client_session_id"], mode
                )
                self.assertFalse(failed)
                if mode == "passthrough":
                    self.assertEqual(raw, sent)
                messages = json.loads(sent)["messages"]
                results = [m["content"][0]["content"] for m in messages[2::2]]
                self.assertEqual(historical, results[: len(historical)])
                historical = results
                if row["turn"] in (8, 9):
                    self.assertEqual(
                        results[-1],
                        row["body"]["messages"][-1]["content"][0]["content"],
                    )
                if mode == "aggressive":  # Balanced leaves a file this small whole.
                    expected = {
                        2: "slicer",
                        3: "logs",
                        4: "junk",
                        5: "junk",
                        7: "dedup",
                        10: "dedup",
                    }.get(row["turn"])
                    if expected:
                        self.assertGreater(credit[expected], 0)

    def test_schema_and_determinism(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stats.json"
            subprocess.run(
                [
                    sys.executable,
                    ref.__file__,
                    "--corpus",
                    SAMPLE,
                    "--mode",
                    "aggressive",
                    "--warmup",
                    "1",
                    "--iters",
                    "2",
                    "--out",
                    path,
                ],
                check=True,
            )
            report = json.loads(path.read_text())
        self.assertEqual(report["session_replay"]["samples"], 40)
        self.assertEqual(report["cold_isolated"]["samples"], 20)
        self.assertEqual(len(report["per_payload"]), 20)
        self.assertTrue(report["deterministic"])
        self.assertEqual(report["fail_open_count"], 0)
        savings = report["savings"]
        self.assertEqual(set(savings["pass_bytes"]), set(ref.PASSES))
        # System prompts are always verbatim.
        self.assertEqual(savings["pass_bytes"]["system"], 0)
        for name in ("logs", "dedup", "junk", "slicer", "tools"):
            self.assertGreater(savings["pass_bytes"][name], 0)
        self.assertEqual(
            savings["new_stripped_bytes"], sum(savings["pass_bytes"].values())
        )
        self.assertGreater(savings["replayed_stripped_bytes"], 0)
        second = ref.benchmark(SAMPLE, "aggressive", 1, 0)
        self.assertEqual(second["per_payload"], report["per_payload"])
        for item in report["per_payload"]:
            self.assertRegex(item["sha256"], "^[0-9a-f]{64}$")

    def test_sample_coverage(self):
        rows = list(map(json.loads, SAMPLE.read_text().splitlines()))
        self.assertEqual(
            rows,
            list(next_rows for _, next_rows in zip(range(20), corpus.generate(4477))),
        )
        self.assertEqual(len(rows), 20)
        for row in rows:
            self.assertEqual(
                list(corpus.bucket(row["body"])),
                [corpus.BUCKETS.index(row["size_bucket"])] * 2,
            )
            corpus.screened(row)

    def test_offline_audit(self):
        with tempfile.TemporaryDirectory() as tmp:

            def fake_check(cmd, check):
                self.assertEqual(cmd[1:3], ["bench", "cache-check"])
                self.assertEqual(cmd[cmd.index("--restart-turn") + 1], "8")
                cmd[-1].write_text('{"naive_prefix_breaks":2,"prefix_breaks":0}')

            with (
                patch.object(audit.subprocess, "run", fake_check),
                patch.object(
                    sys, "argv", ["audit", "--skip-live", "--results-dir", tmp]
                ),
            ):
                audit.main()
            report = json.loads((Path(tmp) / "bench2_cache_audit.json").read_text())
            self.assertEqual(list(report["part_a"]), list(ref.MODES))
            self.assertTrue(report["part_b"]["skipped"])

    def test_driver_session_continuity(self):
        rows = list(trajectory())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "project"
            audit.prepare(base, rows)
            jobs = []

            def command(cmd, **kw):
                jobs.append(json.loads(kw["input"]))
                self.assertIn("--record", cmd)
                self.assertIn("--openai-upstream", cmd)
                return subprocess.CompletedProcess(cmd, 0, b'{"sessionID":"ses_test"}')

            def capture(path, cursor, driver, mode, turn):
                self.assertEqual(cursor, turn - 1)
                return turn, {"turn": turn}

            with (
                patch.object(audit.subprocess, "run", command),
                patch.object(audit, "read_turn", capture),
            ):
                for mode in audit.MODES[:3]:
                    audit.live_mode(
                        "transfusion", "opencode-nvidia", mode, rows, base, root
                    )
            self.assertEqual(len(jobs), 45)
            self.assertEqual(
                len({(root / m / "SESSION_SALT").read_text() for m in audit.MODES[:3]}),
                3,
            )
            for job in jobs:
                self.assertEqual(job["session"], "" if job["turn"] == 1 else "ses_test")

    def test_audit_rows_and_screening(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.db"
            db = sqlite3.connect(path)
            db.execute(
                "CREATE TABLE requests (route TEXT,status INTEGER,tap_ok INTEGER,fail_open INTEGER,"
                + ",".join(k + " INTEGER DEFAULT 1" for k in audit.METRICS)
                + ")"
            )
            for _ in range(2):
                db.execute(
                    "INSERT INTO requests(route,status,tap_ok,fail_open) VALUES (?,200,1,0)",
                    (ROUTE,),
                )
            db.commit()
            audit.audit_db(path)
            seq, record = audit.read_turn(path, 0, "claude", "safe", 1)
            self.assertEqual(
                (seq, record["api_cache_read"], record["requests"]), (2, 2, 2)
            )
            db.execute("CREATE TABLE traces (data BLOB)")
            db.execute("INSERT INTO traces VALUES (?)", (b"Bearer " + b"x" * 12,))
            db.commit()
            db.close()
            self.assertRaises(RuntimeError, audit.audit_db, path)


if __name__ == "__main__":
    unittest.main()
