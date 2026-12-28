"""Paired, live Claude Code source audits. Only numeric results leave the temp directory."""
import argparse
import json
import sqlite3
import subprocess
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path

from benchmark_controls import add_cache_ttl
from run_cache_audit import CLAUDE, audit_db, claude_command, clean_env, parse_stream

REV = "0f8ea30ef10475c4fed67c72f6fb845d99542232"
CASES = {
    "sizing": (
        ["cache/checkpoint", "cache/fingerprint", "cache/lru"],
        "DEFAULT_CHECKPOINT_SLOTS, PROBED_MARKS, TOOLS_DIGEST_MEMO_SLOTS, MAX_CANON_JSON_DEPTH, "
        "DEFAULT_LRU_MAX_ENTRIES, DEFAULT_SNAPSHOT_LRU_MAX_ENTRIES",
        [16, 64, 8, 64, 8192, 2048],
    ),
    "recognizers": (
        ["compress/logs", "compress/tools", "compress/dedup"],
        "minimum trimmed length in is_pytest_dot_progress_line, count of keys accepted by "
        "is_schema_array_key, byte stride of the first loop of common_suffix_len",
        [6, 4, 8],
    ),
    "boundaries": (
        ["proxy/protocol", "compress/system", "compress/junk"],
        "number of names tested by is_hop_by_hop_header, sys_mcp_threshold for Balanced, "
        "count of nonempty extensions accepted by is_svg_eligible_ext",
        [10, 400, 4],
    ),
}


def correct(raw, expected):
    for line in raw.splitlines():
        event = json.loads(line)
        if event.get("type") == "result":
            answer = event.get("result", "").strip()
            if answer.startswith(("```json\n", "```\n")) and answer.endswith("```"):
                answer = answer.split("\n", 1)[1][:-3]
            try:
                return json.loads(answer) == expected
            except ValueError:
                return False
    return False


def run(binary, mode, work, db, task, cache_ttl="default"):
    files, question, expected = CASES[task]
    names = [Path(file).name + ".blood" for file in files]
    for name, file in zip(names, files):
        (work / name).write_bytes(subprocess.check_output(["git", "show", f"{REV}:src/{file}.blood"]))
    prompt = ("Use parallel Read calls to inspect the three complete source files "
              + ", ".join(names) + " once each. Return only a JSON array of numbers in order: "
              + question + ".")
    cmd = claude_command(binary, mode, db, str(uuid.uuid4()), True, prompt)
    cmd.insert(cmd.index("claude") + 1, "--no-session-persistence")
    start = time.monotonic()
    proc = subprocess.run(cmd, cwd=work, env=clean_env(cache_ttl), stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=180)
    elapsed = round(time.monotonic() - start, 3)
    if proc.returncode:
        raise RuntimeError(f"Client exited {proc.returncode}, output suppressed")
    usage, totals, tools = parse_stream(proc.stdout)
    audit_db(db)
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT req_bytes,api_input,api_cache_read,api_cache_write,api_output,"
            "new_stripped_bytes,saved_slicer_bytes,proxy_us,ttft_ms,status,fail_open,tap_ok "
            "FROM requests WHERE stream=1 ORDER BY rowid")]
    return dict(task=task, mode=mode, cache_ttl=cache_ttl, passed=correct(proc.stdout, expected), seconds=elapsed,
                usage=usage, totals=totals, streams=rows, reads=tools["Read"], calls=sum(tools.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_cache_ttl(parser)
    parser.add_argument("--binary", type=Path, default=Path("transfusion"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    runs = []
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        work = root / "work"
        work.mkdir()
        for i in range(args.rounds):
            for j, task in enumerate(CASES):
                modes = ["passthrough", "balanced"]
                if (i + j) % 2:
                    modes.reverse()
                for mode in modes:
                    row = run(args.binary.resolve(), mode, work, root / f"{len(runs)}.db", task, args.cache_ttl)
                    runs.append(dict(round=i, **row))
                    args.out.write_text(json.dumps(dict(source=REV, model=CLAUDE, runs=runs), indent=2)+"\n")
                    print(task, mode, row["passed"], row["seconds"], row["totals"]["cost_usd"],
                          [(s["saved_slicer_bytes"], s["ttft_ms"]) for s in row["streams"]], flush=True)
                    for file in work.glob("*.blood"):
                        file.unlink()


if __name__ == "__main__":
    main()
