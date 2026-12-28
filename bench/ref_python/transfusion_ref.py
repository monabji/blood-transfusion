"""Offline, standard-library reference for the Transfusion request hot path."""

import argparse
import hashlib
import json
import os
import re
import time
from collections import Counter, OrderedDict, defaultdict
from itertools import groupby
from pathlib import Path
from urllib.parse import unquote

MODES = ("passthrough", "safe", "balanced", "aggressive")
PROVIDERS = {
    "anthropic.messages": "anthropic",
    "openai.chat_completions": "openai_chat",
    "openai.responses": "openai_responses",
}
BALANCED_MIN_SLICE_SAVINGS = 16_384
NEAR_TIER_MIN_SLICE_SAVINGS = 4_096
# Models with a higher price for long prompts, as in src/metrics/pricing.blood.
LONG_PROMPT_TIERS = {"claude-haiku-5-5": 100_000} | dict.fromkeys(
    "gpt-6.3-astra gpt-6.2-astra gpt-6-astra gpt-6.2-sol gpt-6.1-sol gpt-6-sol gpt-6.1-terra gpt-6-luna "
    "gpt-5.6-sol gpt-5.6 gpt-5.6-terra gpt-5.6-luna gpt-5.5 gpt-5.4 gpt-5.5-pro gpt-5.4-pro".split(), 272_000)
MAX_HEADER_LINES = 1024
DROPPED_HEAD_LINES = 12
MIN_WRAPPER_LINES = 200
MAX_MARKER_LABELS = 256
PASSES = ("logs", "dedup", "junk", "slicer", "tools", "system")
READ = set("read read_file view_file readfile viewfile file_read open_file cat".split())
READ_LIKE = READ | set(
    "str_replace_based_edit_tool str_replace_editor text_editor view".split()
)
NOT_LOG = READ_LIKE | set(
    "grep rg ripgrep grep_search search_files glob find_files list_dir".split()
)
RANGES = set(
    "offset limit start_line end_line startLine endLine StartLine EndLine view_range ViewRange line_range LineRange lines".split()
)
PATHS = set(
    "file_path path filePath filepath target_file absolute_path filename file".split()
)
SHELL_RANGE = re.compile(
    r"sed -(?:n|en|rn|-quiet|-silent)",
    re.I,
)
ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
FILE_DUMPS = set("cat nl bat head tail less more type get-content".split())
HEAD_TAIL = re.compile(r"(?:head|tail) -n|(?<![a-z0-9_])(?:head|tail) -[0-9]")


def is_shell_range_command(cmd):
    lower = cmd.translate(ASCII_LOWER)
    if SHELL_RANGE.search(lower) or (
        "awk " in lower and re.search(r"(?<![a-z0-9_])f?nr[ \t]*(?:[<>]|==)", lower)
    ):
        return True
    chain = start = i = 0
    first_pipe = None
    quote = ""
    while i <= len(lower):
        c = lower[i:i + 1]
        if quote:
            if c == quote:
                quote = ""
            elif quote == '"' and c == "\\":
                i += 1
        elif c in ("'", '"'):
            quote = c
        pair = lower[i:i + 2] in ("&&", "||")
        if not c or (not quote and (pair or c in ";\n|")):
            if HEAD_TAIL.search(lower[start:i]):
                if start == chain:
                    return True
                first = lower[chain:first_pipe].lstrip()
                tokens = re.split(r"[ \t]+", first)
                if next((t for t in tokens if "=" not in t), "") in FILE_DUMPS:
                    return True
            start = i + 1 + pair
            if pair or c != "|":
                chain = start
                first_pipe = None
            elif first_pipe is None:
                first_pipe = i
            i = start
        else:
            i += 1
    return False


