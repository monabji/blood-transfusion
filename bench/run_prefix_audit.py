"""Compare Claude Code without a proxy against proxied arms, with equal cache warmth.

The baseline that matters is the user's own Claude Code with no proxy. Every arm
replays the same scripted 15-turn prompts, and every arm is primed first by one
turn in another directory, so its shared prefix is warm and its session prefix
is cold. Usage comes from Claude Code's own stream in all arms.

  --describe DB   component sizes of the first request in a `--record` database
  --arm NAME=TOOLS:BINARY:MODE
                  direct=default:-:- runs the user's Claude Code with no proxy.
                  balanced=default:./transfusion:balanced runs it behind one.
                  TOOLS other than default is passed to claude --tools. A list
                  without ToolSearch makes Claude Code load every MCP schema
                  upfront, so do not read such an arm as normal usage.

Tool choices are up to the model, so requests per session vary between runs.
Only totals are printed. Agent text, prompts and MCP server names are not.
"""

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import bill_breakdown as bill
from run_cache_audit import (
    CLAUDE, DIRECT, TRAJECTORY, audit_db, claude_turn, prepare, prompt_for)

RATES, TIER = bill.load_rates(CLAUDE), bill.load_tier(CLAUDE)
KINDS = bill.TOKENS


def cost(req, tiered=True):
    return bill.request_cost(req, RATES, TIER if tiered else None)


def turn(arm, workspace, db, sid, first, prompt):
    return claude_turn(arm["binary"], arm["mode"] if arm["binary"] else DIRECT, workspace, db,
                       sid, first, prompt, None if arm["tools"] == "default" else arm["tools"])


def prime(arm, root):
    workspace = root / f"p{arm['index']}"
    workspace.mkdir()
    turn(arm, workspace, root / f"p{arm['index']}.db", str(uuid.uuid4()), True, "Reply with ok.")


def session(arm, root, base, rows):
    workspace, db = root / f"w{arm['index']}", root / f"w{arm['index']}.db"
    shutil.copytree(base, workspace)
    sid, salt = str(uuid.uuid4()), uuid.uuid4().hex
    requests, reported, tools, turns, error = [], {}, Counter(), [], None
    for row in rows:
        try:
            got, said, used = turn(arm, workspace, db, sid, row["turn"] == 1,
                                   prompt_for(workspace, row, salt))
        except RuntimeError as e:
            error = f"turn {row['turn']}: {e}"
            break
        requests += got
        reported = said
        tools.update(used)
        turns.append(dict(turn=row["turn"], requests=len(got), cost_usd=sum(map(cost, got))))
    if not requests:
        return dict(arm=arm["name"], error=error)
    # Same tokens, but as if nobody had warmed the shared prefix.
    cold = dict(requests[0], read=0, write_1h=requests[0]["write_1h"] + requests[0]["read"])
    out = dict(
        arm=arm["name"], error=error, turns=len(turns), requests=len(requests),
        over_100k=sum(bill.prompt_tokens(r) > TIER[0] for r in requests),
        first_prompt=bill.prompt_tokens(requests[0]), first_read=requests[0]["read"],
        last_prompt=bill.prompt_tokens(requests[-1]),
        tokens={k: sum(r[k] for r in requests) for k in KINDS},
        cost_usd=sum(map(cost, requests)),
        cost_usd_untiered=sum(cost(r, tiered=False) for r in requests),
        cost_usd_cold=sum(map(cost, [cold, *requests[1:]])),
        claude_reported=reported, tools=dict(tools), per_turn=turns,
    )
    if arm["binary"]:
        audit_db(db)
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            out["proxy_check"] = dict(zip(
                ("requests", "read", "write", "fail_open", "http_errors", "stripped_bytes"),
                conn.execute(
                    "SELECT count(*), sum(api_cache_read), sum(api_cache_write), sum(fail_open),"
                    " sum(status NOT BETWEEN 200 AND 299), sum(new_stripped_bytes)"
                    " FROM requests WHERE route='anthropic.messages'").fetchone()))
    return out


def size(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def describe(db):
    """Print bytes per component of the first recorded Messages request."""
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT req_body FROM traces WHERE route='anthropic.messages'"
                           " ORDER BY ts LIMIT 1").fetchone()
    if not row:
        raise SystemExit("no recorded Messages request, rerun the proxy with --record")
    body = json.loads(row[0])
    labels, sizes = {}, Counter()
    for tool in body.get("tools", []):
        name = tool.get("name", tool.get("type", "?"))
        state = "deferred" if tool.get("defer_loading") else "upfront"
        if name.startswith("mcp__"):
            server = labels.setdefault(name.split("__")[1], f"MCP server {len(labels) + 1}")
            sizes[f"{server} ({state})"] += size(tool)
        else:
            sizes[f"tool {name} ({state})"] += size(tool)
    sizes["system prompt"] = size(body.get("system", ""))
    for message in body["messages"]:
        sizes[f"messages, role {message['role']}"] += size(message["content"])
    for name, n in sizes.most_common():
        print(f"{n:>9} bytes  {name}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--describe", type=Path, metavar="DB")
    p.add_argument("--arm", action="append", default=[], metavar="NAME=TOOLS:BINARY:MODE")
    p.add_argument("--turns", type=int, default=15)
    p.add_argument("--out", type=Path, help="write the summary JSON here")
    args = p.parse_args()
    if args.describe:
        return describe(args.describe)
    if not args.arm:
        p.error("nothing to do: pass --describe or at least one --arm")
    arms = []
    for index, spec in enumerate(args.arm):
        name, _, rest = spec.partition("=")
        parts = rest.split(":")
        if not name or len(parts) != 3:
            p.error(f"bad --arm {spec!r}")
        tools, binary, mode = parts
        arms.append(dict(index=index, name=name, tools=tools, mode=mode,
                         binary=None if binary == "-" else str(Path(binary).resolve(strict=True))))
    rows = [json.loads(x) for x in TRAJECTORY.read_text().splitlines()][:args.turns]
    with tempfile.TemporaryDirectory(prefix="tf-prefix-") as tmp:
        root = Path(tmp).resolve()
        prepare(root / "base", rows)
        with ThreadPoolExecutor(len(arms)) as pool:
            list(pool.map(lambda a: prime(a, root), arms))
            results = list(pool.map(lambda a: session(a, root, root / "base", rows), arms))
    text = json.dumps(results, indent=1)
    if args.out:
        args.out.write_text(text + "\n")
    print(text)
    if any(r["error"] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    sys.exit(main())
