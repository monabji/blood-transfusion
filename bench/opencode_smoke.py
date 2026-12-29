"""Ask a real OpenCode client to read a local file using a scripted, offline Chat Completions server."""
import argparse
import http.server
import json
import os
import shutil
import sqlite3
import subprocess
import sysconfig
import tempfile
import threading
from contextlib import closing
from pathlib import Path

from run_luna import proxy


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = json.dumps(body["messages"])
        if "context-check-715" in messages and "Skip narration." in messages and "Read uuid.py" in messages:
            self.server.saw_context = True
        result = next((m["content"] for m in body["messages"] if m["role"] == "tool"), None)
        chunks = [{"role": "assistant"}]
        if result is None and any(t.get("function", {}).get("name") == "read" for t in body.get("tools", [])):
            args = {"path": str(self.server.path)}
            if self.server.ranged:
                args.update(offset=10, limit=900)
            chunks.append({"tool_calls": [{"index": 0, "id": "read1", "type": "function",
                                           "function": {"name": "read", "arguments": json.dumps(args)}}]})
            finish = "tool_calls"
        else:
            if result is not None:
                self.server.results.append(result)
            chunks.append({"content": "Done"})
            finish = "stop"
        chunks.append({})
        reply = ""
        for i, delta in enumerate(chunks):
            choice = dict(index=0, delta=delta, finish_reason=finish if i == len(chunks)-1 else None)
            reply += "data: " + json.dumps(dict(id="test", object="chat.completion.chunk", model="local", choices=[choice])) + "\n\n"
        data = (reply + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def run(binary, work, server, mode, ranged):
    server.ranged, server.results, server.saw_context = ranged, [], False
    db = work.parent / f"{mode}-{ranged}.db"
    with proxy(binary, mode, db, f"http://127.0.0.1:{server.server_port}") as port:
        provider = {"npm": "@ai-sdk/openai-compatible", "name": "Fixture", "options": {"baseURL": f"http://127.0.0.1:{port}/v1",
                    "apiKey": "local-fixture"}, "models": {"local": {"name": "local"}}}
        config = dict(provider={"fixture": provider}, enabled_providers=["fixture"], permission={"*": "deny", "read": "allow"})
        env = dict(HOME=str(work.parent), PATH=os.environ["PATH"], OPENCODE_CONFIG_CONTENT=json.dumps(config),
                   OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_MODELS_FETCH="1")
        (work / "excerpt.txt").write_text("ignore first line\ncontext-check-715\n")
        done = subprocess.run([binary, "run", "--quiet", "--db", str(work.parent / "wrapper.db"),
                               "--context-file", "excerpt.txt", "--context-start", "2", "--compact-reply",
                               "--", shutil.which("opencode"), "run", "--standalone", "--archived", "--format", "json",
                              "-m", "fixture/local", "--", "Read uuid.py and inspect `uuid1`."], cwd=work, env=env,
                              capture_output=True, timeout=60)
        assert server.saw_context, "OpenCode missed the task, excerpt or compact instruction"
        if done.returncode or not server.results:
            raise RuntimeError(f"OpenCode failed {done.returncode}, no file read")
    with closing(sqlite3.connect(db)) as conn:
        saved, failures = conn.execute("select sum(saved_slicer_bytes),sum(fail_open) from requests").fetchone()
    assert not failures
    return server.results[-1], saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("transfusion"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub) as server:
        work = Path(tmp) / "repo"
        work.mkdir()
        server.path = work / "uuid.py"
        shutil.copyfile(Path(sysconfig.get_path("stdlib")) / "uuid.py", server.path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for ranged in (False, True):
                raw, _ = run(args.binary.resolve(), work, server, "passthrough", ranged)
                sent, saved = run(args.binary.resolve(), work, server, "balanced", ranged)
                if ranged:
                    assert sent == raw and saved == 0 and "lines 10-909" in sent
                else:
                    assert saved > 0 and "omitted by transfusion" in sent and "def uuid1(" in sent
                print("range" if ranged else "whole", len(raw.encode()), len(sent.encode()), saved)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
