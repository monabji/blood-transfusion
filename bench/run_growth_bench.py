#!/usr/bin/env python3
"""Multi-turn growth benchmark: agent sessions that resend everything and append a little each turn.

For every session size it builds one seeded Claude Code shaped session. Turn 0 carries the whole
history (cold: empty caches) and every later turn appends 2-20 KiB (warm). Warm turns also move the
cache_control breakpoint and rewrite the volatile billing header, as the real client does.

Cold and warm are always reported apart. Warm numbers describe a live session only; they are not an
overall average. Pass --baseline-bin to time an older binary on the same bytes and to check that both
binaries send byte-identical requests.

Timing runs hold an flock on --lock so concurrent benchmarks on one machine do not overlap.
"""

import argparse
import fcntl
import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

KIB = 1024
SIZES = {"100KiB": 100 * KIB, "250KiB": 250 * KIB, "500KiB": 500 * KIB, "1MiB": 1024 * KIB, "2MiB": 2048 * KIB}
EPHEMERAL = {"type": "ephemeral"}
WORDS = "session token parser cache header buffer stream request writer index offset policy retry budget".split()


def code(rng, size):
    out, n, line = [], 0, 1
    while n < size:
        name = f"{rng.choice(WORDS)}_{rng.choice(WORDS)}_{rng.randrange(999)}"
        for text in (f"pub fn {name}(input: &str, limit: usize) -> Result<usize, Error> {{",
                     f"    let {rng.choice(WORDS)} = input.len() + {rng.randrange(99)};",
                     f"    if {rng.choice(WORDS)} > limit {{ return Err(Error::new(\"{name} over limit\")); }}",
                     f"    Ok({rng.choice(WORDS)} * {rng.randrange(9)})", "}", ""):
            out.append(f"{line:6d}\t{text}")
            n += len(out[-1]) + 1
            line += 1
    return "\n".join(out)


def log(rng, size):
    out, n = ["=== test session starts ==="], 0
    while n < size:
        state = "FAILED" if rng.random() < 0.01 else "PASSED"
        out.append(f"tests/{rng.choice(WORDS)}/test_{rng.choice(WORDS)}.py::test_{rng.choice(WORDS)}_{rng.randrange(9999)} {state}")
        n += len(out[-1]) + 1
    return "\n".join(out)


def grep(rng, size):
    out, n = [], 0
    while n < size:
        out.append(f"src/{rng.choice(WORDS)}/{rng.choice(WORDS)}.rs:{rng.randrange(900)}:    self.{rng.choice(WORDS)}.{rng.choice(WORDS)}(\"{rng.randrange(10**9)}\")?;")
        n += len(out[-1]) + 1
    return "\n".join(out)


