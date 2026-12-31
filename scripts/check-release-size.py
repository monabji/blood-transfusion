"""Compare two native builds, ignoring timing and RSS."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path


def run(binary, *args):
    return subprocess.check_output([binary, *args])


def compare(baseline, candidate, corpus):
    for flag in ("--help", "--version"):
        if run(baseline, flag) != run(candidate, flag):
            raise SystemExit(f"Different output for {flag}")

    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "replay.json"
        for mode in ("safe", "balanced", "aggressive", "passthrough"):
            results = []
            for binary in (baseline, candidate):
                run(binary, "bench", "replay", "--mode", mode, "--corpus", corpus,
                    "--iters", "2", "--warmup", "1", "--out", report)
                replay = json.loads(report.read_bytes())
                report.unlink()
                if not replay["deterministic"] or replay["fail_open_count"]:
                    raise SystemExit(f"{binary} {mode} failed replay")
                cache = json.loads(run(
                    binary, "bench", "cache-check", "--mode", mode,
                    "--trajectory", Path(__file__).resolve().parents[1] / "bench/fixtures/trajectory_15turn_anthropic.jsonl",
                    "--restart-turn", "8",
                ))
                if (not cache["restarted"] or not cache["breakpoints_checked"]
                        or cache["prefix_breaks"] or cache["fail_open_count"]):
                    raise SystemExit(f"{binary} {mode} failed cache check")
                results.append((replay["per_payload"], replay["savings"], cache))
            if results[0] != results[1]:
                raise SystemExit(f"Different replay or cache results for {mode}")
            print(f"{mode}: {len(results[0][0])} payloads and "
                  f"{cache['breakpoints_checked']} cache breakpoints matched")

    before, after = baseline.stat().st_size, candidate.stat().st_size
    print(f"{before} -> {after} bytes ({1 - after / before:.1%} smaller)")
    if after >= before:
        raise SystemExit("Candidate did not shrink")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Usage: check-release-size.py BASELINE CANDIDATE CORPUS")
    compare(*(Path(arg).resolve() for arg in sys.argv[1:]))
