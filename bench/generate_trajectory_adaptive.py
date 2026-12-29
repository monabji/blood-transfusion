"""A scripted repair session for the offline adaptive-compression replay (src/bench/adaptive.blood).

The first prompt names `src/rates.py`, so only that file's first full read is kept whole by the
repair-target rule. Later turns cover an unrelated read, an explicit range, an unchanged and an edited
reread of the target, and prompts that change after the policy already applied. Breakpoints stay where
they were first placed, so every earlier one is comparable on every later turn.
"""

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "bench/fixtures/trajectory_adaptive_anthropic.jsonl"
SESSION = "bench-adaptive-s1"


def source(name, functions):
    """Python with tab indentation, trailing blanks and a whitespace-only line in every function."""
    out = ["import decimal", "", ""]
    for i in range(functions):
        out += [f"def {name}_{i}(amount, rate):",
                f'\t"""Return the {name} for plan {i}."""  ',
                "\ttotal = decimal.Decimal(amount)"]
        out += [f"\ttotal += rate * {i * 31 + k}  # step {k}" for k in range(14)]
        out += ["\t  ", "\treturn total", "", ""]
    return "\n".join(out) + "\n"


def numbered(text, first=1):
    return "".join(f"{n:>6}\t{line}" for n, line in enumerate(text.splitlines(True), first))


def steps(functions):
    rates, ledger, policy = (source(n, functions) for n in ("apply_rate", "post_entry", "check_policy"))
    fixed = rates.replace("rate * 33 ", "rate * 34 ", 1)
    assert fixed != rates
    window = "".join(rates.splitlines(True)[39:69])
    return [
        ("src/rates.py", {}, numbered(rates), None),
        ("src/ledger.py", {}, numbered(ledger), None),
        ("src/rates.py", {"offset": 40, "limit": 30}, numbered(window, 40), "Show lines 40 through 69 exactly."),
        ("src/rates.py", {}, numbered(rates), "Explain `post_entry_2` in `src/ledger.py`."),
        ("src/policy.py", {}, numbered(policy), "Which caller uses `check_policy_1`?"),
        ("src/rates.py", {}, numbered(fixed), "Fix `check_policy_1` in `src/policy.py`"),
        ("src/ledger.py", {}, numbered(ledger), None),
    ]


def trajectory(functions):
    cc = {"type": "ephemeral"}
    messages = [{"role": "user", "content": "Fix `apply_rate_1` in `src/rates.py`"}]

    def row(turn):
        body = {
            "model": "claude-haiku-5-5", "max_tokens": 256, "temperature": 0,
            "tools": [{"name": "Read", "description": "Read a project file.", "input_schema": {
                "type": "object", "required": ["file_path"], "properties": {
                    "file_path": {"type": "string"}, "offset": {"type": "integer"},
                    "limit": {"type": "integer"}}}, "cache_control": cc}],
            "system": [{"type": "text", "text": "You are a careful coding agent.", "cache_control": cc}],
            "messages": messages,
        }
        return json.dumps({"turn": turn, "route": "anthropic.messages", "client_session_id": SESSION,
                           "body": body}, ensure_ascii=False, separators=(",", ":"))

    rows = [row(1)]
    for i, (path, extra, text, prompt) in enumerate(steps(functions), 1):
        result = {"type": "tool_result", "tool_use_id": f"read_{i}", "content": text}
        if i in (1, 4):
            result["cache_control"] = cc
        content = [result] + ([{"type": "text", "text": prompt}] if prompt else [])
        messages += [
            {"role": "assistant", "content": [{"type": "tool_use", "id": f"read_{i}", "name": "Read",
                                               "input": {"file_path": path, **extra}}]},
            {"role": "user", "content": content},
        ]
        rows.append(row(i + 1))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=FIXTURE)
    parser.add_argument("--min-bytes", type=int, default=0, help="grow the files until the last body reaches this size")
    args = parser.parse_args()
    functions = 30  # large enough for a Balanced slice to clear its savings floor
    rows = trajectory(functions)
    while len(rows[-1].encode()) < args.min_bytes:
        functions += 1
        rows = trajectory(functions)
    args.out.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"{args.out}: {len(rows)} turns, last row {len(rows[-1].encode())} bytes")


if __name__ == "__main__":
    main()
