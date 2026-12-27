"""Generate seeded, synthetic coding transcripts with measured request sizes."""

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

if __package__:
    from .ref_python.transfusion_ref import SECRET, wire
else:
    from ref_python.transfusion_ref import SECRET, wire

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "bench/fixtures"
MANIFEST = FIXTURES / "corpus_500.manifest.json"
DEFAULT_SEED = 4477
# Snapshots from SOURCE_COMMIT, not the live files, so repo edits cannot change the corpus.
# The .txt suffix keeps them out of Blood tooling; payloads still show the original paths.
SOURCES = FIXTURES / "corpus_sources"
SOURCE_COMMIT = "2167481"
ROUTES = ("anthropic.messages", "openai.chat_completions", "openai.responses")
BUCKETS = (
    "10kb-25kb",
    "25kb-100kb",
    "100kb-250kb",
    "250kb-500kb",
    "500kb-1mb",
    "1mb-2mb",
)
LIMITS = (10, 25, 100, 250, 500, 1024, 2048)
COUNTS = (100, 125, 125, 75, 50, 25)
PATCH = """diff --git a/src/rates.py b/src/rates.py
index d011cca..0abd331 100644
--- a/src/rates.py
+++ b/src/rates.py
@@ -1,3 +1,3 @@
 def apply_rate(amount):
-    return amount * 3
+    return amount * 2
 
"""
FAIL = """=== FAILURES ===
__________________________ test_apply_rate __________________________
Traceback (most recent call last):
  File "/usr/lib/python3.12/site-packages/pytest/runner.py", line 119, in run
  File "/usr/lib/python3.12/site-packages/pytest/hooks.py", line 87, in invoke
  File "tests/test_rates.py", line 31, in test_apply_rate
    assert apply_rate(7) == 14
E   AssertionError: assert 21 == 14
=== short test summary info ===
FAILED tests/test_rates.py::test_apply_rate
"""
RUNNERS = [
    ("pytest -v", "tests/test_rates.py::test_rounding_case_{i} PASSED [ 82%]\n", FAIL),
    (
        "npx jest",
        "PASS packages/ledger/tests/case_{i}.test.ts\n",
        "FAIL ledger.test.ts\nTest Suites: 1 failed\n",
    ),
    (
        "npx vitest run",
        "  ✓ tests/payouts.spec.ts > refund case {i} (3ms)\n",
        "Test Files  1 failed\n",
    ),
    ("cargo test", "test ledger::tests::rounding_{i} ... ok\n", "test result: ok\n"),
    (
        "blood test",
        "test cache replay session {i} ... ok\n",
        "ok listed=150 failed=0\n",
    ),
    (
        "go test -v ./...",
        "=== RUN   TestLedger/Case{i}\n--- PASS: TestLedger/Case{i} (0.01s)\n",
        "ok  \texample.org/ledger\n",
    ),
    (
        "npm ci",
        "npm http fetch GET 200 https://registry.npmjs.org/parser-{i} 73ms\n",
        "added 318 packages\n",
    ),
    (
        "npx webpack",
        "asset dist/chunk.{i}.js 47 KiB [emitted]\n",
        "ERROR in src/index.ts\n",
    ),
    (
        "npx tsc --noEmit && npx eslint src",
        "src/form.ts(61,5): error TS2322: Type 'number' is not assignable to type 'string'.\n",
        "✖ 1 problem\n",
    ),
    ("git fetch && git diff", "Receiving objects:  90% ({i}/98000), 18 MiB\n", PATCH),
    (
        "npm run lint",
        "warning: unused import in src/ledger.ts\n",
        "✖ 1 problem (0 errors, 1 warning)\n",
    ),
    (
        "pytest -v --color=yes",
        "\x1b[32mtests/test_rates.py::test_limit_{i} PASSED\x1b[0m\n",
        FAIL,
    ),
]
LANGS = ("py", "ts", "rs", "go", "cpp", "blood")


def pinned_source(path):
    snapshot = SOURCES / (Path(path).name + ".txt")
    try:
        return snapshot.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FileNotFoundError(
            f"pinned corpus source missing: {snapshot} (snapshot of {path} at "
            f"{SOURCE_COMMIT}); restore it with git checkout"
        ) from None


def corpus_digest(path):
    """Hash the whole file, and each JSONL line without its newline."""
    whole = hashlib.sha256()
    payloads = {}
    with open(path, "rb") as f:
        for number, line in enumerate(f, 1):
            whole.update(line)
            if line.strip():
                digest = hashlib.sha256(line.rstrip(b"\n")).hexdigest()
                payloads[json.loads(line).get("id", f"line {number}")] = digest
    return {"corpus_sha256": whole.hexdigest(), "payloads": payloads}