class Session:
    def __init__(self, seed, layout):
        self.rng, self.layout, self.calls, self.messages = random.Random(seed), layout, 0, []
        self.messages.append({"role": "user", "content": [
            {"type": "text", "text": "<system-reminder>\nProject notes.\n</system-reminder>"},
            {"type": "text", "text": "Fix the session token parser so expired tokens are rejected."}]})
        self.tools = [{"name": f"Tool{i}", "description": f"Tool {i}. " + " ".join(self.rng.choices(WORDS, k=120)),
                       "input_schema": {"type": "object", "properties": {w: {"type": "string", "description": " ".join(self.rng.choices(WORDS, k=12))}
                                                                         for w in self.rng.sample(WORDS, 4)}, "required": []}}
                      for i in range(24)]
        self.system = " ".join(self.rng.choices(WORDS, k=1800))

    def step(self, size):
        """One agent step: assistant text plus 1-2 tool calls, then their results."""
        rng, uses, results = self.rng, [], []
        for _ in range(rng.choice((1, 1, 2))):
            self.calls += 1
            tid, kind = f"toolu_{self.calls:024d}", rng.random()
            share = max(size // 2, 200) if uses else size
            if kind < 0.5:
                use = ("Read", {"file_path": f"/repo/src/{rng.choice(WORDS)}/{rng.choice(WORDS)}.rs"}, code)
            elif kind < 0.75:
                use = ("Bash", {"command": "pytest -v", "description": "Run tests"}, log)
            else:
                use = ("Grep", {"pattern": rng.choice(WORDS), "path": "src"}, grep)
            uses.append({"type": "tool_use", "id": tid, "name": use[0], "input": use[1]})
            results.append({"tool_use_id": tid, "type": "tool_result", "content": use[2](rng, share)})
        self.messages.append({"role": "assistant", "content": [{"type": "text", "text": " ".join(rng.choices(WORDS, k=30))}, *uses]})
        self.messages.append({"role": "user", "content": results})
        if rng.random() < 0.12:
            self.messages.append({"role": "assistant", "content": [{"type": "text", "text": "Done with that step."}]})
            self.messages.append({"role": "user", "content": [{"type": "text", "text": f"Now check the {rng.choice(WORDS)} {rng.choice(WORDS)}."}]})

    def body(self, turn):
        messages = [*self.messages]
        last = {**messages[-1], "content": [*messages[-1]["content"]]}
        last["content"][-1] = {**last["content"][-1], "cache_control": EPHEMERAL}
        messages[-1] = last
        system = [{"type": "text", "text": f"x-anthropic-billing-header: cc_version=2.1.358; cc_entrypoint=cli; cch={turn:05x};"},
                  {"type": "text", "text": self.system, "cache_control": EPHEMERAL}]
        fields = {"model": "claude-sonnet-4-20250514", "messages": messages, "system": system, "tools": self.tools,
                  "metadata": {"user_id": "bench"}, "max_tokens": 32000, "stream": True}
        if self.layout == "system-first":
            fields = {k: fields[k] for k in ("model", "max_tokens", "system", "tools", "messages", "metadata", "stream")}
        return json.dumps(fields, separators=(",", ":"), ensure_ascii=False)


def write_corpus(path, label, target, turns, seed, layout):
    sess = Session(seed, layout)
    size = len(sess.body(0))
    while size < target:
        step = sess.rng.randrange(2 * KIB, 20 * KIB)
        sess.step(min(step, max(target - size, 2 * KIB)))
        size += step
    with open(path, "w", encoding="utf-8") as fh:
        for turn in range(turns + 1):
            if turn:
                sess.step(sess.rng.randrange(2 * KIB, 14 * KIB))
            fh.write('{"id":"%s-%03d","category":"growth","route":"anthropic.messages","size_bucket":"%s","session_id":"growth-%s","turn":%d,"body":%s}\n'
                     % (label, turn, "warm" if turn else "cold", label, turn, sess.body(turn)))


def host_state():
    try:
        governor = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor").read_text().strip()
    except OSError:
        governor = "unknown"
    return {"governor": governor, "loadavg": [round(x, 2) for x in os.getloadavg()]}


def run(binary, corpus, mode, iters, lock_path):
    with open(lock_path, "a") as lock, tempfile.NamedTemporaryFile(suffix=".json") as out:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = host_state()
        subprocess.run([binary, "bench", "replay", "--corpus", str(corpus), "--mode", mode, "--iters", str(iters),
                        "--warmup", "1", "--out", out.name], check=True)
        # `bench replay` replaces the file atomically, so reopen it by name.
        report = json.loads(Path(out.name).read_text())
    return report, before


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--transfusion-bin", default="./transfusion")
    ap.add_argument("--baseline-bin", help="older binary to time on the same corpus and compare byte for byte")
    ap.add_argument("--sizes", default=",".join(SIZES))
    ap.add_argument("--mode", default="balanced")
    ap.add_argument("--layout", choices=("messages-first", "system-first"), default="messages-first")
    ap.add_argument("--turns", type=int, default=40, help="warm turns per session")
    ap.add_argument("--iters", type=int, default=5, help="timed fresh sessions per size")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--lock", default="/tmp/transfusion-bench.lock")
    ap.add_argument("--out-json")
    args = ap.parse_args()

    bins = {"after": args.transfusion_bin}
    if args.baseline_bin:
        bins = {"before": args.baseline_bin, **bins}
    rows, ok = [], True
    print(f"mode={args.mode} layout={args.layout} turns={args.turns} iters={args.iters} host={host_state()}")
    print(f"{'size':<8}{'phase':<7}{'binary':<8}{'n':>5}{'p50us':>8}{'p95us':>8}{'p99us':>8}{'rssMiB':>8}")
    for label in args.sizes.split(","):
        with tempfile.TemporaryDirectory(prefix="transfusion-growth-") as tmp:
            corpus = Path(tmp) / "corpus.jsonl"
            write_corpus(corpus, label, SIZES[label], args.turns, args.seed, args.layout)
            hashes = {}
            for name, binary in bins.items():
                report, host = run(binary, corpus, args.mode, args.iters, args.lock)
                hashes[name] = [p["sha256"] for p in report["per_payload"]]
                if report["fail_open_count"] or not report["deterministic"]:
                    ok = False
                    print(f"[FAIL] {label} {name}: fail_open={report['fail_open_count']} deterministic={report['deterministic']}")
                # cold_isolated replays every turn against empty caches, which gives cold a real sample count.
                for phase, stats in (("cold", report["cold_isolated"]), ("warm", report["session_replay"]["by_bucket"]["warm"])):
                    row = {"size": label, "phase": phase, "binary": name, "n": stats.get("samples", stats.get("count")),
                           "p50_us": stats["p50_us"], "p95_us": stats["p95_us"], "p99_us": stats["p99_us"],
                           "peak_rss_kib": report["peak_rss_kib"], "host": host}
                    rows.append(row)
                    print(f"{label:<8}{phase:<7}{name:<8}{row['n']:>5}{row['p50_us']:>8}{row['p95_us']:>8}{row['p99_us']:>8}{row['peak_rss_kib'] / 1024:>8.1f}", flush=True)
            if len(set(map(tuple, hashes.values()))) != 1:
                ok = False
                print(f"[FAIL] {label}: before and after sent different bytes")
    if args.out_json:
        Path(args.out_json).write_text(json.dumps({"mode": args.mode, "layout": args.layout, "turns": args.turns,
                                                   "iters": args.iters, "seed": args.seed, "rows": rows}, indent=2) + "\n")
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
