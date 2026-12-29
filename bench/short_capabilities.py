"""Live smoke check. Require distinct values from a local skill, MCP tool and stdin."""
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile


def serve(marker):
    value = secrets.token_hex(8)
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        method = req["method"]
        if method == "initialize":
            result = dict(protocolVersion=req["params"]["protocolVersion"], capabilities={"tools": {}},
                          serverInfo=dict(name="txprobe", version="1.0"))
        elif method == "tools/list":
            result = dict(tools=[dict(name="read_probe", description="Read the test value",
                                      inputSchema={"type": "object", "properties": {}})])
        elif method == "tools/call" and req["params"]["name"] == "read_probe":
            result = dict(content=[dict(type="text", text=value)])
            Path(marker).write_text(value)
        else:
            result = {}
        print(json.dumps(dict(jsonrpc="2.0", id=req["id"], result=result)), flush=True)


def probe(binary, model):
    skill, source = [secrets.token_hex(8) for _ in range(2)]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "project"
        marker = Path(tmp) / "called"
        luna = model == "gpt-6-luna"
        folder = root / (".agents" if luna else ".claude") / "skills" / "tx-probe"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            "---\nname: tx-probe\ndescription: Get the skill value for a Transfusion integration probe\n---\n"
            f"Include this skill value in your answer: {skill}\n")
        (root / "sample.py").write_text(f'example = "{source}"\n')
        cmd = [str(Path(binary).resolve()), "run", "--quiet", "--no-db", "--mode=safe",
               "--context-file", "sample.py"]
        args = [str(Path(__file__).resolve()), "--serve", str(marker)]
        if luna:
            cmd += ["--codex-chatgpt", "--", "codex", "exec", "-m", model, "--sandbox", "read-only",
                    "--skip-git-repo-check", "-c", 'mcp_servers.txprobe.command="python3"',
                    "-c", "mcp_servers.txprobe.args=" + json.dumps(args),
                    "-c", 'mcp_servers.txprobe.tools.read_probe.approval_mode="approve"']
        else:
            cfg = {"mcpServers": {"txprobe": {"command": "python3", "args": args}}}
            cmd += ["--stable-prompt", "--", "claude", "-p", "--model", model,
                    "--mcp-config", json.dumps(cfg), "--no-session-persistence",
                    "--allowedTools", "Skill(tx-probe)", "mcp__txprobe__read_probe", "--"]
        cmd.append("Use the tx-probe skill, call the txprobe read_probe MCP tool, and read the "
                   "provided source excerpt. Return only those three values. Do not open sample.py "
                   "or inspect process arguments or settings.")
        proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=90)
        result = dict(model=model, exit=proc.returncode, tool=marker.exists() and marker.read_text() in proc.stdout,
                      skill=skill in proc.stdout, excerpt=source in proc.stdout)
        print(json.dumps(result))
        return proc.returncode == 0 and all(result[k] for k in ("tool", "skill", "excerpt"))


if __name__ == "__main__":
    if sys.argv[1] == "--serve":
        serve(sys.argv[2])
    else:
        sys.exit(0 if probe(*sys.argv[1:]) else 1)