def manifest_mismatch(digest, manifest):
    """Return None on a match, otherwise a description of what differs."""
    if digest["corpus_sha256"] == manifest["corpus_sha256"]:
        return None
    got, want = digest["payloads"], manifest["payloads"]
    ids = sorted(i for i in got.keys() | want.keys() if got.get(i) != want.get(i))
    shown = ", ".join(ids[:20]) + (", ..." if len(ids) > 20 else "")
    return (
        f"corpus SHA-256 {digest['corpus_sha256']} does not match manifest "
        f"{manifest['corpus_sha256']}; {len(ids)} payloads differ"
        + (f": {shown}" if ids else " (order or line endings changed)")
    )


def source(lang, count, seed=0):
    header = {
        "py": "def NAME(amount: int) -> int:",
        "ts": "export function NAME(amount: number): number {",
        "rs": "pub fn NAME(amount: i32) -> i32 {",
        "go": "func NAME(amount int) int {",
        "cpp": "int NAME(int amount) {",
        "blood": "pub fn NAME(amount: i64) -> i64 {",
    }[lang]
    let = {"ts": "const ", "rs": "let ", "cpp": "int ", "blood": "let "}.get(lang, "")
    assign = " := " if lang == "go" else " = "
    semi = ";" if lang in ("ts", "rs", "cpp") else ""
    out = [{"go": "package ledger\n\n", "blood": "namespace ledger\n\n"}.get(lang, "")]
    for i in range(count):
        name = "apply_rate" if i == 22 else f"plan_{i + seed * 10000}"
        out.append(header.replace("NAME", name) + "\n")
        prev = "amount"
        for j, key in enumerate(
            ("base", "net", "credit", "fees", "tax", "balance", "total")
        ):
            out.append(f"    {let}{key}{assign}{prev} + {(i + j) % 13}{semi}\n")
            prev = key
        out.append(
            "    return total" + semi + "\n" + ("" if lang == "py" else "}\n") + "\n"
        )
    return "".join(out)


def repeat(template, n):
    return "".join(template.replace("{i}", str(i)) for i in range(n))


def logs(index, n):
    command, row, tail = RUNNERS[index % len(RUNNERS)]
    return "Bash", {"command": command}, repeat(row, n) + tail


def junk(index, n):
    i = index % 12
    path, prefix, row, sep, suffix = [
        (
            "package-lock.json",
            '{"lockfileVersion": 3,\n"packages": {\n',
            '  "node_modules/parser-{i}": {"version":"2.0.1"}',
            ",\n",
            "\n}}\n",
        ),
        (
            "rates.json",
            "[",
            '{"id":{i},"currency":"EUR","subtotal":990,"tax":77}',
            ",",
            "]",
        ),
        ("bundle.min.js", "", "function f{i}(v){return v*Math.round(v/2)};", "", ""),
        (
            "diagram.svg",
            '<svg viewBox="0 0 500 500">\n',
            '<path d="M0 0 L{i} 25 Q100 125 150 0 Z"/>\n',
            "",
            "</svg>",
        ),
        (
            "logo.html",
            '<img src="data:image/png;base64,',
            "R0lGODlhAQABAIAAAAUEBA==".rstrip("=") + "AA",
            "",
            '"/>',
        ),
        (
            "Cargo.lock",
            "# This file is automatically @generated by Cargo.\nversion = 4\n",
            '[[package]]\nname = "util-{i}"\nversion = "1.7.2"\n',
            "",
            "",
        ),
        (
            "pnpm-lock.yaml",
            "lockfileVersion: '6.0'\npackages:\n",
            "  /parser-{i}@1.4.3:\n    dev: true\n",
            "",
            "",
        ),
        ("theme.min.css", "", ".card-{i}{color:#223344;margin:0 2px}", "", ""),
        (
            "ledger.json",
            "{",
            '"account_{i}":{"active":true,"balances":[41,77,12]}',
            ",",
            "}",
        ),
        ("rates.csv", "id,region,unit,total\n", "{i},north,EUR,12789\n", "", ""),
        ("rates.tsv", "id\tregion\tunit\ttotal\n", "{i}\tnorth\tEUR\t12789\n", "", ""),
        ("preview.b64", "", "SGVsbG8gVHJhbnNmdXNpb24g", "", ""),
    ][i]
    return (
        "Read",
        {"file_path": path},
        prefix + sep.join(row.replace("{i}", str(j)) for j in range(n)) + suffix,
    )