SECRET = re.compile(
    r"-----BEGIN [^\n]{0,80}PRIVATE KEY-----|(?<![a-zA-Z0-9_])(?:"
    r"(?:sk-(?:ant|proj|live|test|oai|secret)-|gh[posu]_|github_pat_|glpat-|nvapi-)[\w./+=-]{6,}|"
    r"sk-(?=[\w./+=-]*\d)[\w./+=-]{20,}|xox[bp]-[\w./+=-]{8,}|(?:AKIA|ASIA)[\w./+=-]{16,}|"
    r"(?i:basic [ \t]*(?P<basic>[\w./+=-]{6,})|bearer [ \t]*(?P<bearer>[\w./+=-]{6,})|"
    r"authorization\\*[\"']?[ \t]*:[ \t]*\\*[\"']?basic [ \t]*[\w./+=-]{6,}|"
    r"(?:(?:x-api-key|authorization)\\*[\"']?[ \t]*:(?!:)[ \t]*\\*|(?P<key>api[_-]?key|secret|password|passwd|access_token|refresh_token|client_secret|aws_secret_access_key)=)"
    r"(?P<quote>[\"']?)(?!<?redacted>?\b)(?P<value>[^ \t\r\n\"'\\,;}\]]{6,})))",
    re.ASCII,
)
BEARER_PROSE = {"", "token", "tokens", "auth", "authentication", "authorization", "scheme"}
B64 = {c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")} | {"-": 62, "_": 63}


def basic_credential(token):
    """Base64 of printable `user:password` text, the only form a Basic credential takes."""
    bits = "".join(f"{B64[c]:06b}" if c in B64 else "x" for c in token.rstrip("=."))
    if "x" in bits:
        return False
    text = [int(bits[i : i + 8], 2) for i in range(0, len(bits) - 7, 8)]
    return ord(":") in text and all(b >= 32 and b != 127 for b in text)


def code_reference(key, value):
    """`password=None`, `password=password`, `password=self.password` and `password=f(password)` hide nothing."""
    if value in ("None", "None)", "None):", "undefined"):
        return True
    name = re.match(r"(?![0-9.])[\w.]+", value, re.ASCII)
    rest = value[name.end() :] if name else ""
    if not name or (rest and rest[0] not in ")(["):
        return False
    if rest and rest[0] != ")" and "." not in name[0]:
        return key in value
    return value.lower().startswith(("self.", "this.")) or name[0].split(".")[-1].lower() == key.lower()


def secret(s):
    at = 0
    while m := SECRET.search(s, at):
        if m["basic"]:
            real = re.search("[0-9]", m["basic"]) or basic_credential(m["basic"])
        elif m["bearer"]:
            real = m["bearer"].rstrip(".") not in BEARER_PROSE
        elif m["key"]:
            real = m["quote"] or not code_reference(m["key"], m["value"])
        else:
            real = True
        if real:
            return True
        at = m.start() + 1
    return False


GUTTER = re.compile(r"^ *([0-9]{1,10})(?:→|\t|[|:](?: |(?=\r?\n?$)))")
ANSI = re.compile(
    r"\x1b(?:\[[^@-~]*(?:[@-~]|$)|\].*?(?:\a|\x1b\\|\Z)|[(-+].?|.?)", re.S
)


def sensitive(path):
    p = re.split("[?#]", unquote(path).lower().removeprefix("file://"))[0].strip()
    p = re.sub(r":\d+(?:[-:,]\d+)*$", "", p.replace("\\", "/").rstrip("/"))
    b = p.split("/")[-1]
    return bool(
        re.search(
            r"(?:^|/)\.(?:ssh|aws|kube|docker|gnupg)/|^/?proc/|secret|credential|password|passwd|token|private[_-]key|service[-_]account",
            p,
        )
        or b.startswith((".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))
        or b
        in ".dev.vars .npmrc .netrc _netrc .pgpass .pypirc .htpasswd .vault-token .bash_history .zsh_history auth.json hosts.yml wrangler.toml terraform.tfstate".split()
        or b.endswith(
            tuple(
                ".env .pem .key .key.bak .p8 .p12 .pfx .jks .keystore .kdbx .ppk .tfvars .tfstate".split()
            )
        )
    )


def wire(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def size(s):
    return len(s.encode())


def cap(s, n):
    return s.encode()[:n].decode(errors="ignore")


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def lines(s):
    return s.removesuffix("\n").split("\n") if s else []


def gutter(rows):
    read_wrapper = False
    seq = count = before = prev = 0
    for i, row in enumerate(rows):
        if not row.rstrip("\r\n"):
            continue
        m = GUTTER.match(row)
        if m and (num := int(m[1])):
            if not read_wrapper and row[m.end(1)] == ":":
                return
            if not count:
                first, start = i, num
            seq += not count or prev + 1 == num
            prev, end = num, i + 1
            count += 1
        elif count >= 2:
            trail = sum(bool(x.rstrip("\r\n")) for x in rows[i:])
            if trail > 25 or (
                trail * 4 > count and not row.strip().startswith(("<", "("))
            ):
                return
            break
        else:
            if not count and row.strip(" \t\r\n").startswith(("Read file ", "<file", "<path", "<content>")):
                read_wrapper = True
            before += 1
            if before > 2:
                return
    if count >= 2 and seq * 10 >= count * 9:
        return first, end, start


def frame(h, tag, data):
    for x in (tag, data):
        b = x.encode() if isinstance(x, str) else x
        h.update(len(b).to_bytes(8, "little"))
        h.update(b)


def canonical(h, obj, depth=0):
    if depth > 64:
        raise ValueError("nesting")
    if isinstance(obj, dict):
        keys = sorted(obj.keys() - {"cache_control"})
        frame(h, "obj", len(keys).to_bytes(8, "little"))
        for k in keys:
            frame(h, "ok", k)
            canonical(h, obj[k], depth + 1)
    elif isinstance(obj, list):
        frame(h, "arr", len(obj).to_bytes(8, "little"))
        for v in obj:
            canonical(h, v, depth + 1)
    elif isinstance(obj, str):
        frame(h, "str", obj)
    elif isinstance(obj, bool):
        frame(h, "bool", str(int(obj)))
    elif obj is None:
        frame(h, "null", "")
    else:
        frame(h, "num", wire(obj))


def fingerprint(route, client, systems, tools, first):
    final = hashlib.sha256()
    frame(final, "domain", "transfusion:session:v1")
    frame(final, "provider", PROVIDERS[route])
    if client:
        frame(final, "client_session", client)
    parts = []
    for name, tag, items in (
        ("system", "sys", systems),
        ("tools", "tool", tools),
        ("first_user", "usr", [] if first is None else [first]),
    ):
        h = hashlib.sha256()
        seen = False
        for item in items:
            if tag == "tool":
                frame(h, "tool_start", "")
                canonical(h, item)
                frame(h, "tool_end", "")
                seen = True
                continue
            for x in item if isinstance(item, list) else [item]:
                if (
                    isinstance(x, dict)
                    and x.keys() <= {"type", "text", "cache_control"}
                    and x.get("type") in ("text", "input_text")
                    and isinstance(x.get("text"), str)
                ):
                    x = x["text"]
                if isinstance(x, str):
                    if tag == "sys" and x.lstrip().startswith(
                        "x-anthropic-billing-header:"
                    ):
                        continue
                    frame(h, tag + "_t", x)
                elif isinstance(x, dict):
                    frame(h, tag + "_b", "start")
                    canonical(h, x)
                    frame(h, tag + "_b", "end")
                else:
                    canonical(h, x)
                seen = True
        parts.append(h.hexdigest() if seen else "")
        frame(final, name, parts[-1])
    return "sess_" + final.hexdigest()[:24] if any(parts) else "", parts[1]


def horizontal_rule(t):
    return len(t) >= 3 and t[0] in "-*_" and set(t) <= {t[0], " "}


def description(raw, n):
    cleaned = []
    lower = raw.translate(ASCII_LOWER)
    parts = []
    pos = 0
    while (start := lower.find("<example>", pos)) >= 0:
        end = lower.find("</example>", start)
        if end < 0:
            break
        parts.append(raw[pos:start])
        pos = end + len("</example>")
    source = " ".join([*parts, raw[pos:]])
    if size(source.strip()) < 24:
        source = raw
    for line in lines(source):
        t = line.strip()
        if t and not horizontal_rule(t):
            cleaned.append(re.sub("[ \t]+", " ", re.sub("^#{1,6} ", "", t)))
    s = "\n".join(cleaned) or raw
    if size(s) <= n:
        return s
    b = s.encode()
    cut = min(
        [len(b)]
        + [
            p
            for x in (b"\nexamples:", b"\nexample:", b"<example>")
            if (p := b.lower().find(x)) >= 24
        ]
    )
    b = b[:cut].strip()
    if len(b) <= n:
        return b.decode()
    end = size(cap(b.decode(), n - 3))
    best = next(
        (
            i
            for i in range(end, end // 2, -1)
            if b[i - 1] == 10 or b[i - 1] == 46 and b[i] in b" \n"
        ),
        None,
    )
    if not best:
        best = next(
            (i - 1 for i in range(end, end // 2, -1) if b[i - 1] in b" \t"), end
        )
    tick = bytes([96])
    if b[:best].count(tick) % 2 and b[:best].rfind(tick) > 16:
        best = b[:best].rfind(tick)
    return b[:best].decode().strip() + "..."


def minify(obj, mode="aggressive", ctx="root", depth=0):
    if mode != "aggressive":
        return obj
    if depth > 64:
        raise ValueError("tools depth")
    if isinstance(obj, list):
        return [
            minify(
                x, mode, {"root": "tool", "schema": "schema"}.get(ctx, "literal"), depth + 1
            )
            for x in obj
        ]
    if not isinstance(obj, dict):
        return obj
    out = {}
    for k, v in obj.items():
        if ctx == "schema" and (
            k in ("$comment", "x-google-enum-descriptions", "examples")
            or k == "title" and isinstance(v, str)
        ):
            minify(v, mode, "literal", depth + 1)  # Validate dropped subtrees too.
            continue
        child = "literal"
        if k in ("const", "enum", "default", "examples", "cache_control"):
            pass
        elif ctx == "map":
            child = "schema"
        elif ctx in ("tool", "function", "schema"):
            if k == "description" and isinstance(v, str):
                v = description(v, 100 if depth <= 2 else 50)
            elif ctx == "tool" and k == "function":
                child = "function"
            elif ctx != "schema" and (
                k == "parameters" or ctx == "tool" and k == "input_schema"
            ):
                child = "schema"
            elif ctx == "schema" and k in (
                "properties",
                "patternProperties",
                "$defs",
                "definitions",
            ):
                child = "map"
            elif (
                ctx == "schema"
                and k
                in "items additionalProperties not if then else anyOf oneOf allOf prefixItems".split()
            ):
                child = "schema"
        out[k] = minify(v, mode, child, depth + 1)
    return out


PYTEST = re.compile(
    r"=== (?:FAILURES|ERRORS|short test summary info) ===|test session starts| PASSED| SKIPPED|^[.sx \t]+\[.*%\]$"
)
JEST = ("PASS ", "✓ ", "✔ ", "√ ")
CARGO = (
    "Compiling ",
    "Downloading ",
    "Downloaded ",
    "Checking ",
    "Fresh ",
    "Locking ",
    "Updating ",
)
GO = ("=== RUN", "=== PAUSE", "=== CONT", "--- PASS:", "ok  \t")
GIT = (
    "remote: Counting objects",
    "remote: Compressing objects",
    "remote: Total ",
    "remote: Enumerating objects",
    "Receiving objects:",
    "Resolving deltas:",
    "Unpacking objects:",
    "Counting objects:",
    "Compressing objects:",
    "Writing objects:",
)
FRAME = re.compile(
    r'^(?:at |File "|0x|#\d|\t).*?(?:node_modules/|/site-packages/|/dist-packages/|/\.cargo/registry/|/usr/lib/|/lib/python|node:internal/|internal/modules/|<frozen importlib|runtime/panic.go|testing/testing.go)'
)
WARN = re.compile("(?i:warning:|npm warn)|WARN|DeprecationWarning|error TS")
DIFF = ("diff --git ", "diff --cc ", "@@ -", "@@@ ")
PATCH = (
    " ",
    "+",
    "-",
    "\\",
    "index ",
    "@@ ",
    "@@@ ",
    "diff --git ",
    "diff --cc ",
    "new file",
    "deleted file",
    "rename ",
    "copy from ",
    "copy to ",
    "dissimilarity ",
    "old mode",
    "new mode",
    "similarity ",
    "Binary files",
)
JS = re.compile(
    r"^(?:npm notice|npm http fetch|added .*packages|asset .*\[emitted\]|dist/.*kB.*gzip:|✓ .*modules transformed|transforming \(|rendering chunks)"
)


def unittest_pass(t):
    return " (" in t and (
        t.endswith((") ... ok", ") ... expected failure")) or ") ... skipped" in t
    )


def unittest_summary(t):
    return t.startswith("Ran ") and " test" in t and " in " in t


def runner(rows):
    node_markers = node_checks = unittest_hits = 0
    hits = [0] * 6
    for raw in rows:
        t = raw.strip()
        hits[0] += bool(PYTEST.search(t))
        if hits[0] >= 2:
            return 0
        unittest_hits += (
            unittest_pass(t)
            or " (" in t and t.endswith((") ... FAIL", ") ... ERROR", ") ... unexpected success"))
            or unittest_summary(t)
        )
        node_markers += t.startswith(("ℹ tests ", "ℹ pass ", "ℹ fail ", "✖ failing tests:"))
        node_checks += t.startswith("✔ ")
        hits[1] += t.startswith(JEST + ("FAIL ", "Test Suites:", "Test Files "))
        hits[2] += (
            t.startswith(CARGO + ("test result:", "ok listed="))
            or t.startswith("test ")
            and any(x in t for x in (" ... ok", " ... FAILED", " ... ignored"))
        )
        hits[3] += t.startswith(GO + ("--- FAIL:", "FAIL\t"))
        hits[4] += (
            t.startswith(
                (
                    "npm notice",
                    "npm warn",
                    "npm http fetch",
                    "error TS",
                    "ERROR in",
                    "✖ ",
                )
            )
            or "modules transformed" in t
            or t.startswith("dist/")
            and "kB" in t
            or t.startswith("added ")
            and "packages" in t
            or t.startswith("asset ")
            and "[emitted]" in t
        )
        hits[5] += t.startswith(GIT + ("diff --git ", "CONFLICT "))
    if unittest_hits >= 2:
        return "unittest"
    if node_markers and node_markers + node_checks >= 2:
        return "node"
    return next((i for i, n in enumerate(hits) if n >= 2), -1)


def passing(kind, t, failed):
    if kind == 0:
        return (
            not failed
            and "FAILED" not in t
            and "ERROR" not in t
            and (
                " PASSED" in t
                or " SKIPPED" in t
                or " XFAIL" in t
                or re.match(r"^[.sx \t]+\[.*%\]$", t)
            )
        )
    if kind == "unittest":
        return not failed and unittest_pass(t)
    if kind == "node":
        return t.startswith("✔ ")
    if kind == 1:
        return t.startswith(JEST + ("○ ",))
    if kind == 2:
        return "FAILED" not in t and (
            t.startswith(CARGO)
            or t.startswith("test ")
            and (" ... ok" in t or " ... ignored" in t)
        )
    if kind == 3:
        return t.startswith(GO + ("ok \t",))
    if kind == 4:
        return JS.match(t)
    if kind == 5:
        return t.startswith(GIT)


def logs(s, tool=""):
    if tool in NOT_LOG or size(s) < 96:
        return
    clean = ANSI.sub("", s)
    if "\r" in clean:
        if not any(m in s for m in DIFF):
            clean = re.sub(r"\r+\n", "\n", clean)
        clean = re.sub(r"(?m)^[^\n]*\r(?![\r\n])", "", clean)
    rows = lines(clean)
    if gutter(rows):
        return
    kind = runner(rows)
    warnings = Counter()

    def events():
        failed = diff = False
        keep_to = 0
        for i, row in enumerate(rows):
            raw = row.removesuffix("\r")
            t = raw.strip()
            if kind == "node":
                failed |= t.startswith("✖ failing tests:")
            elif kind == "unittest":
                if t.startswith(("FAIL: ", "ERROR: ", "====================")):
                    failed = True
                elif unittest_summary(t):
                    failed = False
            elif t.startswith(("=== FAILURES ===", "=== ERRORS ===")):
                failed = True
            elif t.startswith("=== short test summary info ===") or re.match(
                "===.* (passed|failed|error)", t
            ):
                failed = False
            if (
                raw.startswith(DIFF)
                or raw.startswith("--- ")
                and i + 1 < len(rows)
                and rows[i + 1].startswith("+++ ")
            ):
                diff = True
            elif diff and not raw.startswith(PATCH) and i >= keep_to:
                keep_to = i
                while keep_to < len(rows) and not rows[keep_to].rstrip("\r"):
                    keep_to += 1
                diff = (
                    keep_to > i
                    and keep_to < len(rows)
                    and rows[keep_to].startswith(PATCH)
                )
            if diff:
                yield "diff", row
            elif kind == "node" and (
                t.startswith(("✖ ", "ℹ "))
                or failed and not (FRAME.match(t) or raw.startswith("\t") and FRAME.match(raw))
            ):
                yield "verbatim", raw
            elif passing(kind, t, failed):
                yield "pass", raw
            elif FRAME.match(t) or raw.startswith("\t") and FRAME.match(raw):
                yield "frame", raw
            elif WARN.search(t):
                warnings[t] += 1
                if warnings[t] == 1:
                    yield "warn", raw
            else:
                yield ("raw", raw), raw

    out = []
    for tag, group in groupby(events(), lambda e: e[0]):
        values = [x for _, x in group]
        n = len(values)
        if tag == "pass":
            out.append(f"[transfusion: {n} passing/progress lines omitted]")
        elif tag == "frame" and n > 1:
            out.append(f"[transfusion: {n} third-party/stdlib stack frames omitted]")
        elif isinstance(tag, tuple) and n >= 3:
            out.append(f"{values[0]}  [×{n}]")
        else:
            out.extend(values)
    repeated = []
    for t, n in warnings.items():
        if n > 1:
            label = cap(t, 140).replace('"', "'").replace("\t", " ") + (
                "..." if size(t) > 140 else ""
            )
            repeated.append(f'"{label}" ×{n}')
    if repeated:
        tail = f", ... (+{len(repeated) - 20} more)" if len(repeated) > 20 else ""
        out.append(
            "[transfusion: deduplicated repeated warnings: "
            + ", ".join(repeated[:20])
            + tail
            + "]"
        )
    result = "\n".join(out) + ("\n" if s.endswith("\n") else "")
    a, b = size(s), size(result)
    if b < a and result.strip() and (clean != s or b * 10 <= a * 9 or a - b >= 128):
        return result


MYERS_MAX_D = 256
DIFF_CONTEXT = 3


def myers(a, b):
    n, m = len(a), len(b)
    p = q = 0
    while p < min(n, m) and a[p] == b[p]:
        p += 1
    while q < min(n, m) - p and a[n - q - 1] == b[m - q - 1]:
        q += 1
    if p + q == min(n, m):
        return " " * p + "-" * (n - p - q) + "+" * (m - p - q) + " " * q
    trace = []
    frontier = {1: p}

    def down(d, k, v):
        return k == -d or k != d and v[k - 1] < v[k + 1]

    for d in range(MYERS_MAX_D + 1):
        trace.append(frontier)
        nxt = {}
        for k in range(-d, d + 1, 2):
            x = frontier[k + 1] if down(d, k, frontier) else frontier[k - 1] + 1
            y = x - k
            while x < n - q and y < m - q and a[x] == b[y]:
                x += 1
                y += 1
            nxt[k] = x
            if x >= n - q and y >= m - q:
                rev = []
                for j in range(d, 0, -1):
                    k = x - y
                    ins = down(j, k, trace[j])
                    prev = k + 1 if ins else k - 1
                    px = trace[j][prev]
                    py = px - prev
                    rev.append(" " * min(x - px, y - py))
                    rev.append("+" if ins else "-")
                    x, y = px, py
                return " " * p + "".join(reversed(rev)) + " " * q
        frontier = nxt


def terminated(s):
    return [x + "\n" for x in s.split("\n")[:-1]] + (
        [] if not s or s.endswith("\n") else [s.rsplit("\n", 1)[-1]]
    )


def dedup(s, path, turn, prev):
    old, then, digest = prev
    a, b = terminated(old), terminated(s)
    ga, gb = gutter(a), gutter(b)
    start = end = 1
    if ga and gb:
        i, j, start = ga
        k, stop, end = gb
        if a[:i] != b[:k] or a[j:] != b[stop:]:
            return
        a = [GUTTER.sub("", x) for x in a[i:j]]
        b = [GUTTER.sub("", x) for x in b[k:stop]]
    h = sha(s)[:8]
    if a == b:
        if start != end:
            return
        return f"[transfusion: unchanged since turn {then} of {path} (lines {end}-{end + len(b) - 1}, sha256:{h}) — refer to earlier read]"
    ops = myers(a, b)
    if not ops:
        return
    out = [
        f"[transfusion: modified since turn {then} of {path} (sha256:{digest[:8]} -> {h}, +{ops.count('+')} -{ops.count('-')} lines)]\n--- a/{path} (turn {then})\n+++ b/{path} (turn {turn})\n"
    ]
    groups = []
    c = DIFF_CONTEXT
    for i, op in enumerate(ops):
        if op == " ":
            continue
        if groups and i - c <= groups[-1][1]:
            groups[-1][1] = min(i + c + 1, len(ops))
        else:
            groups.append([max(0, i - c), min(i + c + 1, len(ops))])
    oldidx = newidx = cursor = 0
    for left, right in groups:
        oldidx += left - cursor
        newidx += left - cursor
        block = ops[left:right]
        out.append(
            f"@@ -{start + oldidx},{len(block) - block.count('+')} +{end + newidx},{len(block) - block.count('-')} @@\n"
        )
        for op in block:
            row = a[oldidx] if op == "-" else b[newidx]
            out.append(op + row)
            if not row.endswith("\n"):
                out.append(
                    "\n" if row.endswith("\r") else "\n\\ No newline at end of file\n"
                )
            oldidx += op != "+"
            newidx += op != "-"
        cursor = right
    result = "".join(out)
    if size(result) * 100 < size(s) * 65 and size(result) + 64 < size(s):
        return result


HINT = "[use offset/limit to inspect specific lines]"
LOCKS = set(
    "package-lock.json npm-shrinkwrap.json pnpm-lock.yaml cargo.lock yarn.lock poetry.lock composer.lock gemfile.lock uv.lock bun.lock package.lock flake.lock go.sum".split()
)


def lockfile(s, path, base):
    rows = [r.removesuffix("\r") for r in lines(s)]
    version = ""
    samples = []
    count = 0
    for row in rows:
        t = row.strip()
        if not version and ("lockfileVersion" in t or t.startswith("version = ")):
            version = t
        if base in ("cargo.lock", "poetry.lock", "uv.lock"):
            count += t == "[[package]]"
            if t.startswith('name = "') and len(samples) < 12:
                samples.append(t)
            continue
        if base == "go.sum":
            entry = bool(t)
        elif base in ("package-lock.json", "npm-shrinkwrap.json"):
            entry = t.startswith('"node_modules/')
        elif base == "yarn.lock":
            entry = len(t) > 2 and row[0] not in " \t#" and t.endswith(":")
        elif base == "pnpm-lock.yaml":
            entry = t.startswith(("'/", "/")) and t.endswith(":")
        else:
            entry = t.startswith(('"name"', "name = ", '"node_modules/'))
        if entry:
            count += 1
            if len(samples) < 12:
                samples.append(t.split(" ")[0] if base == "go.sum" else cap(t, 64))
    out = [
        f"[transfusion: lockfile compacted — {path or 'lockfile'} ({len(rows)} lines, {size(s)} bytes, sha256:{sha(s)[:8]})]"
    ]
    if version:
        out.append("version: " + version)
    if count:
        out.append(f"entries: {count}")
    if samples:
        out.extend(["sample entries:"] + ["  - " + x for x in samples])
    out.extend(["head:"] + ["  " + cap(x, 120) for x in rows[:4]])
    if len(rows) > 6:
        out.extend(["tail:"] + ["  " + cap(x, 120) for x in rows[-2:]])
    return "\n".join(out + [HINT])


def extract_unguttered_bytes(s):
    rows = lines(s)
    bounds = gutter(rows)
    if not bounds:
        return s
    first, end, _ = bounds
    return "\n".join(GUTTER.sub("", row) for row in rows[first:end])


def json_summary(s):
    # Retain raw array element spelling, including whitespace and escaped characters.
    t = s.strip(" \t\r\n")
    if t and not t.startswith(("[", "{")):
        t = extract_unguttered_bytes(s).strip(" \t\r\n")
    if not t.startswith(("[", "{")) or size(t) < 8192:
        return
    decoder = json.JSONDecoder()
    obj = decoder.decode(t)
    if isinstance(obj, list):
        out = [
            f"[transfusion: large JSON array compacted ({len(obj)} elements, {size(s)} bytes)]"
        ]
        if obj and isinstance(obj[0], dict) and obj[0]:
            out.append("element[0] keys: " + ", ".join(list(obj[0])[:20]))
        pos = 1
        for i in range(len(obj)):
            while t[pos] in " \r\n\t,":
                pos += 1
            _, end = decoder.raw_decode(t, pos)
            if i < 2 or i == len(obj) - 1:
                sample = t[pos:end]
                out.append(
                    f"{'first' if i < 2 else 'last'}[{i}]: "
                    + cap(sample, 400)
                    + ("..." if size(sample) > 400 else "")
                )
            pos = end
    else:
        out = [
            f"[transfusion: large JSON object compacted ({len(obj)} top-level keys, {size(s)} bytes)]"
        ]
        for k, v in list(obj.items())[:40]:
            if isinstance(v, list):
                kind = f"array[{len(v)}]"
            elif isinstance(v, dict):
                kind = f"object{{{len(v)}}}"
            elif isinstance(v, str):
                kind = f"string[{size(wire(v)) - 2}B]"
            else:
                kind = (
                    "bool" if isinstance(v, bool) else "null" if v is None else "number"
                )
            out.append(f'  "{k}": {kind}')
        if len(obj) > 40:
            out.append(f"  ... (+{len(obj) - 40} more keys)")
    return "\n".join(out + [HINT])


def junk_candidate(s, path, tool):
    b = s.encode()
    n = len(b)
    base = path.replace("\\", "/").split("/")[-1].lower()
    ext = os.path.splitext(base)[1]
    head = b[:512]
    if (not tool or tool in READ_LIKE) and (
        base in LOCKS
        or not path
        and (
            any(
                x in head
                for x in (
                    b"# yarn lockfile v1",
                    b"lockfileVersion:",
                    b'"lockfileVersion"',
                    b"# This file is automatically @generated by Cargo.",
                )
            )
            or b'"requires": true' in head
            and b'"packages"' in head
        )
    ):
        return lockfile(s, path, base)
    if (
        "\0" in s
        or s.count("�") * 20 > n
        or len(re.findall(r"[\0-\x08\x0b\x0c\x0e-\x1f]", ANSI.sub("", s))) * 10 > n
    ):
        return (
            f"[transfusion: binary/non-text blob compacted ({n} bytes, sha256:{sha(s)[:8]})]\npreview: "
            + re.sub(rb"[^ -~]", b".", b[:160]).decode()
        )
    if "base64," in s:
        result = re.sub(
            r"(data:.{0,115}?;base64,)([A-Za-z0-9+/=_-]{512,})",
            lambda m: (
                m[1]
                + f"[transfusion: {len(m[2])} base64 bytes omitted, sha256:{sha(m[2])[:8]}]"
            ),
            s,
            flags=re.S,
        )
        if result != s:
            return result
    count = s.count("\n") + int(not s.endswith("\n"))
    avg = n // count
    if (
        n >= 2048
        and avg >= 60
        and s.count(" ") * 20 < n
        and len(re.sub(rb"[^a-zA-Z0-9+/=_ \r\t\n-]", b"", b)) * 100 >= 98 * n
    ):
        return (
            f"[transfusion: base64 blob compacted ({n} chars, ~{n * 3 // 4} decoded bytes, sha256:{sha(s)[:8]})]\nhead: {cap(s, 64)}\ntail: "
            + b[-32:].decode(errors="ignore")
        )
    if (
        n >= 2048
        and ext in ("", ".svg", ".html", ".htm", ".xml")
        and "<svg" in s.lower()
    ):

        def attr(m):
            return (
                m[1] + f"[transfusion: {size(m[3])}B path data omitted]" + m[2]
                if size(m[3]) >= 512
                else m[0]
            )

        svg = re.sub(r"""(?<!\S)((?:d|points)=(["']))(.*?)\2""", attr, s, flags=re.S)
        rows = terminated(svg)
        shapes = [
            i
            for i, r in enumerate(rows)
            if r.strip().startswith(("<path", "<polygon", "<polyline"))
        ]
        if len(shapes) > 20:
            for i in shapes[3:-1]:
                rows[i] = ""
            rows[shapes[-1]] = (
                f"<!-- [transfusion: {len(shapes) - 4} SVG path elements omitted] -->\n"
                + rows[shapes[-1]]
            )
            return "".join(rows)
        if svg != s:
            return svg
    prose = ext in (".md", ".rst", ".markdown", ".txt")
    bundle = base.endswith((".min.js", ".min.css", ".bundle.js", ".chunk.js", ".map"))
    if not bundle and n >= 8192:
        try:
            if summary := json_summary(s):
                return summary
        except json.JSONDecodeError:
            pass
    if n >= 2048 and (
        bundle
        or not prose
        and avg > 400
        and sum(s.count(x) for x in "{}();=:,") * 100 >= n * 4
    ):
        return (
            f"[transfusion: minified/bundle file compacted — {path or 'minified asset'} ({count} lines, {n} bytes, avg {avg} chars/line)]\nhead: {cap(s, 300)}\ntail: "
            + b[-200:].decode(errors="ignore")
            + "\n"
            + HINT
        )
    if (
        not prose
        and n >= 8192
        and count >= 80
        and b[:4096].count(b"{") + b[:4096].count(b"}") <= 8
    ):
        rows = [r.removesuffix("\r") for r in lines(s)]

        def cols(row, d):
            return 1 + sum(x.count(d) for x in row.strip().split('"')[::2])

        d = "\t" if cols(rows[0], "\t") > cols(rows[0], ",") else ","
        width = cols(rows[0], d)
        if (
            width >= 3
            and sum(
                cols(x, d) == width for x in [x for x in rows[1:] if x.strip()][:10]
            )
            >= 8
        ):
            label = "CSV" if d == "," else "TSV"
            return "\n".join(
                [
                    f"[transfusion: large {label} compacted ({count - 1} rows x {width} cols, {n} bytes)]",
                    *rows[:6],
                    f"[... {count - 9} rows omitted ...]",
                    *rows[-3:],
                    HINT,
                ]
            )


def junk(s, path="", tool=""):
    if size(s) < 1024:
        return
    result = junk_candidate(s, path, tool)
    if result and size(result) * 4 <= size(s) * 3:
        return result


STOP = set(
    """the and for with this that from into file files line lines function class struct enum const let var pub priv return error true false null none some code please fix add update check make use using have has not are was were will can should would self def async export import string bool void any""".split()
)
IDENT = re.compile("[A-Za-z_][A-Za-z_0-9]*")
SPLIT = re.compile("_|(?<=[a-z])(?=[A-Z])")
LANG = {
    ext: lang
    for lang, exts in {
        "ts": "ts tsx js jsx mjs cjs",
        "py": "py pyi",
        "rs": "rs blood bl",
        "go": "go",
        "cpp": "c h cc cpp cxx hpp hh",
    }.items()
    for ext in exts.split()
}


def language(path, s):
    ext = os.path.splitext(path)[1].lower()
    if ext:
        return LANG.get(ext[1:])
    head = cap(s, 2048)
    if "namespace " in head and ("pub fn " in head or "priv fn " in head):
        return "rs"
    if "func " in head and "package " in head:
        return "go"
    if "fn " in head and "->" in head and "let " in head:
        return "rs"
    if "def " in head and "import " in head:
        return "py"
    if "function " in head or "export " in head:
        return "ts"


CONTROL = set(
    "if else for while switch catch return new do match loop try finally synchronized sizeof typeof delete throw yield await".split()
)


def declaration(t, lang, parent, typed=False):
    if lang == "rs":
        t = re.sub(
            r'^(?:(?:pub(?:\([^)]*\))?|priv|async|unsafe|const|default|extern "[^"]*")\s+){1,6}',
            "",
            t,
        )
        if m := re.match(r"impl(?:<[^>]*>)?\s+(?:.*? for )?(\w+)", t):
            return "impl", m[1]
        if m := re.match(r"(fn|enum|struct|trait|mod)\s+(\w+)", t):
            return m.groups()
        if m := re.match(r'test "([^"]+)"', t):
            return "test", m[1]
    if lang == "ts":
        t = re.sub(
            r"^(?:(?:export|default|declare|async|public|private|protected|static|readonly|override|abstract)\s+){1,6}",
            "",
            t,
        )
        if m := re.match(r"(function|class|interface|type)\*?\s+(\w+)", t):
            return m.groups()
        if m := re.match(r"(?:const|let|var)\s+(\w+).*=>\s*(?:\{|$)", t):
            return "fn", m[1]
        if m := re.match(r"(?:const|let|var)\s+(\w+).*? = \s*(?:async\s+)?(\(.*)", t):
            if m[2][-1] in "(,":
                return "arrow", m[1]
        if m := re.match(r"((?:(?! = ).)*?)([A-Za-z_$]\w*) = \s*(?:async\s+)?(?:function|\(.*=> \{)", t):
            if not m[1] or m[1].endswith("."):
                return "fn", m[2]
        if not parent and (m := re.match(r"""(test|it|describe)\(\s*(["'])((?:\\.|(?!\2)[^\\])*)\2""", t)):
            title = re.sub(r"\\.", " ", m[3])
            label = re.sub("[^A-Za-z0-9]+", "_", title).strip("_")[:40].rstrip("_")
            return ("describe" if m[1] == "describe" else "test"), label or "untitled"
        if parent and (m := re.match(r"(?:(?:get|set) )?(\w+)\s*[(<]", t)):
            if m[1] not in CONTROL:
                return "method", m[1]
    if lang == "go":
        if m := re.match(r"func\s+(?:\([^)]*\)\s*)?(\w+)", t):
            return "func", m[1]
        if m := re.match(r"type\s+(\w+)\s+(struct|interface)", t):
            return m[2], m[1]
    if lang == "cpp":
        if m := re.match(r"(namespace|struct|class)\s+(\w+)", t):
            return m.groups()
        if (
            "(" in t
            and (")" in t[t.index("(") :] or (t[-1] in ",(" and "=" not in t.split("(")[0]))
            and not t.startswith(("#", "typedef "))
            and (m := re.search(r"(\w+)\s*$", t.split("(")[0]))
            and (m.start() > 0 or typed)
            and m[1] not in CONTROL
        ):
            return "fn", m[1]


# Track lexical state across lines so punctuation in strings, regexes, comments
# and template literals never terminates the enclosing function.
JS_PREFIX = re.compile(
    r"\b(?:in|of|do|new|case|void|else|throw|yield|await|return|typeof|delete|default|instanceof)\s*$"
)
JS_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\[])+/[a-zA-Z]*")
RAW_RS = re.compile(r'(?:[bc]?r)(#*)"')
RAW_CPP = re.compile(r'(?:u8|u|U|L)?R"([^()\s\\]{0,16})\(')
CLOSED = re.compile(r""""(?:\\.|[^"\\])*(?:"|\\$)|'(?:\\.|[^'\\])*(?:'|\\$)""")
RUST_CHAR = re.compile(r"'(?:\\.[^']{0,8}|[^\\'])'")


def brace_lines(code, lang):
    depth = [0]
    masked = []
    closing = ""
    template = False
    stack = []
    for row in code:
        punctuation = []
        d = depth[-1]
        i = 0
        while i < len(row):
            if closing == "string":
                m = re.compile(r'(?:\\.|[^"\\])*("|\\$)?').match(row, i)
                i = m.end()
                if m[1] == '"':
                    closing = ""
                continue
            if closing:
                stop = row.find(closing, i)
                if stop < 0:
                    break
                i = stop + len(closing)
                closing = ""
                continue
            c = row[i]
            if template:
                if c == "\\":
                    i += 2
                    continue
                if row.startswith("$" + "{", i):
                    d += 1
                    template = False
                    i += 2
                    continue
                if c == "\x60":
                    stack.pop()
                    template = False
                i += 1
                continue
            if row.startswith("//", i):
                break
            if row.startswith("/*", i):
                closing = "*/"
                i += 2
                continue
            if lang == "ts" and c == "/" and row[i - 1 : i] != "<":
                before = row[:i].rstrip()
                if (
                    not before
                    or before[-1] in "([{,;:=!&|?+-*%^~<>"
                    or JS_PREFIX.search(before)
                ):
                    if m := JS_REGEX.match(row, i):
                        i = m.end()
                        continue
            if lang == "rs" and c in "bcr" and (m := RAW_RS.match(row, i)):
                closing = '"' + m[1]
                i = m.end()
                continue
            if lang == "cpp" and c in "uULR" and (m := RAW_CPP.match(row, i)):
                closing = ")" + m[1] + '"'
                i = m.end()
                continue
            if c == "\x60" and lang == "ts":
                if len(stack) >= 64:
                    return None
                stack.append(d)
                template = True
            elif c == "\x60" and lang == "go":
                closing = c
            elif c in ("'", '"'):
                if lang in ("rs", "cpp") and c == "'":
                    m = RUST_CHAR.match(row, i)
                    i = m.end() if m else i + 1
                    continue
                m = CLOSED.match(row, i)
                if c == '"' and (m[0][-1] == "\\" if m else lang == "rs"):
                    closing = "string"
                    break
                i = m.end() if m else i + 1 if lang == "ts" else len(row)
                continue
            elif c == "{":
                d += 1
                punctuation.append(c)
            elif c == "}" and d:
                d -= 1
                if stack and d == stack[-1]:
                    template = True
            elif c == ";":
                punctuation.append(c)
            i += 1
        depth.append(d)
        masked.append("".join(punctuation))
    if depth[-1] or closing or stack or template:
        return None
    return depth, masked


def indentation(line):
    head = line[: len(line) - len(line.lstrip(" \t"))]
    return len(head) + 3 * head.count("\t")


CONTAINERS = ("class", "describe", "namespace", "impl", "mod", "trait", "interface")
STARTS = {
    "rs": r"pub |pub\(|priv |async |unsafe |const |extern |static |type |use |fn |struct |enum |impl |trait |mod |test \"",
    "ts": r"export |declare |abstract |import |module\.exports|describe\(|it\(|test\(|function |async function |class |interface |type |const |let |var ",
    "go": r"func |type |var |const |import |package ",
}


def brace_symbols(code, lang):
    scanned = brace_lines(code, lang)
    if not scanned:
        return []
    depth, masked = scanned
    total = len(code)

    def wrapper(lines):
        return lines >= MIN_WRAPPER_LINES and lines * 2 >= total

    def typed(i):
        """The line above holds only a C return type."""
        above = code[i - 1].strip() if i else ""
        return bool(lang == "cpp" and re.fullmatch(r"(?!(?:else|do)$)[A-Za-z_$][\w$ \t*&:<>]*(?<!:)", above, re.ASCII))

    def starts(line):
        return re.match(STARTS[lang], line) if lang in STARTS else False

    result = []
    parents = []  # (name, last line, depth, is a class)
    i = 0
    while i < total:
        while parents and i > parents[-1][1]:
            parents.pop()
        start = i
        i += 1
        if depth[start] and not (parents and depth[start] == parents[-1][2] + 1):
            continue
        parent = parents[-1][0] if parents else ""
        text = code[start].strip()
        comment = text.startswith(("//", "/*", "* ", "*/", "#[", "@")) or text == "*"
        decl = None if comment else declaration(text, lang, bool(parents) and parents[-1][3], typed(start))
        if not decl:
            if depth[start + 1] > depth[start]:
                end = start
                while end + 1 < total and depth[end + 1] > depth[start]:
                    end += 1
                if wrapper(end - start + 1):
                    parents.append(("", end, depth[start + 1] - 1, False))
            continue
        kind, name = decl
        pending = 0
        found = fallback = None
        for j in range(start, min(start + (2 if kind == "type" else MAX_HEADER_LINES), total)):
            text = code[j].strip()
            if j > start and depth[j] == depth[start] and (pending <= 0 or indentation(code[j]) <= indentation(code[start])) and starts(text):
                break
            pending += text.count("(") - text.count(")")
            if "{" in masked[j]:
                if kind == "arrow" and pending <= 0 and "=>" not in text:
                    break
                if kind in ("test", "describe") or pending <= 0:
                    found = j
                    break
                if fallback is None:
                    fallback = j
            if pending <= 0 and (masked[j].startswith(";") or (lang == "go" and kind == "func")):
                break
        if found is None and kind != "arrow":
            found = fallback
        if found is None:
            continue
        j = end = found
        while end + 1 < total and depth[end + 1] > depth[start]:
            end += 1
        if kind == "arrow":
            kind = "fn"
        nests = kind in CONTAINERS or wrapper(end - start + 1)
        top = start - 1 if kind == "fn" and typed(start) else start
        result.append((top, start, j, end, kind, name, parent, nests))
        if nests and end > j:
            parents.append((name, end, depth[start], kind == "class"))
            i = j + 1
        else:
            i = end + 1
    return result


def python_symbols(code):
    import io
    import tokenize

    masked = code.copy()
    try:
        for tok in tokenize.generate_tokens(io.StringIO("\n".join(code)).readline):
            if tok.type not in (tokenize.STRING, tokenize.COMMENT):
                continue
            a, b = tok.start[0] - 1, tok.end[0] - 1
            if b > a:
                for j in range(a + 1, b + 1):
                    masked[j] = ""
    except (tokenize.TokenError, IndentationError):
        return []
    result = []
    indent = [
        len(x) - len(x.lstrip()) + 3 * x[: len(x) - len(x.lstrip())].count("\t")
        for x in code
    ]
    parents = []  # Enclosing classes, outermost first.
    i = 0
    while i < len(code):
        start = i
        i += 1
        if not masked[start].strip() or masked[start].lstrip().startswith("#"):
            continue
        while parents and indent[start] <= parents[-1][1]:
            parents.pop()
        m = re.match(r"(?:async )?(def|class)\s+(\w+)", masked[start].strip())
        if not m:
            continue
        kind, name = m.groups()
        pending = 0
        for j in range(start, min(start + MAX_HEADER_LINES, len(code))):
            suite = None
            text = re.sub(r"""\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'""", "", masked[j]).split("#")[0]
            for at, c in enumerate(text):
                pending += (c in "([{") - (c in ")]}")
                if c == ":" and pending <= 0:
                    suite = text[at + 1 :].strip()
                    break
            if suite is None:
                continue
            end = j
            if not suite:
                for k in range(j + 1, len(code)):
                    if masked[k].lstrip().startswith("#"):
                        continue
                    if masked[k].strip() and indent[k] <= indent[start]:
                        break
                    if code[k].strip():
                        end = k
            container = kind == "class"
            parent = parents[-1][0] if parents and not container else ""
            result.append((start, start, j, end, kind, name, parent, container))
            if container and not suite:
                parents.append((name, indent[start]))
                i = j + 1
            else:
                i = end + 1
            break
    return result


def slice_code(s, path, context):
    lang = language(path, s)
    if not lang:
        return
    rows = terminated(s)
    g = gutter(rows)
    first, end, base = g or (0, len(rows), 1)
    count = end - first
    if count <= 250:
        return
    code = [r.rstrip("\r\n") for r in rows[first:end]]
    numbers = list(range(base, base + count))
    if g:
        for i, r in enumerate(code):
            if m := GUTTER.match(r):
                numbers[i] = int(m[1])
                code[i] = r[m.end() :]
    py = lang == "py"
    symbols = python_symbols(code) if py else brace_symbols(code, lang)
    if len(symbols) < 3:
        return
    def query(focused):
        terms = set()
        constants = set()
        refs = []
        base = os.path.basename(path).lower()
        for index, src in enumerate(context):
            text = src if index != 2 else "\n".join(
                line for line in src.split("\n") if " " in line or not language(line, "")
            )
            if os.path.splitext(base)[1]:
                text = re.sub(r"(?<![a-zA-Z_])" + re.escape(base) + r"(?![a-zA-Z_0-9])", " ", text)
            for token in IDENT.findall(text):
                if "_" in token and token[0].isupper() and token.isupper() and len(token) >= 3:
                    constants.add(token.lower())
                    parts = [token]
                else:
                    parts = [token] if focused and "_" in token else [token, *SPLIT.split(token)]
                for t in parts:
                    if len(terms) < 128 and len(t) >= 3 and t.lower() not in STOP:
                        terms.add(t.lower())
                if len(terms) >= 128:
                    break
            for prefix in ([os.path.basename(path) + ":"] if path else []) + ["line "]:
                refs.extend(
                    int(x) for x in re.findall(re.escape(prefix) + r"(\d{1,7})", src, re.I)
                )
                refs = refs[:32]
        return terms, constants, refs

    terms, constants, refs = query(False)
    focused = any("_" in t for t in terms - constants) and any(
        not container and "_" in name and name.lower() in terms
        for *_, name, _, container in symbols
    )
    if not focused:
        names = {name for *_, name, _, container in symbols if not container and len(name) >= 3}
        focused = any(
            re.search(r"([A-Za-z0-9_]*)(?:\(\))?$", span)[1] in names
            for span in re.findall(r"`([^`]*)`", context[0])
        )
    if focused:
        terms, constants, refs = query(True)

    def doc(line):
        t = line.strip()
        if py:
            return t.startswith(("@", "#"))
        return t == "*" or t.startswith(("//", "/*", "* ", "*/", "#[", "@"))

    def name_score(name, exact, part):
        return exact * (name.lower() in terms) + part * sum(
            t.lower() in terms for t in SPLIT.split(name)
        )

    def callee(token):
        return token.lower() if len(token) >= 4 else token

    blocks = []
    kept = set()
    relevant = set()
    calls = set()
    functions = []
    for a, decl, j, k, kind, name, parent, container in symbols:
        if container:
            continue
        while a and doc(code[a - 1]):
            a -= 1
        i = len(blocks)
        blocks.append((a, j, k, kind, name, parent, decl))
        if k - a < 6 or k <= j or (a < 35 and k - a < 60):
            kept.add(i)
        if kind in ("fn", "function", "func", "def", "method"):
            functions.append(i)
        score = name_score(name, 100, 10 if focused else 35) + name_score(parent, 50, 20)
        if any(numbers[a] <= v <= numbers[k] for v in refs):
            score += 120
        tokens = IDENT.findall("".join(rows[first + j : first + k + 1]))
        if score < 35 and k > j:
            hits = {t.lower() for t in tokens} & terms
            score += 35 if hits & constants else (5 if focused else 15) * len(hits)
        if score >= 35:
            relevant.add(i)
            calls.update(map(callee, tokens))

    if relevant:
        kept.update(relevant)
        # Only direct references from the original relevant set, in declaration order.
        promoted = 0
        for i, (_, _, _, kind, name, *_) in enumerate(blocks):
            if i not in kept and kind != "test" and len(name) >= 3 and callee(name) in calls:
                kept.add(i)
                promoted += 1
                if promoted == 8:
                    break
    else:
        kept.update(functions[:2] + functions[-1:])
        for i, (a, _, k, kind, *_) in enumerate(blocks):
            if kind in ("struct", "enum", "type", "interface") and k - a < 25:
                kept.add(i)

    tail = count - 15
    drop = bytearray(count)
    for i, (_, j, k, *_, decl) in enumerate(blocks):
        if i not in kept:
            left, right = max(35, min(j + 1, decl + DROPPED_HEAD_LINES)), min(tail, k + int(py))
            drop[left:right] = b"\1" * max(0, right - left)

    i = 0
    while i < len(blocks):
        a, j, k, _, _, parent, _ = blocks[i]
        if i in kept or a < 35 or k >= tail:
            i += 1
            continue
        stop = i + 1
        while stop < len(blocks) and stop not in kept:
            start, _, last, _, _, owner, _ = blocks[stop]
            if last >= tail or owner != parent or any(
                line.strip() and not doc(line) for line in code[k + 1 : start]
            ):
                break
            k = last
            stop += 1
        if stop - i >= 3:
            while not py and a < j and code[a].strip().startswith("*"):
                a += 1
            drop[a : k + 1] = b"\1" * (k + 1 - a)
        i = stop

    out = rows[:first]
    cursor = omitted = 0
    sep = "." if lang in ("ts", "py") else "::"
    block_index = 0
    for match in re.finditer(b"\1{4,}", drop):
        left, right = match.span()
        out.extend(rows[first + cursor : first + left])
        labels = []
        extra = 0
        while block_index < len(blocks) and blocks[block_index][2] < left:
            block_index += 1
        index = block_index
        whole = index + 1 < len(blocks) and blocks[index + 1][0] < right
        last_owner = ""
        while index < len(blocks) and blocks[index][0] < right:
            a, _, k, kind, name, parent, _ = blocks[index]
            index += 1
            if k < left:
                continue
            if len(labels) == MAX_MARKER_LABELS:
                extra += 1
                continue
            owner = kind + " " + (parent + sep if parent else "")
            label = name if owner == last_owner else owner + name
            last_owner = owner
            labels.append(f"{label} {numbers[a]}-{numbers[k]}" if whole else label)
        if extra:
            labels.append(f"+{extra} more")
        out.append(
            f"{'#' if py else '//'} ... [lines {numbers[left]}-{numbers[right - 1]} omitted by transfusion: {', '.join(labels)}] ...\n"
        )
        cursor = right
        omitted += right - left
    out.extend(rows[first + cursor :])
    result = "".join(out)
    if not result.endswith("\n"):
        result += "\n"
    result += f"{'#' if py else '//'} [transfusion: kept {count - omitted}/{count} lines. To see hidden code, read only its lines with offset and limit]"
    if omitted >= 30 and size(result) * 100 < size(s) * 80:
        return result


def reject_constant(value):
    raise ValueError("invalid JSON number")


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def strings(obj, depth=0):
    if depth > 16:
        return
    if isinstance(obj, str):
        yield obj
    if isinstance(obj, (list, dict)):
        for item in obj.values() if isinstance(obj, dict) else obj:
            yield from strings(item, depth + 1)


def genuine_text(text):
    rest = text.lstrip(" \t\r\n")
    while rest.startswith("<system-reminder>"):
        _, closed, rest = rest.partition("</system-reminder>")
        if not closed:
            return ""
        rest = text = rest.lstrip(" \t\r\n")
    return text if rest else ""


def scan(body, route):
    calls = {}
    targets = []
    args = []
    errors = []
    prompt = ""
    first = None
    systems = []
    anthropic = route == "anthropic.messages"
    field = "system" if anthropic else "instructions"
    spans = {}
    last_assistant = -1

    if field in body and route != "openai.chat_completions":
        systems.append(body[field])

    def call(cid, name, inputs):
        raw = "\n".join(strings(inputs))
        args.append(cap(raw, 4096))
        data = (
            json.loads(raw, object_pairs_hook=unique)
            if isinstance(inputs, str)
            else inputs
        )
        if not isinstance(data, dict):
            data = {}
        paths = {v for k, v in data.items() if k in PATHS and isinstance(v, str) and v}
        path = next(iter(paths), "")
        bypass = (
            len(paths) > 1
            or sensitive(path)
            or any(data.get(k) is not None for k in RANGES)
            or any(is_shell_range_command(str(data.get(k, ""))) for k in ("cmd", "command"))
        )
        calls[cid] = (name.lower(), path, bypass)

    def result(cid, obj, key, turn):
        if not cid:
            return
        name, path, skip = calls.get(cid, ("", "", False))
        data = obj.get(key)
        err = obj.get("is_error", False)
        if err:
            errors.append(cap("\n".join(strings(data)), 8192))
        if skip:
            return
        if isinstance(data, str):
            targets.append((obj, key, f"s:{size(cid)}:{cid}:r0", turn, name, path, err))
        elif isinstance(data, list):
            for i, x in enumerate(data):
                if (
                    isinstance(x, dict)
                    and x.get("type") in ("text", "input_text", "output_text")
                    and isinstance(x.get("text"), str)
                ):
                    targets.append(
                        (
                            x,
                            "text",
                            f"a:{size(cid)}:{cid}:{i}:r0",
                            turn,
                            name,
                            path,
                            err or len(data) > 1,
                        )
                    )

    msgs = body.get("input" if route == "openai.responses" else "messages", [])
    turn = 0
    prev = False
    for i, m in enumerate([msgs] if isinstance(msgs, str) else msgs):
        if isinstance(m, str):
            m = {"role": "user", "content": m}
        role = m.get("role")
        typ = m.get("type")
        content = m.get("content")
        tool = role in ("tool", "function") or typ == "function_call_output"
        turn += not (tool and prev)
        prev = tool
        if role == "assistant" or route == "openai.responses" and typ == "function_call":
            last_assistant = i
        if role in ("system", "developer") and first is None and not anthropic:
            systems.append(content)
        if role == "user":
            if first is None:
                first = content
            if isinstance(content, str):
                texts = [content]
            else:
                texts = []
                for part in content:
                    if not anthropic and isinstance(part, str):
                        texts.append(part)
                    elif isinstance(part, dict) and isinstance(part.get("text"), str):
                        if not anthropic or part.get("type") in ("text", "input_text"):
                            texts.append(part["text"])
            text = "\n".join(filter(None, map(genuine_text, texts)))
            if text:
                prompt = cap(text, 16384)
        if anthropic:
            for idx, x in enumerate(content if isinstance(content, list) else []):
                if not isinstance(x, dict):
                    continue
                if role in ("user", "system", "developer") and x.get("type") == "tool_addition":
                    spans[id(content), idx] = i
                if role == "assistant" and x.get("type") == "tool_use":
                    call(x["id"], x["name"], x.get("input", {}))
                if role == "user" and x.get("type") == "tool_result":
                    result(x["tool_use_id"], x, "content", i)
        elif typ == "function_call":
            call(m["call_id"], m["name"], m["arguments"])
        elif typ == "function_call_output":
            result(m["call_id"], m, "output", turn)
        elif role == "assistant":
            for x in m.get("tool_calls", []):
                f = x["function"]
                call(x["id"], f["name"], f["arguments"])
        elif role == "tool":
            result(m["tool_call_id"], m, "content", turn)
    return (
        systems,
        first,
        targets,
        (prompt, "\n".join(errors[-2:]), "\n".join(args[-4:])),
        {key: index > last_assistant for key, index in spans.items()},
    )


def slice_floor(body_bytes, model):
    """Smaller cuts count while a session is on its way to its model's long-prompt price."""
    name = re.sub(r"-(?:\d{8}|\d{4}-\d\d-\d\d)$", "", model if isinstance(model, str) else "")
    tier = LONG_PROMPT_TIERS.get(name, 0)
    return NEAR_TIER_MIN_SLICE_SAVINGS if tier // 2 <= body_bytes * 2 // 7 < tier else BALANCED_MIN_SLICE_SAVINGS


def pipeline(s, name, path, turn, prev, context, mode, restricted, floor=BALANCED_MIN_SLICE_SAVINGS):
    def candidates():
        if prev and s == prev[0]:
            yield "dedup", dedup(s, path, turn, prev)
        yield "junk", junk(s, path, name)
        if prev and s != prev[0]:
            yield "dedup", dedup(s, path, turn, prev)
        yield "logs", logs(s, name)
        if not restricted and mode in ("balanced", "aggressive"):
            sliced = slice_code(s, path, context)
            if sliced and (mode == "aggressive" or size(s) - size(sliced) >= floor):
                yield "slicer", sliced

    for tag, result in candidates():
        if result and result.strip() and size(result) < size(s):
            return tag, result
    return "", s


def minify_addition(block):
    tool = block.get("tool")
    if not isinstance(tool, dict) or tool.get("type") != "tool_definition":
        return
    definition = tool.get("definition")
    if isinstance(definition, dict):
        return wire({**block, "tool": {
            **tool, "definition": minify(definition, ctx="tool", depth=1)
        }})


def splice(raw, body, changes, spans, compact):
    """Only replace targeted JSON spans. Preserve all untouched wire bytes."""
    decoder = json.JSONDecoder()
    space = re.compile(r"\s*")
    edits = []

    def walk(obj, pos):
        pos = space.match(raw, pos).end()
        if not isinstance(obj, (dict, list)):
            return decoder.raw_decode(raw, pos)[1]
        pos += 1
        for idx, key in enumerate(obj if isinstance(obj, dict) else range(len(obj))):
            pos = space.match(raw, pos).end()
            if idx:
                pos = space.match(raw, pos + 1).end()
            if isinstance(obj, dict):
                pos = json.decoder.scanstring(raw, pos + 1)[1]
                pos = space.match(raw, pos).end() + 1
            start = space.match(raw, pos).end()
            if (id(obj), key) in spans:
                pos = decoder.raw_decode(raw, start)[1]
                replacement = compact(spans[id(obj), key], obj[key], raw[start:pos])
                if replacement:
                    edits.append((start, pos, replacement))
            elif (id(obj), key) in changes:
                pos = json.decoder.scanstring(raw, start + 1)[1]
                edits.append((start, pos, wire(changes[id(obj), key])))
            else:
                pos = walk(obj[key], start)
        return space.match(raw, pos).end() + 1

    walk(body, 0)
    result = []
    cursor = 0
    for start, end, text in edits:
        result.extend((raw[cursor:start], text))
        cursor = end
    result.append(raw[cursor:])
    return "".join(result)


class Replay:
    def __init__(self, capacity=16384):
        # Simulate SQLite read-through by retaining every pinned result and policy.
        # Only deterministic prompt rewrites can be evicted and recomputed.
        self.cache = {}
        self.capacity = max(0, capacity)
        self.prompt_memo = OrderedDict()
        self.prompt_bytes = 0

    def _publish(self, staged, memo):
        total = self.prompt_bytes + sum(map(size, memo.values()))
        evicted = []
        try:
            for key, value in staged.items():
                self.cache[key] = value
            for key, value in memo.items():
                self.prompt_memo[key] = value
            while len(self.prompt_memo) > self.capacity or total > 67108864:
                key, value = next(iter(self.prompt_memo.items()))
                if key not in memo:
                    evicted.append((key, value))
                self.prompt_memo.popitem(last=False)
                total -= size(value)
        except Exception:
            for key, value in reversed(evicted):
                self.prompt_memo[key] = value
                self.prompt_memo.move_to_end(key, last=False)
            # Only misses are staged. A setter may raise after inserting its key.
            for key in staged:
                self.cache.pop(key, None)
            for key in memo:
                self.prompt_memo.pop(key, None)
            raise
        self.prompt_bytes = total

    def process(self, raw, route, client, mode):
        try:
            if not raw:
                return raw, Counter(), 0, False
            text = raw.decode() if isinstance(raw, bytes) else raw
            body = json.loads(text, object_pairs_hook=unique, parse_constant=reject_constant)
            systems, first, targets, context, spans = scan(body, route)
            tools = body.get("tools", [])
            sid, th = fingerprint(route, client, systems, tools, first)
            if mode == "passthrough" or not sid:
                for obj, key, *_ in targets:
                    sha(obj[key])
                return raw, Counter(), 0, False
            changes = {}
            staged = {}
            candidates = {}
            bases = {}
            credits = Counter()
            replayed = 0
            for obj, key, block, turn, name, path, restricted in targets:
                s = obj[key]
                digest = sha(s)
                eligible = bool(
                    path and name in READ and first is not None and not restricted
                )
                bound = candidates.get(path) if eligible else None
                effective = block
                if bound and bound[1] < turn:
                    effective += ":b" + sha(bound[3] + ":" + bound[2])[:8]
                else:
                    bound = None
                current = (s, turn, digest, block)
                if eligible and (
                    path not in candidates or bound and bound[2] != digest
                ):
                    candidates[path] = current
                ck = (sid, effective, digest, 1)
                if ck in staged or ck in self.cache:
                    tag, result = staged[ck] if ck in staged else self.cache[ck]
                    if tag:
                        replayed += size(s) - size(result)
                else:
                    if secret(s):
                        continue
                    prev = bound[:3] if bound and bases.get(path) is bound else None
                    tag, result = pipeline(
                        s, name, path, turn, prev, context, mode, restricted,
                        slice_floor(size(text) - replayed, body.get("model")),
                    )
                    if tag and secret(result):
                        continue
                    if tag:
                        credits[tag] += size(s) - size(result)
                    staged[ck] = (tag, result if tag else "")
                if tag:
                    changes[id(obj), key] = result
                if (
                    eligible
                    and tag not in ("slicer", "junk")
                    and not (
                        tag == "dedup" and result.startswith("[transfusion: unchanged")
                    )
                ):
                    if (
                        path not in bases
                        or bases[path][1] < turn
                        and bases[path][2] != digest
                    ):
                        bases[path] = current
            if th and isinstance(tools, list):
                spans[id(body), "tools"] = False
            # A single policy covers tools[] and all later inline tool definitions.
            policy = (sid, "__session_tools_policy__", th, 1)
            if spans:
                if policy in self.cache:
                    enabled = self.cache[policy][0]
                else:
                    enabled = mode == "aggressive"
                    staged[policy] = (enabled, "")
                if not enabled:
                    spans.clear()

            memo = {}

            def compact(is_new, value, literal):
                nonlocal replayed
                key = (sid, sha(literal))
                if key in memo:
                    result = memo[key]
                    known = True
                elif key in self.prompt_memo:
                    result = self.prompt_memo[key]
                    known = True
                else:
                    known = False
                    if value is not tools and secret(literal):
                        return
                    result = wire(minify(value)) if value is tools else minify_addition(value)
                    if not result or size(result) >= size(literal):
                        return
                    # Blood recomputes credential-bearing tools[] on every turn.
                    # Inline additions instead stay verbatim when screened.
                    if not secret(result):
                        memo[key] = result
                    elif value is not tools:
                        return
                delta = size(literal) - size(result)
                if not known and (policy in staged or is_new):
                    credits["tools"] += delta
                else:
                    replayed += delta
                return result

            sent = raw
            if changes or spans:
                sent = splice(text, body, changes, spans, compact)
                if isinstance(raw, bytes):
                    sent = sent.encode()
            self._publish(staged, memo)
            return sent, credits, replayed, False
        except Exception:
            return raw, Counter(), 0, True


def summary(samples):
    def stats(values):
        v = sorted(values)
        n = len(v)
        return dict(
            count=n,
            mean_us=sum(v) / n,
            **{f"p{p}_us": v[(n * p - 1) // 100] for p in (50, 95, 99)},
        )

    groups = {}
    for key, label in (("category", "by_category"), ("size_bucket", "by_bucket")):
        g = defaultdict(list)
        for row, us in samples:
            g[row[key]].append(us)
        groups[label] = {k: stats(v) for k, v in g.items()}
    values = [us for _, us in samples]
    result = stats(values)
    result["samples"] = result.pop("count")
    return dict(result, max_us=max(values), **groups)


def peak_rss():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


def corpus_row(line):
    """Keep the original body token, including escapes and numeric spellings."""
    row = json.loads(line, object_pairs_hook=unique, parse_constant=reject_constant)
    if not isinstance(row, dict) or not isinstance(row.get("body"), dict):
        raise ValueError("expected a request object")
    # The validated object's insertion order matches the fields on the wire.
    decoder = json.JSONDecoder()
    pos = line.index("{") + 1
    for key in row:
        _, end = decoder.raw_decode(line, line.index('"', pos))
        start = line.index(":", end) + 1
        while line[start].isspace():
            start += 1
        _, pos = decoder.raw_decode(line, start)
        if key == "body":
            row.pop("body")
            return row, line[start:pos]


def benchmark(path, mode, iters, warmup):
    corpus = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                corpus.append(corpus_row(line))
    if not corpus:
        raise ValueError("empty corpus")
    timings = []
    cold = []
    payloads = []
    savings = Counter()
    new = Counter({p: 0 for p in PASSES})
    mismatches = 0
    # Independent session state per iteration. Even with --iters 1, verify a second replay.
    for run in range(-warmup, max(2, iters) + 1):
        isolated = run == max(2, iters)
        replay = Replay()
        for i, (row, raw) in enumerate(corpus):
            if isolated:
                replay = Replay()
            begin = time.perf_counter_ns()
            sent, passed, reused, failed = replay.process(
                raw, row["route"], row["session_id"], mode
            )
            us = (time.perf_counter_ns() - begin) // 1000
            if isolated:
                cold.append((row, us))
                continue
            if run < 0:
                continue
            if run < iters:
                timings.append((row, us))
            digest = sha(sent)
            if run:
                mismatches += digest != payloads[i]["sha256"]
                continue
            info = {k: row[k] for k in ("id", "category", "size_bucket")}
            info.update(
                orig_bytes=size(raw),
                sent_bytes=size(sent),
                fail_open=failed,
                passes=[p for p in PASSES if passed[p]],
                sha256=digest,
            )
            payloads.append(info)
            savings.update(
                orig_bytes=size(raw),
                sent_bytes=size(sent),
                new_stripped_bytes=sum(passed.values()),
                replayed_stripped_bytes=reused,
            )
            new.update(passed)
    return dict(
        engine="python",
        mode=mode,
        corpus_count=len(corpus),
        warmup=warmup,
        iters=iters,
        deterministic=not mismatches,
        determinism_mismatches=mismatches,
        fail_open_count=sum(x["fail_open"] for x in payloads),
        peak_rss_kib=peak_rss(),
        binary_size_bytes=os.path.getsize(__file__),
        session_replay=summary(timings),
        cold_isolated=summary(cold),
        savings=dict(savings, pass_bytes=new),
        per_payload=payloads,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--mode", choices=MODES, default="safe")
    parser.add_argument("--iters", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    if a.iters < 1 or a.warmup < 0:
        parser.error("require iters >= 1 and warmup >= 0")
    output = benchmark(a.corpus, a.mode, a.iters, a.warmup)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
