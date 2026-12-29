"""Replay whole-file Codex exec calls offline on the ten Luna review modules."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from run_long_session import plan
from run_luna import MODULES


def fixtures():
    sources, questions = plan(MODULES, ())
    for name, (prompt, _) in zip(MODULES, questions):
        for form, template in [
            ("let", "let r = await tools.exec_command({cmd:'cat FILE'}); text(r.output)"),
            ("direct", "text((await tools.exec_command({cmd:'cat -- FILE'})).output)"),
        ]:
            key = f"{form}-{name}"
            items = [
                dict(role="user", content=prompt),
                dict(type="custom_tool_call", name="exec", call_id=key,
                     input=template.replace("FILE", name + ".py")),
                dict(type="custom_tool_call_output", call_id=key, output=[
                    dict(type="input_text", text="Script completed\nWall time 0.0 seconds\nOutput:\n"),
                    dict(type="input_text", text=sources[name])]),
            ]
            yield dict(id=key, session_id=key, turn=1, category="slicer", size_bucket="small",
                       route="openai.responses", body=dict(model="gpt-6-luna", input=items))


def replay(binary, corpus):
    raw = subprocess.check_output([binary.resolve(), "bench", "replay", "--corpus", corpus,
                                   "--mode", "balanced", "--iters", "10", "--warmup", "2"])
    report = json.loads(raw)
    if not report["deterministic"] or report["fail_open_count"]:
        raise ValueError("Unstable or failed replay")
    for form in ("let", "direct"):
        rows = [r for r in report["per_payload"] if r["id"].startswith(form + "-")]
        if len(rows) != len(MODULES):
            raise ValueError("Missing payloads")
        print(binary.name, form, sum("slicer" in r["passes"] for r in rows), "sliced,",
              sum(r["orig_bytes"] for r in rows), "->", sum(r["sent_bytes"] for r in rows), "bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", nargs="+", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        corpus = Path(tmp) / "reads.jsonl"
        corpus.write_text("".join(json.dumps(r) + "\n" for r in fixtures()))
        for binary in args.binaries:
            replay(binary, corpus)