def tools(route, n):
    result = []
    for i in range(n):
        field = "command" if i == 1 else "file_path"
        desc = (
            "## Workspace operations\n\nInspect the requested project resource without modifying it.   Return detailed diagnostics.\n---\nExamples:\n"
            + "Use a relative path inside the project and preserve source line numbers. "
            * 5
        )
        schema = {
            "type": "object",
            "properties": {
                field: {
                    "type": "string",
                    "description": "The   exact project input. " * 9,
                    "examples": ["src/rates.py"],
                }
            },
            "required": [field],
        }
        t = {
            "name": "Read" if i == 0 else "Bash" if i == 1 else f"inspect_package_{i}",
            "description": desc,
            ("input_schema" if route == ROUTES[0] else "parameters"): schema,
        }
        if route == ROUTES[1]:
            t = {"type": "function", "function": t}
        if route == ROUTES[2]:
            t = {"type": "function", **t}
        result.append(t)
    return result


def envelope(route, actions, schemas=None):
    prompt = "Investigate apply_rate and the failing ledger tests. Preserve unrelated pricing rules."
    system = "You are a coding assistant working on the ledger project."
    msgs = [{"role": "user", "content": prompt}]
    if route == ROUTES[0]:
        body = {
            "model": "claude-haiku-5-5",
            "max_tokens": 1024,
            "system": system,
            "messages": msgs,
        }
    elif route == ROUTES[1]:
        msgs.insert(0, {"role": "system", "content": system})
        body = {"model": "gpt-4.1", "messages": msgs}
    else:
        body = {"model": "gpt-4.1", "instructions": system, "input": msgs}
    if schemas:
        body["tools"] = schemas
    for j, (name, args, data) in enumerate(actions):
        cid = f"call_{j + 1}"
        if route == ROUTES[0]:
            msgs.extend(
                [
                    {
                        "role": "assistant",
                        "content": [
                            {"type": "tool_use", "id": cid, "name": name, "input": args}
                        ],
                    },
                    {
                        "role": "user",
                        "content": [
                            {"type": "tool_result", "tool_use_id": cid, "content": data}
                        ],
                    },
                ]
            )
        elif route == ROUTES[1]:
            msgs.extend(
                [
                    {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "type": "function",
                                "id": cid,
                                "function": {"name": name, "arguments": wire(args)},
                            }
                        ],
                    },
                    {"role": "tool", "tool_call_id": cid, "content": data},
                ]
            )
        else:
            msgs.extend(
                [
                    {
                        "type": "function_call",
                        "name": name,
                        "arguments": wire(args),
                        "call_id": cid,
                    },
                    {"type": "function_call_output", "call_id": cid, "output": data},
                ]
            )
    return body


def screened(row):
    raw = wire(row)
    if SECRET.search(raw) or re.search(
        r"(?i)sk-ant-|nvapi-|x-api-key|authorization|bearer ", raw
    ):
        raise ValueError("unsafe fixture content")
    return raw + "\n"


def bucket(body):
    for data in (json.dumps(body), wire(body)):
        n = len(data.encode())
        yield next(
            (k for k in range(6) if LIMITS[k] * 1024 <= n < LIMITS[k + 1] * 1024), None
        )


