"""Opt-in offline cases from the Transfusion benchmark tree. Requires the pinned Git object."""

from functools import lru_cache
from pathlib import Path
import subprocess

from .catalog import TaskSpec

REVISION = "eb1615a5e358d6a3afc91130675df0a552dbc819"
REPORT = "results/bench1_microbench.json"
GOLDEN_CSVS = ("results/bench1_latency_by_bucket.csv", "results/bench1_pass_attribution.csv")
SOURCE = "run_microbench.py"
COMMAND = ("python3", "-m", "unittest", "discover", "-s", "tests", "-v")


@lru_cache(maxsize=None)
def snapshot(path):
    return subprocess.check_output(
        ["git", "show", f"{REVISION}:bench/{path}"], cwd=Path(__file__).parent
    ).decode("utf-8")


PRELUDE = '''import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_microbench as bench

REPORT = Path("results/bench1_microbench.json")
RUNS = json.loads(REPORT.read_text())["runs"]
'''


def debug():
    prompt = """Repair measured parity validation in run_microbench.py. Matching corrupt
reports currently pass. For every engine reject non-lowercase-hex SHA256 values,
negative or non-integer byte counts (including booleans), and non-boolean or true
row fail_open flags. Raise ValueError naming mode, engine and payload ID. Preserve
order independence, pass multiplicity, and valid zero or expanded outputs."""
    visible = '''
class Corruption(unittest.TestCase):
    def test_shared_damage(self):
        for key, value in [("sha256", "z"*64), ("orig_bytes", -1), ("sent_bytes", 2.5)]:
            runs = json.loads(REPORT.read_text())["runs"]["safe"]
            ids = [r["id"] for r in runs["blood"]["per_payload"]]
            for report in runs.values():
                report["per_payload"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "safe/blood.*p001"):
                bench.check_measured_runs("safe", runs, ids)
'''
    hidden = '''
class EdgeCases(unittest.TestCase):
    def test_validation(self):
        for key, value in [("sha256", 5), ("sha256", "A"*64), ("fail_open", 0),
                           ("orig_bytes", False), ("sent_bytes", True), ("sent_bytes", -2)]:
            row = dict(RUNS["safe"]["blood"]["per_payload"][0], orig_bytes=0, sent_bytes=1)
            runs = {e: dict(r, corpus_count=1, per_payload=[dict(row)])
                    for e, r in RUNS["safe"].items()}
            bench.check_measured_runs("safe", runs, ["p001"])
            runs["python"]["per_payload"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "safe/python.*p001"):
                bench.check_measured_runs("safe", runs, ["p001"])
'''
    fix = [('if (not digest or len(digest) != 64 or row["fail_open"]',
            '''if (not isinstance(digest, str) or len(digest) != 64
                    or any(c not in "0123456789abcdef" for c in digest)
                    or any(type(n) is not int or n < 0 for n in signature[1:3])
                    or row["fail_open"] is not False''')]
    return "Debug measured parity", prompt, visible, hidden, {SOURCE: fix}


def refactor():
    prompt = """Separate both CSV projections in run_microbench.py from file I/O.
Expose iter_buckets(runs) and iter_attribution(runs) as lazy single-pass iterators
of dictionaries. Route each existing writer through its iterator exactly once.
Preserve column order, headers on empty input, directory creation, numeric defaults,
scope and bucket ordering, and all published CSV values. Do not mutate reports."""
    visible = '''
class Exports(unittest.TestCase):
    def test_golden(self):
        for name, suffix in [("buckets", "latency_by_bucket"), ("attribution", "pass_attribution")]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                rows = getattr(bench, "iter_" + name)(RUNS)
                self.assertIs(iter(rows), rows)
                path = Path(tmp)/"nested"/"out.csv"
                getattr(bench, "write_" + name + "_csv")(path, RUNS)
                self.assertEqual(path.read_text(), Path("results/bench1_" + suffix + ".csv").read_text())
                with path.open() as f:
                    self.assertEqual([{k:str(v) for k,v in r.items()} for r in rows], list(csv.DictReader(f)))
'''
    hidden = '''
class Delegation(unittest.TestCase):
    def test_stream(self):
        for name in ("buckets", "attribution"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                data = {"x":{"e":{"cold_isolated":{"by_bucket":{"z":{}, "a":{}}}}}, "later":None}
                rows = getattr(bench, "iter_" + name)(data)
                first = next(rows)
                self.assertEqual(first["mode"], "x")
                if name == "buckets":
                    self.assertEqual((first["size_bucket"], first["mean_us"]), ("a", 0.0))
                else:
                    self.assertEqual(first["tools_bytes"], 0)
                writer = getattr(bench, "write_" + name + "_csv")
                path = Path(tmp)/"empty.csv"
                writer(path, {})
                self.assertEqual(len(path.read_text().splitlines()), 1)
                with patch.object(bench, "iter_" + name, return_value=iter([first])) as spy:
                    writer(path, {})
                    spy.assert_called_once_with({})
                    self.assertEqual(len(path.read_text().splitlines()), 2)
'''
    def extract(source):
        import textwrap
        for name in ("buckets", "attribution"):
            start = source.index("        for mode,", source.index(f"def write_{name}_csv"))
            end = source.index("\n\ndef ", start)
            body = textwrap.indent(textwrap.dedent(source[start:end]), "    ")
            body = body.replace("w.writerow(", "yield (")
            source = (source[:start] + f"        w.writerows(iter_{name}(runs))\n\n\n"
                      + f"def iter_{name}(runs):\n" + body + source[end:])
        return source
    return "Extract streaming CSV projections", prompt, visible, hidden, {SOURCE: extract}


