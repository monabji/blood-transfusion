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
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from run_cache_audit import CLAUDE, TRAJECTORY, audit_db, prepare, prompt_for

# USD per million tokens for Claude Haiku 5.5, platform.claude.com pricing, 2026-12-28.
# A request whose prompt exceeds 100,000 tokens pays the higher tier for all its tokens.
LOW = dict(input=0.10, write_5m=0.125, write_1h=0.20, read=0.01, output=0.50)
HIGH = dict(input=0.50, write_5m=0.625, write_1h=1.00, read=0.05, output=2.50)
TIER = 100_000
KINDS = tuple(LOW)


def prompt_tokens(req):
    return sum(req[k] for k in KINDS if k != "output")


def cost(req, tiered=True):
    rates = HIGH if tiered and prompt_tokens(req) > TIER else LOW
    return sum(req[k] * rates[k] for k in KINDS) / 1e6


def clean_env():
    """The user's normal shell: drop variables a parent agent session injected."""
    drop = ("CLAUDE", "ANTHROPIC", "TRANSFUSION", "AI_AGENT")
    return {
        k: v for k, v in os.environ.items()
        if not k.startswith(drop) and k != "ENABLE_TOOL_SEARCH"
    }


def parse_stream(raw):
    """Per-request usage plus Claude Code's own totals, which are cumulative across --resume."""
    requests, result, tools = [], None, Counter()
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            result = event
        inner = event.get("event") or {}
        if inner.get("type") == "message_start":
            u = inner["message"]["usage"]
            made = u.get("cache_creation") or {}
            hour = made.get("ephemeral_1h_input_tokens", 0)
            requests.append(dict(
                input=u["input_tokens"],
                write_1h=hour,
                write_5m=u.get("cache_creation_input_tokens", 0) - hour,
                read=u.get("cache_read_input_tokens", 0),
                output=0,
            ))
        elif inner.get("type") == "message_delta" and requests:
            requests[-1]["output"] = inner["usage"]["output_tokens"]
        elif inner.get("type") == "content_block_start":
            block = inner["content_block"]
            if block["type"] in ("tool_use", "server_tool_use"):
                name = block["name"]
                tools["mcp" if name.startswith("mcp__") else name] += 1
    if result is None or result.get("is_error") or not requests:
        raise RuntimeError("Claude Code turn failed. Output suppressed for privacy.")
    usage = result.get("modelUsage", {})
    reported = dict(
        cost_usd=result["total_cost_usd"],
        read=sum(u["cacheReadInputTokens"] for u in usage.values()),
        write=sum(u["cacheCreationInputTokens"] for u in usage.values()),
        output=sum(u["outputTokens"] for u in usage.values()),
    )
    return requests, reported, tools


def turn(arm, workspace, db, sid, first, prompt):
    cmd = ["claude", "-p", "--model", CLAUDE, "--output-format", "stream-json",
           "--verbose", "--include-partial-messages",
           "--session-id" if first else "--resume", sid]
    if arm["tools"] != "default":
        cmd += ["--tools", arm["tools"]]
    cmd += ["--", prompt]
    if arm["binary"]:
        cmd = [arm["binary"], "run", "--mode=" + arm["mode"], "--db", db, "--quiet", "--"] + cmd
    proc = subprocess.run(cmd, cwd=workspace, env=clean_env(), stdin=subprocess.DEVNULL,
                          capture_output=True, check=False)
    if proc.returncode:
        raise RuntimeError(f"{arm['name']}: exit {proc.returncode}. Output suppressed.")
    return parse_stream(proc.stdout)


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
        over_100k=sum(prompt_tokens(r) > TIER for r in requests),
        first_prompt=prompt_tokens(requests[0]), first_read=requests[0]["read"],
        last_prompt=prompt_tokens(requests[-1]),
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