def payload(kind, index, n, route):
    if kind == "tools":
        return envelope(route, [], tools(route, n))
    if kind == "logs":
        actions = [logs(index, n)]
    if kind == "junk":
        actions = [junk(index, n)]
    if kind == "slicer":
        lang = LANGS[index % len(LANGS)]
        actions = [
            ("Read", {"file_path": "src/pricing." + lang}, source(lang, n, index))
        ]
    if kind == "mixed":
        real = (
            "package.lock",
            "docs/blood-notes.md",
            "PHASES.md",
            "src/compress/logs.blood",
            "src/compress/dedup.blood",
        )[index % 5]
        excerpt = "\n".join(
            x
            for x in pinned_source(real).splitlines()
            if not re.search(r"(?i)sk-ant-|nvapi-|authorization|bearer |x-api-key", x)
        )
        actions = [
            ("Read", {"file_path": real}, excerpt[: min(n * 15, len(excerpt))]),
            logs(index, n),
            junk(index, n // 2),
        ]
    if kind == "passthrough":
        if index % 3 == 0:
            actions = [
                (
                    "Read",
                    {"file_path": "src/pricing.py", "offset": 1, "limit": n * 10},
                    source("py", n),
                )
            ]
        if index % 3 == 1:
            actions = [
                (
                    "Bash",
                    {"command": "git diff"},
                    repeat(PATCH.replace("rates.py", "rates_{i}.py"), n),
                )
            ]
        if index % 3 == 2:
            actions = [
                (
                    "Read",
                    {"file_path": ".env"},
                    "PUBLIC_ICON=data:text/plain;base64," + "QUJD" * n,
                )
            ]
    return envelope(route, actions, tools(route, 2) if kind == "mixed" else None)


def fitted(kind, index, route, target):
    n = 50
    for _ in range(10):
        body = payload(kind, index, n, route)
        ratio = target / len(json.dumps(body).encode())
        if 0.93 < ratio < 1.07:
            return body
        n = max(1, round(n * ratio))
    return body


def generate(seed):
    rng = random.Random(seed)
    remain = list(COUNTS)
    number = session = 0

    def emit(kind, route, bodies):
        nonlocal number, session
        session += 1
        for turn, body in enumerate(bodies, 1):
            a, b = bucket(body)
            if a is None or a != b or remain[a] <= 0:
                raise ValueError(
                    (kind, number, a, b, len(json.dumps(body)), len(wire(body)))
                )
            remain[a] -= 1
            number += 1
            yield dict(
                id=f"p{number:03}",
                category=kind,
                route=route,
                size_bucket=BUCKETS[a],
                session_id=f"s{session:03}",
                turn=turn,
                body=body,
            )

    def dedup(index, turns, target):
        route = ROUTES[index % 3]
        path = f"reports/balances_{index}.txt"
        row = "Account {i} | EUR | subtotal 12800 | tax 770 | balance 13570\n"
        text = repeat(row, target // 60)
        actions = []
        for turn in range(turns):
            data = text if turn < 2 else text.replace("13570", "13571", 1)
            actions.append(("Read", {"file_path": path}, data))
            yield envelope(route, actions)

    yield from emit("dedup", ROUTES[0], dedup(0, 3, 11200))
    sample = [
        ("logs", 0),
        ("logs", 9),
        *(("junk", i) for i in range(5)),
        *(("slicer", i) for i in range(5)),
        ("tools", 0),
        ("mixed", 0),
        *(("passthrough", i) for i in range(3)),
    ]
    for i, (kind, index) in enumerate(sample):
        route = ROUTES[i % 3]
        yield from emit(kind, route, [fitted(kind, index, route, 15000)])
    for i in range(1, 34):
        yield from emit(
            "dedup",
            ROUTES[i % 3],
            dedup(i, 3 if i <= 31 else 2, (16000, 40000, 94000, 180000, 390000)[i % 5]),
        )
    jobs = [
        (kind, i)
        for kind, start, end in (
            ("logs", 2, 125),
            ("junk", 5, 100),
            ("slicer", 5, 100),
            ("tools", 1, 25),
            ("mixed", 1, 25),
            ("passthrough", 3, 25),
        )
        for i in range(start, end)
    ]
    rng.shuffle(jobs)
    sizes = [i for i, n in enumerate(remain) for _ in range(n)]
    rng.shuffle(sizes)
    # Keep standalone schema lists within the Chat Completions function count limit.
    small = iter(i for i, k in enumerate(sizes) if k < 2 and jobs[i][0] != "tools")
    for i, (kind, _) in enumerate(jobs):
        if kind == "tools" and sizes[i] >= 2:
            j = next(small)
            sizes[i], sizes[j] = sizes[j], sizes[i]
    for (kind, index), k in zip(jobs, sizes, strict=True):
        route = rng.choices(ROUTES, [5, 4, 1])[0]
        lo, hi = LIMITS[k : k + 2]
        target = int((lo + (hi - lo) * rng.uniform(0.32, 0.69)) * 1024)
        yield from emit(kind, route, [fitted(kind, index, route, target)])
    if any(remain):
        raise ValueError(remain)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--out", type=Path, default=ROOT / "bench/data/corpus_500.jsonl")
    p.add_argument(
        "--sample-out", type=Path, default=ROOT / "bench/fixtures/sample_corpus.jsonl"
    )
    a = p.parse_args(argv)
    counts = Counter()
    sample = []
    a.out.parent.mkdir(parents=True, exist_ok=True)
    # Check a temporary file first so a mismatch never replaces an existing corpus.
    partial = a.out.with_name(a.out.name + ".partial")
    with partial.open("w", encoding="utf-8", newline="\n") as f:
        for row in generate(a.seed):
            line = screened(row)
            counts[row["category"]] += 1
            if len(sample) < 20:
                sample.append(line)
            f.write(line)
    data = "".join(sample).encode()
    if len(data) >= 400000:
        raise ValueError("sample too large")
    digest = corpus_digest(partial)
    if a.seed == DEFAULT_SEED:
        mismatch = manifest_mismatch(
            digest, json.loads(MANIFEST.read_text(encoding="utf-8"))
        )
        if mismatch:
            print(f"ERROR: {mismatch}\nNot replacing {a.out}; see {partial}", file=sys.stderr)
            return 1
    partial.replace(a.out)
    a.sample_out.parent.mkdir(parents=True, exist_ok=True)
    a.sample_out.write_bytes(data)
    print(
        f"{sum(counts.values())} payloads, buckets {COUNTS}, categories {dict(counts)}"
    )
    print(f"Sample: {len(sample)} payloads, {len(data)} bytes")
    checked = "matches manifest" if a.seed == DEFAULT_SEED else "custom seed, not checked"
    print(f"SHA-256: {digest['corpus_sha256']} ({checked})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
