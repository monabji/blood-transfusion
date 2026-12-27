#!/usr/bin/env python3
"""Cross-engine parity verifier for TRANSFUSION (Blood vs Python vs Node.js).

Runs Blood, Python, and Node.js in subprocesses on a sample JSONL corpus across
each requested mode and checks:
  1. fail_open_count == 0 for all 3 engines
  2. deterministic == True and determinism_mismatches == 0 for all 3 engines
  3. Identical SHA-256 and same pass set triggered on each payload (`passes` field)
  4. Aggregate stripped bytes (orig_bytes - sent_bytes) within ±tolerance-pct
  5. passthrough / escape-hatch / sensitive-path payloads remain unmodified
"""

import argparse
from collections import Counter
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def run_engine(cmd, out_path):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    with open(out_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_corpus_meta(corpus_path):
    meta = {}
    with open(corpus_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            meta[rec["id"]] = rec
    return meta


def is_bypass_expected(rec):
    cat = (rec.get("category") or "").lower()
    if cat in ("passthrough", "escape_hatch", "sensitive", "sensitive_path"):
        return True
    if rec.get("expect_passthrough") or rec.get("expect_bypass"):
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Verify Blood, Python, and Node.js parity on a fixture corpus.")
    parser.add_argument("--corpus", default="bench/fixtures/sample_corpus.jsonl")
    parser.add_argument("--transfusion-bin", default="./transfusion")
    parser.add_argument("--python-ref", default="bench/ref_python/transfusion_ref.py")
    parser.add_argument("--node-ref", default="bench/ref_node/transfusion_ref.mjs")
    parser.add_argument("--modes", default="safe,balanced,aggressive")
    parser.add_argument("--tolerance-pct", type=float, default=5.0)
    args = parser.parse_args()

    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    corpus_meta = load_corpus_meta(args.corpus)
    coverage = Counter(
        (rec.get("category") or "flagged").lower()
        for rec in corpus_meta.values() if is_bypass_expected(rec)
    )
    all_ok = True

    with tempfile.TemporaryDirectory(prefix="transfusion-parity-") as tmpdir:
        tmp = Path(tmpdir)
        for mode in modes:
            print(f"\n=== Parity Mode: {mode} ===")
            reports = {}
            cmds = {
                "blood": [
                    args.transfusion_bin,
                    "bench",
                    "replay",
                    "--corpus",
                    args.corpus,
                    "--mode",
                    mode,
                    "--iters",
                    "2",
                    "--warmup",
                    "1",
                    "--out",
                    str(tmp / f"blood_{mode}.json"),
                ],
                "python": [
                    sys.executable,
                    args.python_ref,
                    "--corpus",
                    args.corpus,
                    "--mode",
                    mode,
                    "--iters",
                    "2",
                    "--warmup",
                    "1",
                    "--out",
                    str(tmp / f"python_{mode}.json"),
                ],
                "node": [
                    "node",
                    args.node_ref,
                    "--corpus",
                    args.corpus,
                    "--mode",
                    mode,
                    "--iters",
                    "2",
                    "--warmup",
                    "1",
                    "--out",
                    str(tmp / f"node_{mode}.json"),
                ],
            }

            try:
                for eng, cmd in cmds.items():
                    reports[eng] = run_engine(cmd, tmp / f"{eng}_{mode}.json")
            except Exception as exc:
                print(f"[FAIL] Engine invocation failed in mode '{mode}': {exc}")
                all_ok = False
                continue

            print(f"{'Engine':<10} {'Payloads':>8} {'FailOpen':>9} {'Determ':>8} {'DetMis':>7} {'OrigB':>12} {'SentB':>12} {'StrippedB':>12}")
            print("-" * 86)
            stripped_by_eng = {}
            for eng in ("blood", "python", "node"):
                r = reports[eng]
                orig_b = r["savings"]["orig_bytes"]
                sent_b = r["savings"]["sent_bytes"]
                stripped_b = orig_b - sent_b
                stripped_by_eng[eng] = stripped_b
                det_ok = bool(r["deterministic"]) and r["determinism_mismatches"] == 0
                fo_ok = r["fail_open_count"] == 0
                print(
                    f"{eng:<10} {r['corpus_count']:>8} {r['fail_open_count']:>9} "
                    f"{str(r['deterministic']):>8} {r['determinism_mismatches']:>7} "
                    f"{orig_b:>12} {sent_b:>12} {stripped_b:>12}"
                )
                if not fo_ok:
                    print(f"[FAIL] {eng}: fail_open_count={r['fail_open_count']} (expected 0)")
                    all_ok = False
                if not det_ok:
                    print(
                        f"[FAIL] {eng}: deterministic={r['deterministic']}, "
                        f"determinism_mismatches={r['determinism_mismatches']}"
                    )
                    all_ok = False

            # Check aggregate stripped bytes within ±tolerance-pct
            base_stripped = stripped_by_eng["blood"]
            for eng in ("python", "node"):
                other = stripped_by_eng[eng]
                if base_stripped == 0 and other == 0:
                    continue
                denom = max(abs(base_stripped), abs(other), 1)
                diff_pct = abs(other - base_stripped) * 100.0 / denom
                if diff_pct > args.tolerance_pct:
                    print(
                        f"[FAIL] stripped_bytes delta {eng} vs blood: "
                        f"{other} vs {base_stripped} ({diff_pct:.2f}% > ±{args.tolerance_pct:.2f}%)"
                    )
                    all_ok = False
                else:
                    print(
                        f"[OK]   stripped_bytes delta {eng} vs blood: "
                        f"{diff_pct:.2f}% (<= ±{args.tolerance_pct:.2f}%)"
                    )

            # Check per-payload pass sets and passthrough/bypass invariants
            by_id = {
                eng: {p["id"]: p for p in reports[eng].get("per_payload", [])}
                for eng in ("blood", "python", "node")
            }
            all_ids = sorted(set(corpus_meta) | set(by_id["blood"]) | set(by_id["python"]) | set(by_id["node"]))
            hash_diffs = []
            pass_diffs = []
            bypass_fails = []
            for pid in all_ids:
                hashes = [entries.get(pid, {}).get("sha256") for entries in by_id.values()]
                if not all(hashes) or not hashes[0] == hashes[1] == hashes[2]:
                    hash_diffs.append(pid)
                bp = sorted(by_id["blood"].get(pid, {}).get("passes", []))
                pp = sorted(by_id["python"].get(pid, {}).get("passes", []))
                np_ = sorted(by_id["node"].get(pid, {}).get("passes", []))
                if not (bp == pp == np_):
                    pass_diffs.append((pid, bp, pp, np_))

                rec = corpus_meta.get(pid, {})
                if is_bypass_expected(rec):
                    for eng in ("blood", "python", "node"):
                        entry = by_id[eng].get(pid)
                        if not entry:
                            bypass_fails.append((pid, eng, "missing"))
                        elif entry.get("orig_bytes") is None or entry.get("sent_bytes") != entry["orig_bytes"]:
                            bypass_fails.append(
                                (pid, eng, f"sent={entry.get('sent_bytes')} orig={entry.get('orig_bytes')} passes={entry.get('passes')}")
                            )

            if hash_diffs:
                all_ok = False
                print(f"[FAIL] Missing or mismatched SHA-256 for {len(hash_diffs)} payload(s): {', '.join(hash_diffs)}")
            else:
                print(f"[OK]   All {len(all_ids)} payload SHA-256 hashes match across blood, python, node.")

            if pass_diffs:
                all_ok = False
                print(f"[FAIL] {len(pass_diffs)} payload(s) with differing pass sets:")
                print(f"  {'ID':<12} {'Blood':<28} {'Python':<28} {'Node':<28}")
                for pid, bp, pp, np_ in pass_diffs:
                    print(f"  {pid:<12} {str(bp):<28} {str(pp):<28} {str(np_):<28}")
            else:
                print(f"[OK]   All {len(all_ids)} payload pass sets match across blood, python, node.")

            if bypass_fails:
                all_ok = False
                print(f"[FAIL] {len(bypass_fails)} passthrough/bypass check failure(s):")
                for pid, eng, reason in bypass_fails:
                    print(f"  {pid} ({eng}): {reason}")
            else:
                counts = ", ".join(f"{cat}={count}" for cat, count in sorted(coverage.items()))
                print(f"[OK]   Bypass byte counts verified ({counts or '0 bypass payloads'}).")

    if all_ok:
        print("\nPARITY CHECK PASSED")
        return 0
    print("\nPARITY CHECK FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
