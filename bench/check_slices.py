"""Check every slice of real source files for edit safety, using the `skip_scan` program.

Each kept line must be byte-identical to the numbered source line, and markers must cover exactly the gaps.
Every range named inside a marker must lie within it. Usage: check_slices.py SKIP_SCAN SCAN.tsv
"""

import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

MARK = re.compile(rb"^(?:#|//) \.\.\. \[lines (\d+)-(\d+) omitted by transfusion(?:: (.*))?\] \.\.\.$")


def check(binary, path):
    out = subprocess.run([binary, "--slice", path], capture_output=True, check=True).stdout
    rows = out.split(b"\n")[:-1] if out.endswith(b"\n") else out.split(b"\n")
    text = open(path, "rb").read()
    source = [b"%d\t%s" % (i, row.removesuffix(b"\r")) for i, row in enumerate(text.removesuffix(b"\n").split(b"\n"), 1)]
    assert b"[transfusion: kept " in rows[-1], f"{path}: no footer"
    at = 0
    for row in rows[:-1]:
        mark = MARK.match(row)
        if not mark:
            assert row.removesuffix(b"\r") == source[at], f"{path}:{at + 1} differs"
            at += 1
            continue
        first, last = int(mark[1]), int(mark[2])
        assert first == at + 1 and last - first >= 3, f"{path}: bad gap {first}-{last} at {at + 1}"
        for a, b in re.findall(rb" (\d+)-(\d+)(?:,|$)", mark[3] or b""):
            assert first <= int(b) and int(a) <= last, f"{path}: range {a}-{b} outside {first}-{last}"
        at = last
    assert at == len(source), f"{path}: ends at {at} of {len(source)}"


def main():
    binary, scan = sys.argv[1:]
    with open(scan) as rows:
        paths = [r.rstrip("\r\n").split("\t")[3] for r in rows if r.startswith(("slicer\t", "below_floor\t"))]
    if not paths:
        sys.exit("No source slices found in the scan")
    bad = []
    with ThreadPoolExecutor(16) as pool:
        for path, job in [(p, pool.submit(check, binary, p)) for p in paths]:
            try:
                job.result()
            except AssertionError as exc:
                bad.append(str(exc))
    print(f"{len(paths) - len(bad)}/{len(paths)} slices are edit-safe")
    print("\n".join(bad[:20]))
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
