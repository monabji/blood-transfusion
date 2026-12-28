"""Alternate two local release builds to measure CLI lifecycle overhead without provider calls."""
import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from compare_sessions import percentile


def measure(binary, db):
    start = time.monotonic_ns()
    subprocess.run([binary, "run", "--port", "0", "--quiet", "--db", db, "--", "/usr/bin/true"],
                   check=True, timeout=10)
    return round((time.monotonic_ns() - start) / 1e6, 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    arms = [args.baseline.resolve(), args.candidate.resolve()]
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "timing.db"
        samples = [[], []]
        for i in range(20):
            for arm in (i % 2, 1 - i % 2):
                samples[arm].append(measure(arms[arm], db))
    print(json.dumps({name: dict(median_ms=statistics.median(values), p95_ms=percentile(values, .95),
                                 samples_ms=values)
                      for name, values in zip(("baseline", "candidate"), samples)}, indent=2))


if __name__ == "__main__":
    main()
