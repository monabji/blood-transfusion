"""Build long editing sessions out of real bug fixes in other people's repositories.

For each repository this pins a commit and takes the project's own recent fixes that changed both source and
tests. Undoing only the source part of a fix brings its bug back while the tests that prove the fix stay, so
every task is a real bug with a real check. One session undoes several fixes at once and asks for them one by one.

A fix is used only if its source part still undoes cleanly, its tests pass at the pinned commit, some of them
fail once it is undone, they still fail with every other task solved, and they pass again with the fix put back.
Fixes in large files come first, since those are the reads compression touches.

    python3 bench/edit_tasks.py --cache ~/.cache/tf-edit --out bench/edit_tasks.json

Tests run without network and see only the checkout and its virtual environment.
"""

import argparse
import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPOS = {
    "click": dict(url="https://github.com/pallets/click", src="src/click", tests="tests", path="src", deps=["pytest"]),
    "jinja": dict(url="https://github.com/pallets/jinja", src="src/jinja2", tests="tests", path="src", deps=["pytest", "trio"]),
    "sqlalchemy": dict(url="https://github.com/sqlalchemy/sqlalchemy", src="lib/sqlalchemy", tests="test", path="lib", deps=["pytest", "pytest-xdist"]),
    "django": dict(url="https://github.com/django/django", src="django", tests="tests", path=".", deps=["pytest"], runner="django"),
    "rich": dict(url="https://github.com/Textualize/rich", src="rich", tests="tests", path=".", deps=["pytest", "attrs"]),
    "networkx": dict(url="https://github.com/networkx/networkx", src="networkx", tests="networkx", path=".", deps=["pytest", "numpy", "scipy", "matplotlib", "pandas"]),
}
FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$", re.M)
MAX_PATCH_LINES = 80
LARGE_FILE = 40_000


def run(cmd, cwd, **kw):
    return subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, errors="replace", **kw)


def git(repo, *args, check=True, **kw):
    done = run(["git", "-c", "core.hooksPath=/dev/null", *args], repo, **kw)
    if check and done.returncode:
        raise RuntimeError(f"git {args[0]}: {done.stderr[-300:]}")
    return done


def is_test(cfg, path):
    name = Path(path).name
    return path.startswith(cfg["tests"] + "/") and path.endswith(".py") and name.startswith("test") and (
        cfg["src"] != cfg["tests"] or "/tests/" in path)


def is_source(cfg, path):
    return path.startswith(cfg["src"] + "/") and path.endswith(".py") and "/tests/" not in path and "/testing/" not in path \
        and not (cfg["tests"].startswith(cfg["src"] + "/") and path.startswith(cfg["tests"] + "/"))


def make_venv(cache, name):
    """Dependencies only. The package itself is removed again, so no fixed copy is within reach."""
    cfg, venv, repo = REPOS[name], cache / "venv" / name, cache / name
    if not (venv / "ok").exists():
        for cmd in (["uv", "venv", "--clear", "--python", "3.13", venv],
                    ["uv", "pip", "install", "--python", venv / "bin/python", repo, *cfg["deps"]]):
            done = run(cmd, cache, timeout=900)
            if done.returncode:
                raise RuntimeError(f"{name}: {done.stderr[-500:]}")
        for site in venv.glob("lib/python*/site-packages"):
            shutil.rmtree(site / Path(cfg["src"]).name, ignore_errors=True)
        (venv / "ok").touch()
    return venv


def sandbox(cache, work, net=False):
    home = Path.home()
    cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", home,
           "--ro-bind", home / ".local/share/uv", home / ".local/share/uv", "--ro-bind", cache / "venv", cache / "venv",
           "--bind", work, work, "--unshare-pid", "--die-with-parent", "--chdir", work]
    return cmd if net else cmd + ["--unshare-net"]


def test_env(cache, name, work):
    cfg = REPOS[name]
    return dict(PATH=f"{cache / 'venv' / name / 'bin'}:/usr/bin:/bin", PYTHONPATH=str(work / cfg["path"]), HOME="/tmp", LANG="C.UTF-8",
                PYTHONDONTWRITEBYTECODE="1", PYTHONWARNINGS="default")


def test_command(name, targets):
    if REPOS[name].get("runner") == "django":
        return ["python", "tests/runtests.py", "--parallel", "1", *targets]
    return ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", *targets]


def django_label(path):
    return ".".join(Path(path).relative_to("tests").with_suffix("").parts)


