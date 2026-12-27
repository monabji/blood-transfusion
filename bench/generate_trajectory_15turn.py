"""A growing Messages transcript. Only the last breakpoint moves."""

import argparse
from pathlib import Path

if __package__:
    from .generate_corpus import (
        PATCH,
        ROOT,
        ROUTES,
        junk,
        logs,
        screened,
        source,
        tools,
    )
else:
    from generate_corpus import PATCH, ROOT, ROUTES, junk, logs, screened, source, tools


def trajectory():
    route = ROUTES[0]
    cc = {"type": "ephemeral"}
    schemas = tools(route, 2)
    schemas[0]["input_schema"]["properties"].update(
        offset={"type": "integer"}, limit={"type": "integer"}
    )
    schemas[-1]["cache_control"] = cc
    src = (
        "from . import policy\n\n"
        + source("py", 36).replace(
            "def apply_rate(amount: int) -> int:",
            "def calculate_subtotal(amount: int) -> int:",
        )
        + "def apply_rate(amount):\n    return policy.apply_rate(amount)\n"
    )

    policy = "def apply_rate(amount):\n    return amount * 3\n\n" + source("py", 12)

    def read(path, data, **kw):
        return ("Read", {"file_path": path, **kw}, data)

    patch = PATCH.replace("rates.py", "policy.py")
    steps = [
        (read("src/rates.py", src), "Where does apply_rate delegate the calculation?"),
        (logs(0, 130), "Locate the failing test and inspect plan_14."),
        (junk(5, 70), "Check the lockfile for a dependency change."),
        (junk(1, 170), "Do the EUR totals agree with plan_17?"),
        (read("src/policy.py", policy), "Trace the multiplier in policy.py."),
        (read("src/policy.py", policy), "Did policy.py change since the first read?"),
        (
            read(
                "src/rates.py",
                "".join(src.splitlines(True)[130:155]),
                offset=131,
                limit=25,
            ),
            "Explain lines 131 through 155 verbatim.",
        ),
        (
            ("Bash", {"command": "git diff -- src/policy.py"}, patch),
            "Review the pending rate correction.",
        ),
        (
            read("src/policy.py", policy.replace("* 3", "* 2", 1)),
            "Verify the working tree now uses the new multiplier.",
        ),
        (logs(3, 100), "Check for regressions in the Rust ledger."),
        (
            read(
                "tests/test_rates.py",
                "def test_apply_rate():\n    assert apply_rate(7) == 14\n",
            ),
            "What assertion was failing before?",
        ),
        (
            (
                "Bash",
                {"command": "pytest -v"},
                "".join(
                    f"tests/test_rates.py::test_rule_{i} PASSED\n" for i in range(65)
                )
                + "65 passed in 0.12s\n",
            ),
            "Check the final pytest result against plan_31.",
        ),
        (
            ("Bash", {"command": "git diff --check"}, "No whitespace errors.\n"),
            "Summarize the change and any remaining risks.",
        ),
        (
            ("Bash", {"command": "git status --short"}, " M src/policy.py\n"),
            "Which files should be included in the commit?",
        ),
    ]
    history = [
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "Investigate the failing ledger test in src/rates.py. Start with apply_rate and preserve unrelated rules.",
                    "cache_control": cc,
                }
            ],
        }
    ]
    for turn in range(1, 16):
        if turn > 1:
            (name, args, data), question = steps[turn - 2]
            cid = f"toolu_ledger_{turn:02}"
            history.extend(
                [
                    {
                        "role": "assistant",
                        "content": [
                            {"type": "tool_use", "id": cid, "name": name, "input": args}
                        ],
                    },
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": cid,
                                "content": data,
                            },
                            {"type": "text", "text": question},
                        ],
                    },
                ]
            )
        messages = history.copy()
        if turn > 1:
            content = history[-1]["content"]
            messages[-1] = {
                "role": "user",
                "content": [content[0], dict(content[1], cache_control=cc)],
            }
        body = {
            "model": "claude-haiku-5-5",
            "max_tokens": 256,
            "temperature": 0,
            "tools": schemas,
            "system": [
                {
                    "type": "text",
                    "text": "You are maintaining a currency ledger. Explain each finding with file and line numbers. Never edit unrelated rules.",
                    "cache_control": cc,
                }
            ],
            "messages": messages,
        }
        yield dict(
            turn=turn, route=route, client_session_id="bench-15turn-s1", body=body
        )


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--out",
        type=Path,
        default=ROOT / "bench/fixtures/trajectory_15turn_anthropic.jsonl",
    )
    path = p.parse_args().out
    data = "".join(map(screened, trajectory())).encode()
    if len(data) >= 1000000:
        raise ValueError("trajectory too large")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    print(f"Trajectory: 15 turns, {len(data)} bytes")


if __name__ == "__main__":
    main()
