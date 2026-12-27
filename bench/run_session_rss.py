#!/usr/bin/env python3
"""Memory and warm latency of the real proxy while many ~2 MiB agent sessions grow at the same time.

Each session sends its whole history once (cold), then a few turns that append a little (warm). All
sessions send each turn together, so latency includes contention between them. A local stand-in answers
every request; nothing leaves the machine. Warm and cold are reported apart.
"""

import argparse
import fcntl
import hashlib
import http.client
import http.server
import json
import re
import signal
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from run_growth_bench import SIZES, Session, host_state

REPLY = b'{"model":"m","usage":{"input_tokens":5,"output_tokens":1}}'


class Upstream(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    request_queue_size = 128


def make_handler(received):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["content-length"]))
            received[self.headers["x-bench-id"]] = hashlib.sha256(body).hexdigest()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(REPLY)))
            self.end_headers()
            self.wfile.write(REPLY)
    return Handler


def bodies(index, turns):
    sess = Session(1000 + index, "messages-first")
    size = len(sess.body(0))
    while size < SIZES["2MiB"]:
        step = sess.rng.randrange(2048, 20480)
        sess.step(step)
        size += step
    out = []
    for turn in range(turns + 1):
        if turn:
            sess.step(sess.rng.randrange(2048, 14336))
        out.append(sess.body(turn).encode())
    return out


def status_mib(pid, field):
    return round(int(re.search(rf"{field}:\s+(\d+)", Path(f"/proc/{pid}/status").read_text()).group(1)) / 1024, 1)


def pct(values, p):
    values = sorted(values)
    return values[(len(values) * p - 1) // 100]


def measure(binary, sessions, use_db, mode):
    received, codes = {}, []
    upstream = Upstream(("127.0.0.1", 0), make_handler(received))
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="transfusion-rss-") as tmp:
        cmd = [binary, "--port", "0", "--mode", mode, "--upstream", f"http://127.0.0.1:{upstream.server_port}", "--allow-http", "--no-hud"]
        cmd += ["--db", f"{tmp}/bench.sqlite"] if use_db else ["--no-db"]
        host = host_state()
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        port = int(re.search(r"listening on http://127\.0\.0\.1:(\d+)", proc.stderr.readline()).group(1))
        logs = []
        reader = threading.Thread(target=lambda: logs.extend(proc.stderr), daemon=True)
        reader.start()
        idle = status_mib(proc.pid, "VmRSS")
        barrier = threading.Barrier(len(sessions))

        def drive(index):
            for turn, body in enumerate(sessions[index]):
                barrier.wait()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                conn.request("POST", "/v1/messages", body=body, headers={"content-type": "application/json", "x-bench-id": f"{index}-{turn}"})
                reply = conn.getresponse()
                reply.read()
                codes.append(reply.status)
                conn.close()

        threads = [threading.Thread(target=drive, args=(i,)) for i in range(len(sessions))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        time.sleep(0.5)
        rss, peak = status_mib(proc.pid, "VmRSS"), status_mib(proc.pid, "VmHWM")
        proc.send_signal(signal.SIGINT)
        proc.wait(20)
        reader.join(5)
    upstream.shutdown()
    upstream.server_close()
    local = [int(us) for line in logs for us in re.findall(r"local=(\d+)us", line)]
    n = len(sessions)
    expected = n * len(sessions[0])
    if codes != [200] * expected or len(local) != expected:
        raise SystemExit(f"incomplete run: {len(codes)} replies, {len(local)} log lines, expected {expected}")
    # A barrier starts every turn, so the first n requests logged are the cold ones.
    return {"idle_mib": idle, "rss_mib": rss, "peak_mib": peak, "cold_p50_us": pct(local[:n], 50),
            "warm_p50_us": pct(local[n:], 50), "warm_p95_us": pct(local[n:], 95), "host": host}, received


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--transfusion-bin", default="./transfusion")
    ap.add_argument("--baseline-bin", help="older binary to measure on the same bytes and compare byte for byte")
    ap.add_argument("--sessions", default="8,16")
    ap.add_argument("--turns", type=int, default=8, help="warm turns per session")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--mode", default="balanced")
    ap.add_argument("--lock", default="/tmp/transfusion-bench.lock")
    ap.add_argument("--out-json")
    args = ap.parse_args()
    bins = {"after": args.transfusion_bin}
    if args.baseline_bin:
        bins = {"before": args.baseline_bin, **bins}
    counts = [int(n) for n in args.sessions.split(",")]
    corpus = [bodies(i, args.turns) for i in range(max(counts))]
    rows, sent = [], {}
    with open(args.lock, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for repeat in range(args.repeats):
            for use_db in (False, True):
                for n in counts:
                    for name, binary in bins.items():
                        row, received = measure(binary, corpus[:n], use_db, args.mode)
                        if sent.setdefault((n, use_db), received) != received:
                            raise SystemExit(f"{name}: sent different bytes")
                        row = {"sessions": n, "store": "sqlite" if use_db else "memory", "binary": name, "repeat": repeat, **row}
                        rows.append(row)
                        print({k: v for k, v in row.items() if k != "host"}, flush=True)
    if args.out_json:
        Path(args.out_json).write_text(json.dumps({
            "mode": args.mode, "warm_turns": args.turns, "repeats": args.repeats,
            "last_bodies_mib": {str(n): round(sum(len(b[-1]) for b in corpus[:n]) / 2**20, 1) for n in counts}, "rows": rows}, indent=2) + "\n")


if __name__ == "__main__":
    main()
