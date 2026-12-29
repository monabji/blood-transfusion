"""Live paired 14-turn code-review sessions over ten CPython standard-library modules.

Turns 1-10 each ask Claude Code to read one whole module and count something in a named function.
Turns 11-14 go back to modules already read and ask about functions no earlier prompt named, so an
arm that sliced them away has to fetch them again. Answers are computed from the syntax tree. This is
a read-heavy review workload, chosen to grow the prompt. It makes no edits. Costs use list rates with
the long-prompt tier, from the usage the API reported for each request in the proxy's database, which must match
Claude Code's own token totals. Only numbers are stored, never prompts, code or answers.
"""

import argparse
import ast
import hashlib
import json
import platform
import sysconfig
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bill_breakdown as bill
import run_cache_audit as audit
import run_edit_sessions as live
from benchmark_controls import add_cache_ttl

MODULES = ("shutil statistics pickle traceback dataclasses platform ssl configparser threading optparse").split()
REVISITS = ("shutil", "pickle", "platform", "statistics")
STDLIB = Path(sysconfig.get_path("stdlib"))


def returns(fn):
    """Return statements of `fn`, or None if a nested scope would make the count ambiguous."""
    count, queue = 0, list(ast.iter_child_nodes(fn))
    while queue:
        node = queue.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            return None
        count += isinstance(node, ast.Return)
        queue += ast.iter_child_nodes(node)
    return count


def questions(source):
    """The two longest uniquely named functions with 2 to 7 returns, and their counts."""
    functions = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)]
    names = [f.name for f in functions]
    usable = [(f.end_lineno - f.lineno, f.name, returns(f)) for f in functions if names.count(f.name) == 1]
    ranked = sorted((q for q in usable if q[2] is not None and 2 <= q[2] <= 7), reverse=True)
    return [(name, count) for _, name, count in ranked[:2]]


def plan(modules=MODULES, revisits=REVISITS):
    sources = {m: (STDLIB / f"{m}.py").read_text(encoding="utf-8") for m in modules}
    ask = "how many `return` statements are inside the function `{}`? Reply with only the number."
    turns = [(f"Read all of `{m}.py`. Then answer: " + ask.format(questions(sources[m])[0][0]),
              questions(sources[m])[0][1]) for m in modules]
    turns += [(f"In `{m}.py`, " + ask.format(questions(sources[m])[1][0]), questions(sources[m])[1][1])
              for m in revisits]
    return sources, turns


def answer(raw):
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            return str(event.get("result", "")).strip().strip("*`. ")
    return ""


def session(binary, arm, number, root, ttl, model, sources, turns):
    work, db = root / f"{arm}{number}", root / f"{arm}{number}.db"
    work.mkdir()
    for name, text in sources.items():
        (work / f"{name}.py").write_text(text, encoding="utf-8")
    rates = bill.load_rates(model) if model == audit.CLAUDE else None
    sid, before, cursor, out, error = str(uuid.uuid4()), {}, 0, [], None
    try:
        for i, (prompt, expected) in enumerate(turns, 1):
            captured = []
            parse = lambda raw: captured.append(raw) or audit.parse_stream(raw)  # noqa: E731
            start = time.monotonic()
            streamed, reported, tools = turn(binary, arm, work, db, sid, i == 1, prompt, ttl, model, parse)
            seconds = round(time.monotonic() - start, 3)
            billed, _ = audit.with_background(streamed, reported, before)
            before = reported
            cursor, rows = live.rows_after(db, cursor)
            requests = [split(r, ttl) for r in rows]
            if any(sum(q[k] for q in requests) != sum(q[k] for q in billed) for k in ("input", "read", "output")):
                raise RuntimeError("the proxy and Claude Code disagree about this turn's tokens")
            out.append(dict(
                turn=i, correct=answer(captured[0]) == str(expected), seconds=seconds, requests=requests,
                usd=sum(r["cost_usd"] for r in rows),
                # Only Haiku has a long-prompt price.
                usd_without_tier=sum(bill.request_cost(q, rates) if rates else r["cost_usd"] for q, r in zip(requests, rows)),
                max_prompt=max(bill.prompt_tokens(q) for q in requests), tools=dict(tools),
                http_errors=sum(not 200 <= r["status"] < 300 for r in rows), tap_ok=min(r["tap_ok"] for r in rows),
                **{k: sum(r[k] for r in rows) for k in ("ttft_ms", "proxy_us", "fail_open", "saved_slicer_bytes", "saved_dedup_bytes")}))
            print(arm, number, i, out[-1]["correct"], out[-1]["max_prompt"], round(out[-1]["usd"], 5), seconds, flush=True)
    except RuntimeError as exc:
        error = str(exc)
    finally:
        audit.audit_db(db)
    return dict(arm=arm, session=number, error=error, turns=out)