def run_tests(cache, name, work, targets, timeout=600):
    """Returns the failing test ids, or None when the run itself broke."""
    if REPOS[name].get("runner") == "django":
        try:
            done = run([*sandbox(cache, work), *test_command(name, targets)], work, env=test_env(cache, name, work), timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        if "Ran " not in done.stderr:
            return None
        return sorted({f"{m[2]}" if m[2].endswith("." + m[1]) else f"{m[2]}.{m[1]}"
                       for m in re.finditer(r"^(?:FAIL|ERROR): (\w+) \(([\w.]+)\)", done.stderr, re.M)})
    try:
        done = run([*sandbox(cache, work), *test_command(name, targets), "-rfE", "--tb=no", "--no-header"], work,
                   env=dict(test_env(cache, name, work), COLUMNS="100000"), timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode not in (0, 1):
        return None
    return sorted(set(FAILED.findall(done.stdout)))


def source_patch(repo, sha, files):
    return git(repo, "diff", f"{sha}^", sha, "--", *files).stdout


def apply(work, patch, reverse):
    args = ["apply", "--whitespace=nowarn", *(["-R"] if reverse else []), "-"]
    return git(work, *args, check=False, input=patch).returncode == 0


def candidates(cfg, repo, head, depth):
    log = git(repo, "log", "--no-merges", f"-{depth}", "--format=%x01%H%x02%s", "--name-status", head).stdout
    for entry in log.split("\x01")[1:]:
        top, _, body = entry.partition("\n")
        sha, _, subject = top.partition("\x02")
        rows = [line.split("\t") for line in body.strip().splitlines() if line.strip()]
        if any(row[0] != "M" for row in rows if is_source(cfg, row[-1])):
            continue
        source = [r[-1] for r in rows if is_source(cfg, r[-1])]
        tests = [r[-1] for r in rows if is_test(cfg, r[-1])]
        if source and tests and len(source) <= 3 and len(tests) <= 3:
            yield sha, subject, source, tests


def checkout(repo, head, into):
    if into.exists():
        shutil.rmtree(into)
    git(repo, "worktree", "prune")
    into.mkdir(parents=True)
    archive = subprocess.run(["git", "-C", str(repo), "archive", head], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(into)], input=archive, check=True)
    git(into, "init", "-q")


def build(cache, name, want, depth, probe):
    cfg, repo = REPOS[name], cache / name
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    make_venv(cache, name)
    work = cache / "build" / name
    checkout(repo, head, work)
    found = []
    for sha, subject, source, tests in candidates(cfg, repo, head, depth):
        if len(found) >= probe:
            break
        if not all((work / f).exists() for f in source + tests):
            continue
        patch = source_patch(repo, sha, source)
        changed = sum(line[:1] in "+-" and line[:3] not in ("+++", "---") for line in patch.splitlines())
        size = max((work / f).stat().st_size for f in source)
        if not 2 <= changed <= MAX_PATCH_LINES or size < LARGE_FILE:
            continue
        if not apply(work, patch, True):
            continue
        targets = [django_label(t) for t in tests] if cfg.get("runner") else tests
        broken = run_tests(cache, name, work, targets)
        if not apply(work, patch, False):
            raise RuntimeError(f"{name} {sha}: the fix no longer applies")
        if not broken:
            continue
        clean = run_tests(cache, name, work, targets)
        if clean is None:
            continue
        failing = [t for t in broken if t not in clean]
        if failing:
            found.append(dict(fix=sha, subject=subject, source=source, targets=targets, tests=failing[:8], file_bytes=size))
            print(name, len(found), sha[:9], size, len(failing), flush=True)
    # Undo them all together, newest first, dropping any that no longer applies.
    tasks = []
    for task in sorted(found, key=lambda t: -t["file_bytes"]):
        if len(tasks) < want and apply(work, source_patch(repo, task["fix"], task["source"]), True):
            tasks.append(task)
    # Solve them in the order they will be asked. Each must fail until its own fix is back.
    kept = []
    for task in tasks:
        before = run_tests(cache, name, work, task["targets"])
        fixed = apply(work, source_patch(repo, task["fix"], task["source"]), False)
        after = run_tests(cache, name, work, task["targets"]) if fixed else None
        good = [t for t in task["tests"] if before and after is not None and t in before and t not in after]
        if good:
            kept.append(dict(task, tests=good))
        print(name, "check", task["fix"][:9], len(good), flush=True)
    return dict(url=cfg["url"], commit=head, tasks=kept)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache/tf-edit")
    parser.add_argument("--repos", default=",".join(REPOS))
    parser.add_argument("--want", type=int, default=12)
    parser.add_argument("--probe", type=int, default=18)
    parser.add_argument("--depth", type=int, default=1400)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cache = args.cache.resolve()
    result = json.loads(args.out.read_text()) if args.out.exists() else {}
    names = args.repos.split(",")
    with ThreadPoolExecutor(4) as pool:
        jobs = {n: pool.submit(build, cache, n, args.want, args.depth, args.probe) for n in names}
        for name, job in jobs.items():
            try:
                result[name] = job.result()
                print(name, "tasks", len(result[name]["tasks"]), flush=True)
                args.out.write_text(json.dumps(dict(sorted(result.items())), indent=1) + "\n")
            except (RuntimeError, subprocess.SubprocessError) as exc:
                print(name, "failed:", str(exc)[-600:])


if __name__ == "__main__":
    main()
