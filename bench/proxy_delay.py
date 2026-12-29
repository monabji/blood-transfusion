"""Per-request proxy delay over long sessions, offline and without any model.

Each session is one proxy process and one conversation that grows by one tool result per request, the way
a coding agent sends it. Most results are source files of this machine's Python standard library, numbered
like Claude Code's Read output. A local stub answers at once, so only the proxy's own work is measured.

The proxy records two numbers per request: the time before the request goes upstream, and the part of that
spent waiting for SQLite. Other work after that point streams bytes and never holds the request back.
The first request of a session is listed apart: it also waits for the proxy to open its database.
"""

import argparse
import http.client
import http.server
import json
import os
import platform
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

EVENTS = [
    ("message_start", {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "stub",
     "content": [], "usage": {"input_tokens": 1, "output_tokens": 1}}}),
    ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}}),
    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}),
    ("message_stop", {"type": "message_stop"}),
]
REPLY = "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in EVENTS).encode()
QUERY = ("SELECT req_bytes, prep_us, store_wait_us, proxy_us, fail_open, saved_slicer_bytes, status FROM requests "
         "WHERE route = 'anthropic.messages' AND rowid > ? ORDER BY rowid")


class Stub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(REPLY)))
        self.end_headers()
        self.wfile.write(REPLY)

    def log_message(self, *_):
        pass


def percentile(values, q):
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * q // 100) - 1)] if ordered else None


def child(requests, limit):
    """Runs inside `transfusion run` and plays one conversation."""
    stdlib = Path(sysconfig.get_path("stdlib"))
    files = sorted(p for p in stdlib.glob("*.py") if p.stat().st_size > 4000)
    step = 1 + int(os.environ["TF_DELAY_SEED"])
    files = files[step:] + files[:step]
    messages = [{"role": "user", "content": "Review these modules and fix what is wrong."}]
    tools = [{"name": "Read", "description": "Reads a file", "input_schema": {"type": "object", "properties": {"file_path": {"type": "string"}}}}]
    url = urlsplit(os.environ["TRANSFUSION_PROXY_URL"])
    with closing(http.client.HTTPConnection(url.hostname, url.port, timeout=30)) as conn:
        for i in range(requests):
            if sum(len(str(m["content"])) for m in messages) < limit:
                path = files[i % len(files)]
                lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
                messages += [
                    {"role": "assistant", "content": [{"type": "tool_use", "id": f"toolu_{i}", "name": "Read", "input": {"file_path": str(path)}}]},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{i}",
                                                  "content": "\n".join(f"{n}\t{t}" for n, t in enumerate(lines, 1))}]},
                ]
            else:  # The session is as large as it gets. Keep talking.
                messages += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": f"Go on ({i})."}]
            conn.request("POST", "/v1/messages", json.dumps({"model": "stub", "stream": True, "max_tokens": 9, "tools": tools, "messages": messages}),
                         {"content-type": "application/json", "x-claude-code-session-id": os.environ["TF_DELAY_SESSION"]})
            response = conn.getresponse()
            response.read()
            if response.status != 200:
                raise SystemExit(f"HTTP {response.status}")


def summary(rows):
    out = {}
    for name in ("prep_us", "store_wait_us", "without_store_us", "proxy_us"):
        values = [r[name] for r in rows]
        out[name] = {"p50": percentile(values, 50), "p95": percentile(values, 95), "p99": percentile(values, 99), "max": max(values, default=None)}
    out["requests"] = len(rows)
    out["over_1ms"] = sum(r["prep_us"] > 1000 for r in rows)
    out["fail_open"] = sum(r["fail_open"] for r in rows)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", type=Path, default=Path("transfusion"))
    parser.add_argument("--modes", default="passthrough,balanced")
    parser.add_argument("--sessions", type=int, default=5)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--limit", type=int, default=900_000, help="Stop adding files at this many characters")
    parser.add_argument("--db-dir", type=Path, default=Path.home() / ".cache", help="Where the database lives. Its disk decides the save time.")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        return child(args.requests, args.limit)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    report = dict(python=platform.python_version(), sessions=args.sessions, requests=args.requests, limit=args.limit, modes={})
    with tempfile.TemporaryDirectory(prefix="tf-delay-", dir=args.db_dir) as tmp:
        for mode in args.modes.split(","):
            rows, first, seen = [], [], 0
            for n in range(args.sessions):
                db = Path(tmp) / f"{mode}.db"  # Shared, so every session after the first starts on an existing database.
                env = dict(os.environ, TF_DELAY_SEED=str(n * 7), TF_DELAY_SESSION=f"delay-{mode}-{n}")
                subprocess.run([args.binary.resolve(), "run", "--mode", mode, "--db", db, "--quiet", "--allow-http",
                                "--upstream", f"http://127.0.0.1:{server.server_port}", "--", sys.executable, Path(__file__).resolve(),
                                "--child", "--requests", str(args.requests), "--limit", str(args.limit)], env=env, check=True, timeout=600)
                with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                    conn.row_factory = sqlite3.Row
                    got = [dict(r) for r in conn.execute(QUERY, (seen,))]
                if len(got) != args.requests or any(r["status"] != 200 for r in got):
                    raise SystemExit(f"{mode}: expected {args.requests} successful requests, found {len(got)}")
                seen += len(got)
                first.append(got[0])
                rows += got[1:]
            for r in rows + first:
                r["without_store_us"] = r["prep_us"] - r["store_wait_us"]
            added = [r for r in rows if r["store_wait_us"] > 0]
            near = [r for r in rows if 180_000 <= r["req_bytes"] <= 220_000]
            report["modes"][mode] = dict(all_requests=summary(rows + first), near_200kb=summary(near),
                                         near_200kb_with_store=summary([r for r in near if r["store_wait_us"] > 0]),
                                         all_but_first=summary(rows), first_of_session_us=[r["prep_us"] for r in first], with_new_text=summary(added),
                                         over_500kb=summary([r for r in rows if r["req_bytes"] > 500_000]),
                                         largest_request=max(r["req_bytes"] for r in rows))
    server.shutdown()
    print(json.dumps(report, indent=1))
    if args.out:
        args.out.write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