def split(row, ttl):
    """One request in the shape bill_breakdown prices. The proxy keeps one figure for cache writes of both lifetimes."""
    writes = (row["api_cache_write"], 0) if ttl == "5m" else (0, row["api_cache_write"])
    return dict(input=row["api_input"], read=row["api_cache_read"], write_5m=writes[0], write_1h=writes[1], output=row["api_output"],
                ttft_ms=row["ttft_ms"], total_ms=row["total_ms"], req_bytes=row["req_bytes"], prep_us=row["prep_us"], store_wait_us=row["store_wait_us"])


def turn(binary, arm, work, db, sid, first, prompt, ttl, model, parse):
    proc = audit.subprocess.run(
        [model if part == audit.CLAUDE else part for part in audit.claude_command(binary, arm, db, sid, first, prompt)], cwd=work, env=audit.clean_env(ttl),
        stdin=audit.subprocess.DEVNULL, capture_output=True, check=False, timeout=400)
    if proc.returncode:
        raise RuntimeError(f"exit {proc.returncode}. Agent output suppressed for privacy.")
    return parse(proc.stdout)


def percentile(values, q):
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * q // 100) - 1)] if ordered else None


def summarize(runs, planned):
    out = {}
    for arm in dict.fromkeys(r["arm"] for r in runs):
        sessions = [r for r in runs if r["arm"] == arm]
        turns = [t for r in sessions for t in r["turns"]]
        requests = [q for t in turns for q in t["requests"]]
        out[arm] = dict(
            sessions=len(sessions), complete=all(not r["error"] and len(r["turns"]) == planned for r in sessions),
            correct=sum(t["correct"] for t in turns), answered=len(turns),
            usd=round(sum(t["usd"] for t in turns), 6),
            usd_without_tier=round(sum(t["usd_without_tier"] for t in turns), 6),
            session_usd=[round(sum(t["usd"] for t in r["turns"]), 6) for r in sessions],
            seconds=round(sum(t["seconds"] for t in turns), 1),
            prep_us={q: percentile([r["prep_us"] for r in requests], q) for q in (50, 95, 99, 100)},
            requests=len(requests), requests_over_100k=sum(bill.prompt_tokens(q) > 100_000 for q in requests),
            tokens={k: sum(q[k] for q in requests) for k in ("input", "read", "write_5m", "write_1h", "output")},
            final_prompt=[r["turns"][-1]["max_prompt"] for r in sessions if r["turns"]],
            first_read=[r["turns"][0]["requests"][0]["read"] for r in sessions if r["turns"]],
            fail_open=sum(t["fail_open"] for t in turns), http_errors=sum(t["http_errors"] for t in turns))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_cache_ttl(parser)
    parser.add_argument("--binary", type=Path, default=Path("transfusion"))
    parser.add_argument("--arms", default="passthrough,balanced")
    parser.add_argument("--model", default=audit.CLAUDE)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--turns", type=int, default=0, help="Stop early, for a smoke test")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    sources, turns = plan()
    turns = turns[:args.turns or None]
    arms = args.arms.split(",")
    with tempfile.TemporaryDirectory(prefix="tf-long-") as tmp, ThreadPoolExecutor(args.concurrency) as pool:
        root = Path(tmp).resolve()
        jobs = [pool.submit(session, args.binary.resolve(), arm, i, root, args.cache_ttl, args.model, sources, turns)
                for i in range(args.rounds) for arm in (arms if i % 2 == 0 else arms[::-1])]
        runs = [j.result() for j in jobs]
    report = dict(model=args.model, cache_ttl=args.cache_ttl, python=platform.python_version(),
                  source_sha256={m: hashlib.sha256(s.encode()).hexdigest() for m, s in sources.items()},
                  planned_turns=len(turns), summary=summarize(runs, len(turns)), runs=runs)
    args.out.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report["summary"], indent=1))


if __name__ == "__main__":
    main()
