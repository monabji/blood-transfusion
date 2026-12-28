"""Offline source coverage for both live review plans. Never sends prompts to a model."""
import argparse
import ast
import json
import re
import subprocess
from pathlib import Path

import run_long_session as review
import run_luna as luna


def coverage(binary, modules, revisits, numbered):
    sources, tasks = review.plan(modules, revisits)
    results = []
    for module, (prompt, _) in zip(modules, tasks):
        path = review.STDLIB / f"{module}.py"
        source = sources[module]
        lines = source.splitlines(keepends=True)
        original = "".join(f"{n}\t{line}" for n, line in enumerate(lines, 1)) if numbered else source
        cmd = [binary, "--review" if numbered else "--raw-review", path, prompt]
        sent = subprocess.check_output(cmd).decode()
        if sent != subprocess.check_output(cmd).decode():
            raise ValueError(f"Unstable slice for {module}")
        spans = [(int(a), int(b)) for a, b in re.findall(r"^# \.\.\. \[lines (\d+)-(\d+) omitted by transfusion", sent, re.M)]
        functions = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)]

        def intact(fn):
            body = "".join(original.splitlines(keepends=True)[fn.lineno-1:fn.end_lineno])
            return not any(a <= fn.end_lineno and b >= fn.lineno for a, b in spans) and body in sent

        first, second = review.questions(source)
        by_name = {fn.name: fn for fn in functions}
        results.append(dict(module=module, original=len(original.encode()), sent=len(sent.encode()),
                            initial=intact(by_name[first[0]]), followup=intact(by_name[second[0]]),
                            revisited=module in revisits, functions=len(functions),
                            intact=sum(map(intact, functions))))
    return dict(initial=sum(r["initial"] for r in results),
                revisits=sum(r["revisited"] and r["followup"] for r in results),
                all_second_questions=sum(r["followup"] for r in results),
                **{k: sum(r[k] for r in results) for k in ("original", "sent", "functions", "intact")},
                modules=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    print(json.dumps(dict(haiku=coverage(args.binary.resolve(), review.MODULES, review.REVISITS, True),
                          luna=coverage(args.binary.resolve(), luna.MODULES, luna.MODULES[:4], False)), indent=2))


if __name__ == "__main__":
    main()
