"""Summarize local, pinned source checkouts without publishing paths or snippets."""
import argparse
import json
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

EXTENSIONS = ".c .h .cpp .cc .hpp .py .go .rs .js .jsx .ts .tsx".split()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.home() / ".cache/tf-repos")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    revisions = {}
    files = []
    for repo in sorted(root.iterdir()):
        if not (repo / ".git").is_dir():
            continue
        revisions[repo.name] = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
        files.extend(path for path in repo.rglob("*") if path.suffix in EXTENSIONS and not path.is_symlink()
                     and path.is_file() and 16384 <= path.stat().st_size <= 500000 and path.read_bytes().count(b"\n") > 250)
    if not files:
        raise SystemExit("No eligible source files")
    with tempfile.TemporaryDirectory() as tmp:
        paths = Path(tmp) / "paths"
        paths.write_text("".join(f"{p}\n" for p in sorted(files)))
        result = subprocess.run(["blood", "run", "--release", "transfusion.skip_scan.main", "--", paths],
                                stdout=subprocess.PIPE, text=True, check=True)
    reasons, by_repo = Counter(), {}
    for line in result.stdout.splitlines():
        reason, before, after, path = line.split("\t", 3)
        reasons[reason] += 1
        name = Path(path).relative_to(root).parts[0]
        by_repo.setdefault(name, Counter()).update(files=1, original=int(before), sent=int(after))
    report = dict(revisions=revisions, candidates=len(files), unreadable=len(files)-sum(reasons.values()),
                  reasons=reasons, repositories=by_repo)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