def implement():
    prompt = """Add category_report.py with CLI python3 category_report.py REPORT MODE.
Use run_microbench.check_measured_runs with Blood IDs before emitting anything.
On invalid parity exit nonzero with empty stdout. For valid reports print a JSON
array sorted by category, aggregating Blood rows only. Each object has category,
count, orig_bytes, sent_bytes and saved_bytes (signed original minus sent total).
Keep zero and negative savings. Support any mode key, reordered engines and rows."""
    visible = '''
class Categories(unittest.TestCase):
    def test_published(self):
        for mode in RUNS:
            output = subprocess.check_output([sys.executable, "category_report.py", REPORT, mode])
            rows = json.loads(output)
            self.assertEqual(len(rows), 7)
            self.assertEqual(sum(r["count"] for r in rows), 500)
            for key in ("orig_bytes", "sent_bytes"):
                self.assertEqual(sum(r[key] for r in rows), RUNS[mode]["blood"]["savings"][key])
'''
    hidden = '''
class Unpublished(unittest.TestCase):
    def test_custom(self):
        runs = json.loads(REPORT.read_text())["runs"]["safe"]
        for engine, report in runs.items():
            rows = report["per_payload"][:3]
            for row, cat, size in zip(rows, ["z", "a", "z"], [2, 1, 4]):
                row.update(category=cat, orig_bytes=1, sent_bytes=size)
            report.update(corpus_count=3, per_payload=rows if engine=="blood" else rows[::-1])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"custom.json"
            def run():
                path.write_text(json.dumps({"runs":{"custom":runs}}))
                return subprocess.run([sys.executable, "category_report.py", path, "custom"], capture_output=True)
            self.assertEqual(json.loads(run().stdout), [
                dict(category="a", count=1, orig_bytes=1, sent_bytes=1, saved_bytes=0),
                dict(category="z", count=2, orig_bytes=2, sent_bytes=6, saved_bytes=-4)])
            runs["node"]["per_payload"][1]["sent_bytes"] += 1
            bad = run()
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(bad.stdout, b"")
'''
    solution = '''import json
import sys
from pathlib import Path
from run_microbench import check_measured_runs

path, mode = sys.argv[1:]
runs = json.loads(Path(path).read_text())["runs"][mode]
rows = runs["blood"]["per_payload"]
check_measured_runs(mode, runs, [row["id"] for row in rows])
groups = {}
for row in rows:
    key = row["category"]
    group = groups.setdefault(key, dict(category=key, count=0, orig_bytes=0, sent_bytes=0, saved_bytes=0))
    group["count"] += 1
    for field in ("orig_bytes", "sent_bytes"):
        group[field] += row[field]
    group["saved_bytes"] += row["orig_bytes"] - row["sent_bytes"]
print(json.dumps([groups[key] for key in sorted(groups)]))
'''
    return "Implement category report", prompt, visible, hidden, {"category_report.py": solution}


CASES = {"repo_debug_parity": debug, "repo_refactor_csv": refactor, "repo_implement_categories": implement}


def repository_task(task_id):
    title, prompt, visible, hidden, fix = CASES[task_id]()
    files = {path: snapshot(path) for path in (
        SOURCE, "generate_corpus.py", "ref_python/transfusion_ref.py", REPORT,
        *GOLDEN_CSVS,
    )}
    prompt += "\nWork offline. Leave tests and results unchanged. Run " + " ".join(COMMAND)
    files["README.md"] = f"# {title}\n\nTransfusion bench/ at {REVISION}.\n\n{prompt}\n"
    files["tests/test_microbench_parity.py"] = snapshot("test_microbench_parity.py")
    files["tests/test_contract.py"] = PRELUDE + visible
    return TaskSpec(task_id, "python", title, prompt, COMMAND, files,
                    {"tests/test_hidden_contract.py": PRELUDE + hidden}, fix, SOURCE, REPORT)
