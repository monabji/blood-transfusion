"""Deterministic 24-task multi-file coding eval suite (12 Python, 12 Node.js).

Each task materializes a self-contained multi-file repository with:
- 3-5 source files, including at least one realistic 360-440 line module
- A visible test suite with 60-100 passing tests and 2-4 failing tests
- A large fixture (>20KB CSV/JSON for Python) or package-lock.json (>25KB for Node.js)
- A README.md describing the contract and failing behavior
- Hidden verification tests kept out of the initial workspace until `inject_hidden_tests`
- A verified `reference_fix` applied by `apply_reference_fix`
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Sequence, Tuple, Union

PatchSpec = Union[str, Sequence[Tuple[str, str]], Callable[[str], str]]


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    language: str  # "python" | "node"
    title: str
    prompt: str
    test_cmd: Tuple[str, ...]
    files: Dict[str, str]
    hidden_tests: Dict[str, str]
    reference_fix: Dict[str, PatchSpec]
    primary_source: str
    fixture_path: str


def _fake_integrity(name: str, version: str) -> str:
    digest = hashlib.sha512(f"transfusion-fixture:{name}@{version}".encode("utf-8")).digest()
    return "sha512-" + base64.b64encode(digest).decode("ascii")


def _make_json_fixture(kind: str, count: int = 120) -> str:
    records = []
    categories = ["alpha", "beta", "gamma", "delta", "epsilon"]
    regions = ["us-east-1", "us-west-2", "eu-central-1", "ap-southeast-1"]
    for i in range(count):
        digest = hashlib.sha256(f"{kind}:{i}".encode("utf-8")).hexdigest()[:16]
        records.append({
            "id": f"{kind[:4]}-{i:04d}",
            "seq": i,
            "category": categories[i % len(categories)],
            "region": regions[i % len(regions)],
            "weight": round(((i * 37) % 1000) / 10.0, 2),
            "enabled": (i % 5) != 0,
            "checksum": digest,
            "tags": [f"env-{(i % 3)}", f"tier-{(i % 4)}", f"shard-{(i % 8)}"],
        })
    payload = {
        "schema_version": 1,
        "dataset": kind,
        "record_count": len(records),
        "records": records,
    }
    return json.dumps(payload, indent=2) + "\n"


def _make_csv_fixture(kind: str, rows: int = 260) -> str:
    header = "id,timestamp,customer,region,sku,qty,unit_price,status,note"
    lines = [header]
    customers = ["Acme Corp", "Northwind Labs", "Globex, Inc.", "Initech", "Umbrella Co"]
    regions = ["us-east", "us-west", "eu-west", "ap-south"]
    statuses = ["paid", "pending", "shipped", "refunded"]
    for i in range(rows):
        cust = customers[i % len(customers)]
        if "," in cust:
            cust = f'"{cust}"'
        note = f'"order {i:04d} ref-{hashlib.md5(f"{kind}:{i}".encode()).hexdigest()[:10]}"'
        qty = (i % 9) + 1
        price = f"{12.5 + (i % 40) * 1.25:.2f}"
        day = (i % 28) + 1
        hour = i % 24
        minute = (i * 7) % 60
        ts = f"2026-03-{day:02d}T{hour:02d}:{minute:02d}:00Z"
        lines.append(
            f"ORD-{i:05d},{ts},{cust},{regions[i % 4]},SKU-{1000 + (i % 75)},{qty},{price},{statuses[i % 4]},{note}"
        )
    return "\n".join(lines) + "\n"


def _make_package_lock(pkg_name: str, count: int = 72) -> str:
    packages: Dict[str, dict] = {
        "": {
            "name": pkg_name,
            "version": "1.0.0",
            "license": "MIT",
            "dependencies": {},
            "devDependencies": {},
            "engines": {"node": ">=18.0.0"},
        }
    }
    base_names = [
        "core-util", "stream-buf", "path-match", "mini-glob", "json-walk",
        "text-wrap", "hash-ring", "time-span", "lru-node", "event-bus",
        "http-codec", "uri-parts", "schema-kit", "type-check", "diff-line",
        "cli-table", "color-ansi", "log-sink", "retry-ops", "backoff-ms",
        "rate-slot", "cron-tick", "sem-ver", "cookie-bag", "fsm-core",
        "task-pool", "pipe-seq", "byte-view", "utf8-safe", "str-escape",
        "obj-merge", "arr-chunk", "num-clamp", "date-fmt", "env-read",
        "cfg-load",
    ]
    for i in range(count):
        dep_name = f"@acme/{base_names[i % len(base_names)]}-{i // len(base_names)}"
        ver = f"{(i % 4) + 1}.{(i * 3) % 15}.{(i * 7) % 20}"
        if i < 6:
            packages[""]["dependencies"][dep_name] = f"^{ver}"
        elif i < 10:
            packages[""]["devDependencies"][dep_name] = f"^{ver}"
        entry: dict = {
            "version": ver,
            "resolved": f"https://registry.npmjs.org/{dep_name}/-/{dep_name.split('/')[-1]}-{ver}.tgz",
            "integrity": _fake_integrity(dep_name, ver),
            "license": "MIT" if i % 3 != 0 else "Apache-2.0",
            "engines": {"node": ">=18"},
        }
        if i >= 6:
            entry["dev"] = True
        if i + 2 < count:
            next_name = f"@acme/{base_names[(i + 2) % len(base_names)]}-{(i + 2) // len(base_names)}"
            next_ver = f"{((i + 2) % 4) + 1}.{((i + 2) * 3) % 15}.0"
            entry["dependencies"] = {next_name: f"^{next_ver}"}
        packages[f"node_modules/{dep_name}"] = entry
    lock = {
        "name": pkg_name,
        "version": "1.0.0",
        "lockfileVersion": 3,
        "requires": True,
        "packages": packages,
    }
    return json.dumps(lock, indent=2) + "\n"


def _make_package_json(pkg_name: str) -> str:
    return json.dumps({
        "name": pkg_name,
        "version": "1.0.0",
        "private": True,
        "type": "commonjs",
        "scripts": {
            "test": "node --test --test-reporter=spec test/visible.test.js",
        },
        "engines": {"node": ">=18.0.0"},
    }, indent=2) + "\n"


def _py_helper_block(domain: str, prefix: str, count: int = 14) -> str:
    """Generate realistic, cohesive, callable helper functions for Python modules."""
    chunks: List[str] = []
    for i in range(count):
        n = i + 1
        fn = f"{prefix}_helper_{n:02d}"
        chunks.append(f'''
def {fn}(value: int, offset: int = {n}) -> int:
    """Compute {domain} diagnostic bucket #{n} with bounded arithmetic."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("value must be an int")
    base = value + offset
    scaled = base * {(n % 5) + 2}
    if scaled < 0:
        return 0
    limit = {1000 + n * 137}
    if scaled > limit:
        return limit
    return scaled


def {prefix}_describe_{n:02d}(label: str, score: int) -> dict:
    """Build a normalized {domain} telemetry descriptor #{n}."""
    cleaned = label.strip().lower().replace(" ", "-") or "item-{n}"
    bucket = {fn}(score)
    severity = "high" if bucket > {500 + n * 40} else "normal"
    return {{
        "id": "{prefix}-{n:02d}",
        "label": cleaned,
        "bucket": bucket,
        "severity": severity,
        "domain": "{domain}",
    }}
''')
    return "\n".join(chunks)


def _js_helper_block(domain: str, prefix: str, count: int = 15) -> str:
    """Generate realistic, cohesive, callable helper functions for Node.js modules."""
    chunks: List[str] = []
    for i in range(count):
        n = i + 1
        fn = f"{prefix}Helper{n:02d}"
        chunks.append(f'''
function {fn}(value, offset = {n}) {{
  if (typeof value !== "number" || !Number.isFinite(value)) {{
    throw new TypeError("value must be a finite number");
  }}
  const base = Math.trunc(value) + offset;
  const scaled = base * {(n % 5) + 2};
  if (scaled < 0) return 0;
  const limit = {1000 + n * 137};
  return scaled > limit ? limit : scaled;
}}

function {prefix}Describe{n:02d}(label, score) {{
  const cleaned = String(label || "").trim().toLowerCase().replace(/\\s+/g, "-") || "item-{n}";
  const bucket = {fn}(score);
  return {{
    id: "{prefix}-{n:02d}",
    label: cleaned,
    bucket,
    severity: bucket > {500 + n * 40} ? "high" : "normal",
    domain: "{domain}",
  }};
}}
''')
    exports_list = ",\n  ".join(
        f"{prefix}Helper{i + 1:02d}, {prefix}Describe{i + 1:02d}" for i in range(count)
    )
    return "\n".join(chunks) + f"\nconst __{prefix}Helpers = {{\n  {exports_list}\n}};\n"


def _py_passing_helper_tests(module_import: str, prefix: str, count: int = 36) -> str:
    lines = [
        f"from {module_import} import " + ", ".join(
            f"{prefix}_helper_{i:02d}, {prefix}_describe_{i:02d}" for i in range(1, 15)
        ),
        "",
        "class TestDomainHelpers(unittest.TestCase):",
    ]
    for idx in range(count):
        n = (idx % 14) + 1
        val = (idx * 17) % 120
        fn = f"{prefix}_helper_{n:02d}"
        dfn = f"{prefix}_describe_{n:02d}"
        if idx % 2 == 0:
            lines.append(f"    def test_helper_bounds_{idx + 1:02d}(self):")
            lines.append(f"        res = {fn}({val})")
            lines.append(f"        self.assertGreaterEqual(res, 0)")
            lines.append(f"        self.assertLessEqual(res, {1000 + n * 137})")
            lines.append("")
        else:
            lines.append(f"    def test_describe_shape_{idx + 1:02d}(self):")
            lines.append(f"        info = {dfn}('Sample {idx}', {val})")
            lines.append(f"        self.assertEqual(info['id'], '{prefix}-{n:02d}')")
            lines.append(f"        self.assertIn(info['severity'], ('normal', 'high'))")
            lines.append("")
    # Add 36 more simple edge/negative checks so total passing tests land around 72+
    for idx in range(count):
        n = (idx % 14) + 1
        fn = f"{prefix}_helper_{n:02d}"
        lines.append(f"    def test_helper_negative_floor_{idx + 1:02d}(self):")
        lines.append(f"        self.assertEqual({fn}(-1000), 0)")
        lines.append(f"        self.assertGreater({fn}(50), 0)")
        lines.append("")
    return "\n".join(lines)


def _js_passing_helper_tests(module_require: str, prefix: str, count: int = 36) -> str:
    lines = [
        f"const {{ __{prefix}Helpers }} = require('{module_require}');",
        "",
    ]
    for idx in range(count):
        n = (idx % 15) + 1
        pad = f"{n:02d}"
        val = (idx * 19) % 140
        lines.append(f"test('helper bounds #{idx + 1:02d}', () => {{")
        lines.append(f"  const res = __{prefix}Helpers.{prefix}Helper{pad}({val});")
        lines.append(f"  assert.ok(res >= 0 && res <= {1000 + n * 137});")
        lines.append("});")
    for idx in range(count):
        n = (idx % 15) + 1
        pad = f"{n:02d}"
        lines.append(f"test('helper descriptor #{idx + 1:02d}', () => {{")
        lines.append(f"  const d = __{prefix}Helpers.{prefix}Describe{pad}('Item {idx}', {idx * 7});")
        lines.append(f"  assert.equal(d.id, '{prefix}-{pad}');")
        lines.append("  assert.ok(d.severity === 'normal' || d.severity === 'high');")
        lines.append("});")
    return "\n".join(lines)


def _build_python_tasks() -> List[TaskSpec]:
    tasks: List[TaskSpec] = []

    # 1. py_01_rate_limiter
    tasks.append(TaskSpec(
        task_id="py_01_rate_limiter",
        language="python",
        title="Token-bucket rate limiter burst and fractional refill bug",
        prompt=(
            "Fix the token-bucket rate limiter bugs in `rate_limiter/bucket.py` so "
            "`python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. `_refill()` truncates refilled tokens with `int(...)`, dropping fractional "
            "accumulation across rapid calls.\n"
            "2. `_refill()` clamps tokens to `self.capacity` instead of `self.burst_capacity`."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="rate_limiter/bucket.py",
        fixture_path="fixtures/request_log.json",
        files={
            "README.md": (
                "# Rate Limiter\n\n"
                "Run tests with `python3 -m unittest -v`.\n\n"
                "## Contract\n"
                "- `TokenBucket(rate, capacity, burst_capacity=None)` refills continuously in float.\n"
                "- Fractional tokens accumulate across rapid calls.\n"
                "- Available tokens are capped at `burst_capacity` (defaults to `capacity`).\n"
            ),
            "rate_limiter/__init__.py": (
                "from .bucket import TokenBucket\n"
                "from .config import BucketConfig\n"
                "from .metrics import BucketStats\n"
            ),
            "rate_limiter/config.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class BucketConfig:\n"
                "    rate: float\n"
                "    capacity: float\n"
                "    burst_capacity: float | None = None\n\n"
                "    def resolved_burst(self) -> float:\n"
                "        if self.burst_capacity is None:\n"
                "            return float(self.capacity)\n"
                "        if self.burst_capacity < self.capacity:\n"
                "            raise ValueError('burst_capacity must be >= capacity')\n"
                "        return float(self.burst_capacity)\n"
            ),
            "rate_limiter/metrics.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass\n"
                "class BucketStats:\n"
                "    allowed: int = 0\n"
                "    denied: int = 0\n"
                "    tokens_consumed: float = 0.0\n\n"
                "    def allow_ratio(self) -> float:\n"
                "        total = self.allowed + self.denied\n"
                "        return 1.0 if total == 0 else self.allowed / total\n"
            ),
            "rate_limiter/bucket.py": (
                '"""Token-bucket rate limiter with configurable burst capacity."""\n\n'
                "from .metrics import BucketStats\n\n\n"
                "class TokenBucket:\n"
                "    def __init__(self, rate: float, capacity: float, burst_capacity: float | None = None, now: float = 0.0):\n"
                "        if rate <= 0:\n"
                "            raise ValueError('rate must be positive')\n"
                "        if capacity <= 0:\n"
                "            raise ValueError('capacity must be positive')\n"
                "        self.rate = float(rate)\n"
                "        self.capacity = float(capacity)\n"
                "        self.burst_capacity = float(capacity if burst_capacity is None else burst_capacity)\n"
                "        if self.burst_capacity < self.capacity:\n"
                "            raise ValueError('burst_capacity must be >= capacity')\n"
                "        self.tokens = self.burst_capacity\n"
                "        self.last_refill = float(now)\n"
                "        self.stats = BucketStats()\n\n"
                "    def _refill(self, now: float) -> None:\n"
                "        elapsed = max(0.0, float(now) - self.last_refill)\n"
                "        if elapsed == 0.0:\n"
                "            return\n"
                "        added = int(elapsed * self.rate)\n"
                "        self.tokens = min(self.capacity, self.tokens + added)\n"
                "        self.last_refill = float(now)\n\n"
                "    def consume(self, amount: float = 1.0, now: float = 0.0) -> bool:\n"
                "        if amount < 0:\n"
                "            raise ValueError('amount must be non-negative')\n"
                "        self._refill(now)\n"
                "        if self.tokens >= amount:\n"
                "            self.tokens -= amount\n"
                "            self.stats.allowed += 1\n"
                "            self.stats.tokens_consumed += amount\n"
                "            return True\n"
                "        self.stats.denied += 1\n"
                "        return False\n\n"
                "    def available(self, now: float) -> float:\n"
                "        self._refill(now)\n"
                "        return self.tokens\n"
                + _py_helper_block("rate_limiter", "rl")
            ),
            "fixtures/request_log.json": _make_json_fixture("rate_limiter", 110),
            "tests/test_visible.py": (
                "import unittest\n"
                "from rate_limiter import TokenBucket, BucketConfig\n\n"
                "class TestTokenBucket(unittest.TestCase):\n"
                "    def test_initial_full(self):\n"
                "        b = TokenBucket(rate=2.0, capacity=5.0, now=0.0)\n"
                "        self.assertTrue(b.consume(5.0, now=0.0))\n"
                "        self.assertFalse(b.consume(1.0, now=0.0))\n\n"
                "    def test_integer_refill(self):\n"
                "        b = TokenBucket(rate=2.0, capacity=5.0, now=0.0)\n"
                "        self.assertTrue(b.consume(5.0, now=0.0))\n"
                "        self.assertTrue(b.consume(2.0, now=1.0))\n\n"
                "    def test_fractional_refill_accumulates(self):\n"
                "        b = TokenBucket(rate=2.0, capacity=5.0, now=0.0)\n"
                "        self.assertTrue(b.consume(5.0, now=0.0))\n"
                "        self.assertFalse(b.consume(1.0, now=0.25))\n"
                "        self.assertTrue(b.consume(1.0, now=0.5))\n\n"
                "    def test_burst_capacity_cap(self):\n"
                "        b = TokenBucket(rate=5.0, capacity=5.0, burst_capacity=12.0, now=0.0)\n"
                "        self.assertTrue(b.consume(12.0, now=0.0))\n"
                "        self.assertAlmostEqual(b.available(10.0), 12.0, places=6)\n\n"
                "    def test_config_validation(self):\n"
                "        cfg = BucketConfig(rate=1.0, capacity=4.0, burst_capacity=8.0)\n"
                "        self.assertEqual(cfg.resolved_burst(), 8.0)\n\n"
                + _py_passing_helper_tests("rate_limiter.bucket", "rl")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\n"
                "from rate_limiter import TokenBucket\n\n"
                "class TestTokenBucketHidden(unittest.TestCase):\n"
                "    def test_many_tiny_refills(self):\n"
                "        b = TokenBucket(rate=1.0, capacity=5.0, now=0.0)\n"
                "        self.assertTrue(b.consume(5.0, now=0.0))\n"
                "        for i in range(1, 10):\n"
                "            self.assertFalse(b.consume(1.0, now=i * 0.1))\n"
                "        self.assertTrue(b.consume(1.0, now=1.0))\n\n"
                "    def test_burst_preserved_after_drain(self):\n"
                "        b = TokenBucket(rate=4.0, capacity=3.0, burst_capacity=10.0, now=0.0)\n"
                "        self.assertTrue(b.consume(10.0, now=0.0))\n"
                "        self.assertAlmostEqual(b.available(5.0), 10.0, places=6)\n"
                "        self.assertTrue(b.consume(9.5, now=5.0))\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "rate_limiter/bucket.py": [
                (
                    "        added = int(elapsed * self.rate)\n"
                    "        self.tokens = min(self.capacity, self.tokens + added)\n",
                    "        added = elapsed * self.rate\n"
                    "        self.tokens = min(self.burst_capacity, self.tokens + added)\n",
                )
            ]
        },
    ))

    # 2. py_02_cron_parser
    tasks.append(TaskSpec(
        task_id="py_02_cron_parser",
        language="python",
        title="5-field cron step/range wrap-around and Sunday normalization bug",
        prompt=(
            "Fix the bugs in `cron/parser.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Wrap-around ranges like `50-10/10` (where `start > end`) raise ValueError instead "
            "of wrapping around the field maximum to minimum.\n"
            "2. In the day-of-week field (`is_dow=True`), value `7` must normalize to `0` (Sunday)."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="cron/parser.py",
        fixture_path="fixtures/schedules.json",
        files={
            "README.md": (
                "# Cron Parser\n\n"
                "Run tests with `python3 -m unittest -v`.\n\n"
                "Supports wrap-around ranges (`start > end`) and Sunday=`7` -> `0` normalization.\n"
            ),
            "cron/__init__.py": "from .parser import expand_field, parse_expression\n",
            "cron/fields.py": (
                "FIELD_BOUNDS = {\n"
                "    'minute': (0, 59),\n"
                "    'hour': (0, 23),\n"
                "    'dom': (1, 31),\n"
                "    'month': (1, 12),\n"
                "    'dow': (0, 6),\n"
                "}\n"
            ),
            "cron/formatter.py": (
                "def format_values(values: list[int]) -> str:\n"
                "    return ','.join(str(v) for v in sorted(set(values)))\n"
            ),
            "cron/parser.py": (
                '"""5-field cron expression parser."""\n\n'
                "from .fields import FIELD_BOUNDS\n\n\n"
                "def expand_field(expr: str, minimum: int, maximum: int, is_dow: bool = False) -> list[int]:\n"
                "    values: set[int] = set()\n"
                "    for raw_part in expr.split(','):\n"
                "        part = raw_part.strip()\n"
                "        if not part:\n"
                "            raise ValueError('empty cron field')\n"
                "        step = 1\n"
                "        if '/' in part:\n"
                "            part, step_str = part.split('/', 1)\n"
                "            step = int(step_str)\n"
                "            if step <= 0:\n"
                "                raise ValueError('step must be positive')\n"
                "        if part == '*':\n"
                "            seq = list(range(minimum, maximum + 1))\n"
                "        elif '-' in part:\n"
                "            s_str, e_str = part.split('-', 1)\n"
                "            start = int(s_str)\n"
                "            end = int(e_str)\n"
                "            if start > end:\n"
                "                raise ValueError('invalid range')\n"
                "            seq = list(range(start, end + 1))\n"
                "        else:\n"
                "            val = int(part)\n"
                "            if val < minimum or val > maximum:\n"
                "                raise ValueError(f'value {val} out of bounds')\n"
                "            seq = [val]\n"
                "        for idx in range(0, len(seq), step):\n"
                "            values.add(seq[idx])\n"
                "    return sorted(values)\n\n\n"
                "def parse_expression(expr: str) -> dict[str, list[int]]:\n"
                "    parts = expr.strip().split()\n"
                "    if len(parts) != 5:\n"
                "        raise ValueError('cron expression must have 5 fields')\n"
                "    names = ['minute', 'hour', 'dom', 'month', 'dow']\n"
                "    out: dict[str, list[int]] = {}\n"
                "    for name, raw in zip(names, parts):\n"
                "        lo, hi = FIELD_BOUNDS[name]\n"
                "        out[name] = expand_field(raw, lo, hi, is_dow=(name == 'dow'))\n"
                "    return out\n"
                + _py_helper_block("cron_parser", "cr")
            ),
            "fixtures/schedules.json": _make_json_fixture("schedules", 110),
            "tests/test_visible.py": (
                "import unittest\n"
                "from cron import expand_field, parse_expression\n\n"
                "class TestCronParser(unittest.TestCase):\n"
                "    def test_wildcard_step(self):\n"
                "        self.assertEqual(expand_field('*/15', 0, 59), [0, 15, 30, 45])\n\n"
                "    def test_simple_range(self):\n"
                "        self.assertEqual(expand_field('1-5', 0, 6, is_dow=True), [1, 2, 3, 4, 5])\n\n"
                "    def test_wrap_around_range_step(self):\n"
                "        self.assertEqual(expand_field('50-10/10', 0, 59), [0, 10, 50])\n\n"
                "    def test_dow_sunday_seven(self):\n"
                "        self.assertEqual(expand_field('7', 0, 6, is_dow=True), [0])\n"
                "        self.assertEqual(expand_field('5-7', 0, 6, is_dow=True), [0, 5, 6])\n\n"
                "    def test_parse_expression(self):\n"
                "        res = parse_expression('0 9 * * 1-5')\n"
                "        self.assertEqual(res['hour'], [9])\n\n"
                + _py_passing_helper_tests("cron.parser", "cr")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\n"
                "from cron import expand_field, parse_expression\n\n"
                "class TestCronHidden(unittest.TestCase):\n"
                "    def test_hour_wrap(self):\n"
                "        self.assertEqual(expand_field('22-2/2', 0, 23), [0, 2, 22])\n\n"
                "    def test_dow_wrap_with_seven(self):\n"
                "        res = parse_expression('0 0 * * 6-7')\n"
                "        self.assertEqual(res['dow'], [0, 6])\n"
                "        self.assertEqual(expand_field('7/1', 0, 6, is_dow=True), [0])\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "cron/parser.py": [
                (
                    "            start = int(s_str)\n"
                    "            end = int(e_str)\n"
                    "            if start > end:\n"
                    "                raise ValueError('invalid range')\n"
                    "            seq = list(range(start, end + 1))\n"
                    "        else:\n"
                    "            val = int(part)\n"
                    "            if val < minimum or val > maximum:\n"
                    "                raise ValueError(f'value {val} out of bounds')\n"
                    "            seq = [val]\n"
                    "        for idx in range(0, len(seq), step):\n"
                    "            values.add(seq[idx])\n",
                    "            start = int(s_str)\n"
                    "            end = int(e_str)\n"
                    "            if is_dow and end == 7:\n"
                    "                seq = list(range(start, 7)) + [0] if start <= 6 else [0]\n"
                    "            elif start > end:\n"
                    "                if is_dow and start == 7:\n"
                    "                    start = 0\n"
                    "                if start > end:\n"
                    "                    seq = list(range(start, maximum + 1)) + list(range(minimum, end + 1))\n"
                    "                else:\n"
                    "                    seq = list(range(start, end + 1))\n"
                    "            else:\n"
                    "                seq = list(range(start, end + 1))\n"
                    "        else:\n"
                    "            val = int(part)\n"
                    "            if is_dow and val == 7:\n"
                    "                val = 0\n"
                    "            if val < minimum or val > maximum:\n"
                    "                raise ValueError(f'value {val} out of bounds')\n"
                    "            seq = [val]\n"
                    "        for idx in range(0, len(seq), step):\n"
                    "            v = seq[idx]\n"
                    "            if is_dow and v == 7:\n"
                    "                v = 0\n"
                    "            values.add(v)\n",
                )
            ]
        },
    ))

    # 3. py_03_lru_ttl_cache
    tasks.append(TaskSpec(
        task_id="py_03_lru_ttl_cache",
        language="python",
        title="LRU cache with TTL expiry boundary and eviction ordering bug",
        prompt=(
            "Fix the bugs in `cache/lru.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Entries must be considered expired when `now >= entry.expires_at` (currently uses `>`).\n"
            "2. `get()` must mark accessed keys as most-recently-used via `move_to_end(key)`.\n"
            "3. `set()` on an existing key must move it to most-recently-used."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="cache/lru.py",
        fixture_path="fixtures/cache_dump.json",
        files={
            "README.md": "# LRU + TTL Cache\n\nRun `python3 -m unittest -v`.\n",
            "cache/__init__.py": "from .lru import LruTtlCache\n",
            "cache/entry.py": (
                "from dataclasses import dataclass\nfrom typing import Any\n\n"
                "@dataclass\nclass CacheEntry:\n"
                "    value: Any\n"
                "    expires_at: float | None\n"
            ),
            "cache/stats.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass\nclass CacheStats:\n"
                "    hits: int = 0\n    misses: int = 0\n    evictions: int = 0\n    expirations: int = 0\n"
            ),
            "cache/lru.py": (
                '"""OrderedDict-backed LRU cache with optional per-entry TTL."""\n\n'
                "from collections import OrderedDict\n"
                "from typing import Any\n"
                "from .entry import CacheEntry\n"
                "from .stats import CacheStats\n\n\n"
                "class LruTtlCache:\n"
                "    def __init__(self, capacity: int):\n"
                "        if capacity <= 0:\n"
                "            raise ValueError('capacity must be positive')\n"
                "        self.capacity = capacity\n"
                "        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()\n"
                "        self.stats = CacheStats()\n\n"
                "    def _is_expired(self, entry: CacheEntry, now: float) -> bool:\n"
                "        return entry.expires_at is not None and now > entry.expires_at\n\n"
                "    def get(self, key: str, now: float = 0.0, default: Any = None) -> Any:\n"
                "        entry = self._entries.get(key)\n"
                "        if entry is None:\n"
                "            self.stats.misses += 1\n"
                "            return default\n"
                "        if self._is_expired(entry, now):\n"
                "            del self._entries[key]\n"
                "            self.stats.expirations += 1\n"
                "            self.stats.misses += 1\n"
                "            return default\n"
                "        self.stats.hits += 1\n"
                "        return entry.value\n\n"
                "    def set(self, key: str, value: Any, ttl: float | None = None, now: float = 0.0) -> None:\n"
                "        expires_at = None if ttl is None else float(now) + float(ttl)\n"
                "        if key in self._entries:\n"
                "            self._entries[key] = CacheEntry(value=value, expires_at=expires_at)\n"
                "            return\n"
                "        while len(self._entries) >= self.capacity:\n"
                "            self._entries.popitem(last=False)\n"
                "            self.stats.evictions += 1\n"
                "        self._entries[key] = CacheEntry(value=value, expires_at=expires_at)\n\n"
                "    def __len__(self) -> int:\n"
                "        return len(self._entries)\n"
                + _py_helper_block("lru_cache", "lc")
            ),
            "fixtures/cache_dump.json": _make_json_fixture("cache_dump", 110),
            "tests/test_visible.py": (
                "import unittest\nfrom cache import LruTtlCache\n\n"
                "class TestLruTtlCache(unittest.TestCase):\n"
                "    def test_basic_set_get(self):\n"
                "        c = LruTtlCache(2)\n"
                "        c.set('a', 1)\n"
                "        self.assertEqual(c.get('a'), 1)\n\n"
                "    def test_exact_ttl_expiry_boundary(self):\n"
                "        c = LruTtlCache(2)\n"
                "        c.set('a', 1, ttl=5.0, now=10.0)\n"
                "        self.assertEqual(c.get('a', now=14.9), 1)\n"
                "        self.assertIsNone(c.get('a', now=15.0))\n\n"
                "    def test_get_refreshes_lru_order(self):\n"
                "        c = LruTtlCache(2)\n"
                "        c.set('a', 1)\n"
                "        c.set('b', 2)\n"
                "        self.assertEqual(c.get('a'), 1)\n"
                "        c.set('c', 3)\n"
                "        self.assertEqual(c.get('a'), 1)\n"
                "        self.assertIsNone(c.get('b'))\n\n"
                "    def test_set_existing_refreshes_lru_order(self):\n"
                "        c = LruTtlCache(2)\n"
                "        c.set('a', 1)\n"
                "        c.set('b', 2)\n"
                "        c.set('a', 10)\n"
                "        c.set('c', 3)\n"
                "        self.assertEqual(c.get('a'), 10)\n"
                "        self.assertIsNone(c.get('b'))\n\n"
                + _py_passing_helper_tests("cache.lru", "lc")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom cache import LruTtlCache\n\n"
                "class TestLruHidden(unittest.TestCase):\n"
                "    def test_ttl_zero_expires_immediately(self):\n"
                "        c = LruTtlCache(3)\n"
                "        c.set('k', 'v', ttl=0.0, now=1.0)\n"
                "        self.assertIsNone(c.get('k', now=1.0))\n"
                "        self.assertEqual(c.stats.expirations, 1)\n\n"
                "    def test_eviction_sequence(self):\n"
                "        c = LruTtlCache(3)\n"
                "        for k in ('a', 'b', 'c'):\n"
                "            c.set(k, k)\n"
                "        c.get('a'); c.get('b'); c.set('a', 'A')\n"
                "        c.set('d', 'D')\n"
                "        self.assertIsNone(c.get('c'))\n"
                "        self.assertEqual(c.get('a'), 'A')\n"
                "        self.assertEqual(c.get('b'), 'b')\n"
                "        self.assertEqual(c.get('d'), 'D')\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "cache/lru.py": [
                (
                    "        return entry.expires_at is not None and now > entry.expires_at\n",
                    "        return entry.expires_at is not None and now >= entry.expires_at\n",
                ),
                (
                    "        self.stats.hits += 1\n"
                    "        return entry.value\n",
                    "        self._entries.move_to_end(key)\n"
                    "        self.stats.hits += 1\n"
                    "        return entry.value\n",
                ),
                (
                    "        if key in self._entries:\n"
                    "            self._entries[key] = CacheEntry(value=value, expires_at=expires_at)\n"
                    "            return\n",
                    "        if key in self._entries:\n"
                    "            self._entries[key] = CacheEntry(value=value, expires_at=expires_at)\n"
                    "            self._entries.move_to_end(key)\n"
                    "            return\n",
                ),
            ]
        },
    ))

    # 4. py_04_csv_dialect
    tasks.append(TaskSpec(
        task_id="py_04_csv_dialect",
        language="python",
        title="Streaming RFC-4180 CSV escaped-quote and multiline field bug",
        prompt=(
            "Fix `parse_csv` in `csvkit/parser.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Doubled quotes (`\"\"`) inside quoted fields must decode to a literal `\"` instead of closing the field.\n"
            "2. Newlines inside quoted fields must remain part of the field value instead of splitting rows."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="csvkit/parser.py",
        fixture_path="fixtures/large_orders.csv",
        files={
            "README.md": "# CSV Dialect Parser\n\nRun `python3 -m unittest -v`.\n",
            "csvkit/__init__.py": "from .parser import parse_csv\nfrom .dialect import Dialect\n",
            "csvkit/dialect.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\nclass Dialect:\n"
                "    delimiter: str = ','\n    quotechar: str = '\"'\n"
            ),
            "csvkit/writers.py": (
                "def format_row(fields: list[str], delimiter: str = ',') -> str:\n"
                "    out = []\n"
                "    for f in fields:\n"
                "        if delimiter in f or '\"' in f or '\\n' in f:\n"
                "            out.append('\"' + f.replace('\"', '\"\"') + '\"')\n"
                "        else:\n"
                "            out.append(f)\n"
                "    return delimiter.join(out)\n"
            ),
            "csvkit/parser.py": (
                '"""Minimal RFC-4180 CSV parser."""\n\n'
                "from .dialect import Dialect\n\n\n"
                "def parse_csv(text: str, dialect: Dialect | None = None) -> list[list[str]]:\n"
                "    d = dialect or Dialect()\n"
                "    rows: list[list[str]] = []\n"
                "    for line in text.splitlines():\n"
                "        row: list[str] = []\n"
                "        field: list[str] = []\n"
                "        in_quotes = False\n"
                "        for ch in line:\n"
                "            if in_quotes:\n"
                "                if ch == d.quotechar:\n"
                "                    in_quotes = False\n"
                "                else:\n"
                "                    field.append(ch)\n"
                "            else:\n"
                "                if ch == d.quotechar:\n"
                "                    in_quotes = True\n"
                "                elif ch == d.delimiter:\n"
                "                    row.append(''.join(field))\n"
                "                    field = []\n"
                "                else:\n"
                "                    field.append(ch)\n"
                "        row.append(''.join(field))\n"
                "        rows.append(row)\n"
                "    return rows\n"
                + _py_helper_block("csv_dialect", "cv")
            ),
            "fixtures/large_orders.csv": _make_csv_fixture("large_orders", 260),
            "tests/test_visible.py": (
                "import unittest\nfrom csvkit import parse_csv\n\n"
                "class TestCsvDialect(unittest.TestCase):\n"
                "    def test_simple_rows(self):\n"
                "        self.assertEqual(parse_csv('a,b,c\\n1,2,3\\n'), [['a', 'b', 'c'], ['1', '2', '3']])\n\n"
                "    def test_quoted_comma(self):\n"
                "        self.assertEqual(parse_csv('\"a,b\",c\\n'), [['a,b', 'c']])\n\n"
                "    def test_escaped_double_quote(self):\n"
                "        self.assertEqual(parse_csv('\"he said \"\"hi\"\"\",ok\\n'), [['he said \"hi\"', 'ok']])\n\n"
                "    def test_multiline_quoted_field(self):\n"
                "        data = 'id,note\\n1,\"line1\\nline2\"\\n2,done\\n'\n"
                "        self.assertEqual(parse_csv(data), [['id', 'note'], ['1', 'line1\\nline2'], ['2', 'done']])\n\n"
                + _py_passing_helper_tests("csvkit.parser", "cv")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom csvkit import parse_csv\n\n"
                "class TestCsvHidden(unittest.TestCase):\n"
                "    def test_crlf_and_multiline_and_quotes(self):\n"
                "        raw = 'a,b\\r\\n\"x\"\"\\ny\",z\\r\\n'\n"
                "        self.assertEqual(parse_csv(raw), [['a', 'b'], ['x\"\\ny', 'z']])\n\n"
                "    def test_only_escaped_quote_field(self):\n"
                "        self.assertEqual(parse_csv('\"\"\"\"\\n'), [['\"']])\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "csvkit/parser.py": [
                (
                    "def parse_csv(text: str, dialect: Dialect | None = None) -> list[list[str]]:\n"
                    "    d = dialect or Dialect()\n"
                    "    rows: list[list[str]] = []\n"
                    "    for line in text.splitlines():\n"
                    "        row: list[str] = []\n"
                    "        field: list[str] = []\n"
                    "        in_quotes = False\n"
                    "        for ch in line:\n"
                    "            if in_quotes:\n"
                    "                if ch == d.quotechar:\n"
                    "                    in_quotes = False\n"
                    "                else:\n"
                    "                    field.append(ch)\n"
                    "            else:\n"
                    "                if ch == d.quotechar:\n"
                    "                    in_quotes = True\n"
                    "                elif ch == d.delimiter:\n"
                    "                    row.append(''.join(field))\n"
                    "                    field = []\n"
                    "                else:\n"
                    "                    field.append(ch)\n"
                    "        row.append(''.join(field))\n"
                    "        rows.append(row)\n"
                    "    return rows\n",
                    "def parse_csv(text: str, dialect: Dialect | None = None) -> list[list[str]]:\n"
                    "    d = dialect or Dialect()\n"
                    "    rows: list[list[str]] = []\n"
                    "    row: list[str] = []\n"
                    "    field: list[str] = []\n"
                    "    in_quotes = False\n"
                    "    i = 0\n"
                    "    n = len(text)\n"
                    "    while i < n:\n"
                    "        ch = text[i]\n"
                    "        if in_quotes:\n"
                    "            if ch == d.quotechar:\n"
                    "                if i + 1 < n and text[i + 1] == d.quotechar:\n"
                    "                    field.append(d.quotechar)\n"
                    "                    i += 2\n"
                    "                    continue\n"
                    "                in_quotes = False\n"
                    "            else:\n"
                    "                field.append(ch)\n"
                    "        else:\n"
                    "            if ch == d.quotechar:\n"
                    "                in_quotes = True\n"
                    "            elif ch == d.delimiter:\n"
                    "                row.append(''.join(field))\n"
                    "                field = []\n"
                    "            elif ch == '\\r' or ch == '\\n':\n"
                    "                if ch == '\\r' and i + 1 < n and text[i + 1] == '\\n':\n"
                    "                    i += 1\n"
                    "                row.append(''.join(field))\n"
                    "                rows.append(row)\n"
                    "                row = []\n"
                    "                field = []\n"
                    "            else:\n"
                    "                field.append(ch)\n"
                    "        i += 1\n"
                    "    if field or row:\n"
                    "        row.append(''.join(field))\n"
                    "        rows.append(row)\n"
                    "    return rows\n",
                )
            ]
        },
    ))

    # 5. py_05_semver_ranges
    tasks.append(TaskSpec(
        task_id="py_05_semver_ranges",
        language="python",
        title="SemVer caret/tilde upper-bound and prerelease matching bug",
        prompt=(
            "Fix `satisfies_range` in `semver/matcher.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Caret `^0.y.z` must have upper bound `<0.(y+1).0` and `^0.0.z` must have `<0.0.(z+1)`.\n"
            "2. Tilde `~x.y.z` must have upper bound `<x.(y+1).0` (not `<(x+1).0.0`).\n"
            "3. A prerelease version (e.g. `1.2.4-alpha.1`) must NOT match a range unless a comparator in the range shares the same `(major, minor, patch)` tuple and also has a prerelease tag."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="semver/matcher.py",
        fixture_path="fixtures/registry_versions.json",
        files={
            "README.md": "# SemVer Range Matcher\n\nRun `python3 -m unittest -v`.\n",
            "semver/__init__.py": "from .version import Version\nfrom .matcher import satisfies_range\n",
            "semver/errors.py": "class SemVerError(ValueError):\n    pass\n",
            "semver/version.py": (
                "import re\nfrom dataclasses import dataclass\nfrom .errors import SemVerError\n\n"
                "_RE = re.compile(r'^(\\d+)\\.(\\d+)\\.(\\d+)(?:-([0-9A-Za-z.-]+))?$')\n\n"
                "@dataclass(frozen=True)\nclass Version:\n"
                "    major: int\n    minor: int\n    patch: int\n    prerelease: str = ''\n\n"
                "    @classmethod\n"
                "    def parse(cls, text: str) -> 'Version':\n"
                "        m = _RE.match(text.strip())\n"
                "        if not m:\n"
                "            raise SemVerError(f'invalid version: {text}')\n"
                "        return cls(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or '')\n\n"
                "    def tuple(self) -> tuple[int, int, int]:\n"
                "        return (self.major, self.minor, self.patch)\n\n"
                "    def cmp(self, other: 'Version') -> int:\n"
                "        if self.tuple() != other.tuple():\n"
                "            return -1 if self.tuple() < other.tuple() else 1\n"
                "        if self.prerelease == other.prerelease:\n"
                "            return 0\n"
                "        if not self.prerelease:\n"
                "            return 1\n"
                "        if not other.prerelease:\n"
                "            return -1\n"
                "        return -1 if self.prerelease < other.prerelease else 1\n"
            ),
            "semver/matcher.py": (
                '"""SemVer range comparator matcher."""\n\n'
                "from .version import Version\n\n\n"
                "def satisfies_range(version_str: str, range_str: str) -> bool:\n"
                "    v = Version.parse(version_str)\n"
                "    r = range_str.strip()\n"
                "    if r.startswith('^'):\n"
                "        base = Version.parse(r[1:])\n"
                "        upper = Version(base.major + 1, 0, 0)\n"
                "        return v.cmp(base) >= 0 and v.cmp(upper) < 0\n"
                "    if r.startswith('~'):\n"
                "        base = Version.parse(r[1:])\n"
                "        upper = Version(base.major + 1, 0, 0)\n"
                "        return v.cmp(base) >= 0 and v.cmp(upper) < 0\n"
                "    if r.startswith('>='):\n"
                "        base = Version.parse(r[2:])\n"
                "        return v.cmp(base) >= 0\n"
                "    if r.startswith('<'):\n"
                "        base = Version.parse(r[1:])\n"
                "        return v.cmp(base) < 0\n"
                "    base = Version.parse(r)\n"
                "    return v.cmp(base) == 0\n"
                + _py_helper_block("semver_ranges", "sv")
            ),
            "fixtures/registry_versions.json": _make_json_fixture("registry_versions", 110),
            "tests/test_visible.py": (
                "import unittest\nfrom semver import satisfies_range\n\n"
                "class TestSemVerRanges(unittest.TestCase):\n"
                "    def test_caret_major(self):\n"
                "        self.assertTrue(satisfies_range('1.5.0', '^1.2.3'))\n"
                "        self.assertFalse(satisfies_range('2.0.0', '^1.2.3'))\n\n"
                "    def test_caret_zero_minor_and_patch(self):\n"
                "        self.assertTrue(satisfies_range('0.2.9', '^0.2.3'))\n"
                "        self.assertFalse(satisfies_range('0.3.0', '^0.2.3'))\n"
                "        self.assertFalse(satisfies_range('0.0.4', '^0.0.3'))\n\n"
                "    def test_tilde_range(self):\n"
                "        self.assertTrue(satisfies_range('1.2.9', '~1.2.3'))\n"
                "        self.assertFalse(satisfies_range('1.3.0', '~1.2.3'))\n\n"
                "    def test_prerelease_excluded(self):\n"
                "        self.assertFalse(satisfies_range('1.2.4-alpha.1', '^1.2.3'))\n"
                "        self.assertTrue(satisfies_range('1.2.3-alpha.2', '^1.2.3-alpha.1'))\n\n"
                + _py_passing_helper_tests("semver.matcher", "sv")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom semver import satisfies_range\n\n"
                "class TestSemVerHidden(unittest.TestCase):\n"
                "    def test_zero_zero_caret(self):\n"
                "        self.assertTrue(satisfies_range('0.0.3', '^0.0.3'))\n"
                "        self.assertFalse(satisfies_range('0.0.4', '^0.0.3'))\n\n"
                "    def test_prerelease_on_tilde(self):\n"
                "        self.assertFalse(satisfies_range('1.2.5-beta.1', '~1.2.3'))\n"
                "        self.assertTrue(satisfies_range('1.2.3-beta.1', '~1.2.3-alpha.1'))\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "semver/matcher.py": [
                (
                    "    if r.startswith('^'):\n"
                    "        base = Version.parse(r[1:])\n"
                    "        upper = Version(base.major + 1, 0, 0)\n"
                    "        return v.cmp(base) >= 0 and v.cmp(upper) < 0\n"
                    "    if r.startswith('~'):\n"
                    "        base = Version.parse(r[1:])\n"
                    "        upper = Version(base.major + 1, 0, 0)\n"
                    "        return v.cmp(base) >= 0 and v.cmp(upper) < 0\n",
                    "    if r.startswith('^'):\n"
                    "        base = Version.parse(r[1:])\n"
                    "        if v.prerelease and (not base.prerelease or v.tuple() != base.tuple()):\n"
                    "            return False\n"
                    "        if base.major > 0:\n"
                    "            upper = Version(base.major + 1, 0, 0)\n"
                    "        elif base.minor > 0:\n"
                    "            upper = Version(0, base.minor + 1, 0)\n"
                    "        else:\n"
                    "            upper = Version(0, 0, base.patch + 1)\n"
                    "        return v.cmp(base) >= 0 and v.cmp(upper) < 0\n"
                    "    if r.startswith('~'):\n"
                    "        base = Version.parse(r[1:])\n"
                    "        if v.prerelease and (not base.prerelease or v.tuple() != base.tuple()):\n"
                    "            return False\n"
                    "        upper = Version(base.major, base.minor + 1, 0)\n"
                    "        return v.cmp(base) >= 0 and v.cmp(upper) < 0\n",
                )
            ]
        },
    ))

    # 6. py_06_json_patch
    tasks.append(TaskSpec(
        task_id="py_06_json_patch",
        language="python",
        title="RFC 6902 JSON Patch pointer escaping, move cycle, and deep copy bug",
        prompt=(
            "Fix the bugs in `jpatch/pointer.py` and `jpatch/apply.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. `unescape_token` unescapes `~0` before `~1`, turning `~01` into `/` instead of `~1`.\n"
            "2. `move` must raise `PatchError` when moving a path into its own descendant.\n"
            "3. `copy` must deep-copy the value so mutating the copy does not mutate the source."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="jpatch/apply.py",
        fixture_path="fixtures/large_document.json",
        files={
            "README.md": "# RFC 6902 JSON Patch\n\nRun `python3 -m unittest -v`.\n",
            "jpatch/__init__.py": "from .apply import apply_patch\nfrom .errors import PatchError\nfrom .pointer import unescape_token\n",
            "jpatch/errors.py": "class PatchError(ValueError):\n    pass\n",
            "jpatch/pointer.py": (
                "from .errors import PatchError\n\n"
                "def unescape_token(token: str) -> str:\n"
                "    return token.replace('~0', '~').replace('~1', '/')\n\n"
                "def split_pointer(pointer: str) -> list[str]:\n"
                "    if pointer == '':\n"
                "        return []\n"
                "    if not pointer.startswith('/'):\n"
                "        raise PatchError(f'pointer must start with /: {pointer}')\n"
                "    return [unescape_token(p) for p in pointer[1:].split('/')]\n"
            ),
            "jpatch/apply.py": (
                '"""RFC 6902 JSON Patch applier."""\n\n'
                "import copy\n"
                "from typing import Any\n"
                "from .errors import PatchError\n"
                "from .pointer import split_pointer\n\n\n"
                "def _resolve_parent(doc: Any, tokens: list[str]) -> tuple[Any, str]:\n"
                "    if not tokens:\n"
                "        raise PatchError('empty pointer has no parent')\n"
                "    cur = doc\n"
                "    for tok in tokens[:-1]:\n"
                "        if isinstance(cur, list):\n"
                "            cur = cur[int(tok)]\n"
                "        elif isinstance(cur, dict) and tok in cur:\n"
                "            cur = cur[tok]\n"
                "        else:\n"
                "            raise PatchError(f'missing parent token: {tok}')\n"
                "    return cur, tokens[-1]\n\n\n"
                "def _get(doc: Any, pointer: str) -> Any:\n"
                "    cur = doc\n"
                "    for tok in split_pointer(pointer):\n"
                "        cur = cur[int(tok)] if isinstance(cur, list) else cur[tok]\n"
                "    return cur\n\n\n"
                "def _add(doc: Any, pointer: str, value: Any) -> Any:\n"
                "    tokens = split_pointer(pointer)\n"
                "    if not tokens:\n"
                "        return value\n"
                "    parent, key = _resolve_parent(doc, tokens)\n"
                "    if isinstance(parent, list):\n"
                "        if key == '-':\n"
                "            parent.append(value)\n"
                "        else:\n"
                "            parent.insert(int(key), value)\n"
                "    else:\n"
                "        parent[key] = value\n"
                "    return doc\n\n\n"
                "def _remove(doc: Any, pointer: str) -> Any:\n"
                "    parent, key = _resolve_parent(doc, split_pointer(pointer))\n"
                "    if isinstance(parent, list):\n"
                "        return parent.pop(int(key))\n"
                "    if key not in parent:\n"
                "        raise PatchError(f'missing key: {key}')\n"
                "    return parent.pop(key)\n\n\n"
                "def apply_patch(document: Any, ops: list[dict[str, Any]]) -> Any:\n"
                "    doc = copy.deepcopy(document)\n"
                "    for op in ops:\n"
                "        kind = op['op']\n"
                "        path = op['path']\n"
                "        if kind == 'add':\n"
                "            doc = _add(doc, path, copy.deepcopy(op['value']))\n"
                "        elif kind == 'remove':\n"
                "            _remove(doc, path)\n"
                "        elif kind == 'replace':\n"
                "            _remove(doc, path)\n"
                "            doc = _add(doc, path, copy.deepcopy(op['value']))\n"
                "        elif kind == 'test':\n"
                "            if _get(doc, path) != op['value']:\n"
                "                raise PatchError(f'test failed at {path}')\n"
                "        elif kind == 'copy':\n"
                "            val = _get(doc, op['from'])\n"
                "            doc = _add(doc, path, val)\n"
                "        elif kind == 'move':\n"
                "            src = op['from']\n"
                "            val = _remove(doc, src)\n"
                "            doc = _add(doc, path, val)\n"
                "        else:\n"
                "            raise PatchError(f'unsupported op: {kind}')\n"
                "    return doc\n"
                + _py_helper_block("json_patch", "jp")
            ),
            "fixtures/large_document.json": _make_json_fixture("large_document", 125),
            "tests/test_visible.py": (
                "import unittest\nfrom jpatch import apply_patch, PatchError, unescape_token\n\n"
                "class TestJsonPatch(unittest.TestCase):\n"
                "    def test_add_replace_test(self):\n"
                "        doc = {'a': 1}\n"
                "        res = apply_patch(doc, [{'op': 'add', 'path': '/b', 'value': 2}, {'op': 'test', 'path': '/a', 'value': 1}])\n"
                "        self.assertEqual(res, {'a': 1, 'b': 2})\n\n"
                "    def test_pointer_unescape_order(self):\n"
                "        self.assertEqual(unescape_token('~01'), '~1')\n"
                "        res = apply_patch({'~1': 1}, [{'op': 'replace', 'path': '/~01', 'value': 9}])\n"
                "        self.assertEqual(res, {'~1': 9})\n\n"
                "    def test_move_into_self_rejected(self):\n"
                "        with self.assertRaises(PatchError):\n"
                "            apply_patch({'a': {'b': 1}}, [{'op': 'move', 'from': '/a', 'path': '/a/c'}])\n\n"
                "    def test_copy_is_deep(self):\n"
                "        res = apply_patch({'a': {'nested': [1]}}, [{'op': 'copy', 'from': '/a', 'path': '/b'}, {'op': 'add', 'path': '/b/nested/-', 'value': 2}])\n"
                "        self.assertEqual(res['a']['nested'], [1])\n"
                "        self.assertEqual(res['b']['nested'], [1, 2])\n\n"
                + _py_passing_helper_tests("jpatch.apply", "jp")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom jpatch import apply_patch, PatchError, unescape_token\n\n"
                "class TestJsonPatchHidden(unittest.TestCase):\n"
                "    def test_unescape_slash_and_tilde(self):\n"
                "        self.assertEqual(unescape_token('a~1b~0c~01d'), 'a/b~c~1d')\n\n"
                "    def test_move_prefix_sibling_allowed(self):\n"
                "        res = apply_patch({'a': 1, 'ab': 2}, [{'op': 'move', 'from': '/a', 'path': '/ab'}])\n"
                "        self.assertEqual(res, {'ab': 1})\n\n"
                "    def test_move_deep_descendant_rejected(self):\n"
                "        with self.assertRaises(PatchError):\n"
                "            apply_patch({'x': {'y': {'z': 1}}}, [{'op': 'move', 'from': '/x', 'path': '/x/y/w'}])\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "jpatch/pointer.py": [
                (
                    "    return token.replace('~0', '~').replace('~1', '/')\n",
                    "    return token.replace('~1', '/').replace('~0', '~')\n",
                )
            ],
            "jpatch/apply.py": [
                (
                    "        elif kind == 'copy':\n"
                    "            val = _get(doc, op['from'])\n"
                    "            doc = _add(doc, path, val)\n"
                    "        elif kind == 'move':\n"
                    "            src = op['from']\n"
                    "            val = _remove(doc, src)\n"
                    "            doc = _add(doc, path, val)\n",
                    "        elif kind == 'copy':\n"
                    "            val = copy.deepcopy(_get(doc, op['from']))\n"
                    "            doc = _add(doc, path, val)\n"
                    "        elif kind == 'move':\n"
                    "            src = op['from']\n"
                    "            src_toks = split_pointer(src)\n"
                    "            dst_toks = split_pointer(path)\n"
                    "            if len(dst_toks) > len(src_toks) and dst_toks[:len(src_toks)] == src_toks:\n"
                    "                raise PatchError(f'cannot move {src} into its own child {path}')\n"
                    "            val = _remove(doc, src)\n"
                    "            doc = _add(doc, path, val)\n",
                )
            ],
        },
    ))

    # 7. py_07_dag_scheduler
    tasks.append(TaskSpec(
        task_id="py_07_dag_scheduler",
        language="python",
        title="Topological sort cycle detection and priority tie-breaking bug",
        prompt=(
            "Fix `topo_sort` in `dag/scheduler.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Ready tasks must be dequeued in `(priority, task_id)` order (lowest priority number first, then alphabetical `task_id`).\n"
            "2. Cycles must raise `CycleError` instead of returning a partial list."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="dag/scheduler.py",
        fixture_path="fixtures/pipeline_graph.json",
        files={
            "README.md": "# DAG Scheduler\n\nRun `python3 -m unittest -v`.\n",
            "dag/__init__.py": "from .scheduler import topo_sort\nfrom .errors import CycleError\n",
            "dag/errors.py": "class CycleError(ValueError):\n    pass\n",
            "dag/graph.py": (
                "def build_indegree(nodes: dict[str, list[str]]) -> dict[str, int]:\n"
                "    indeg = {k: 0 for k in nodes}\n"
                "    for u, deps in nodes.items():\n"
                "        for d in deps:\n"
                "            indeg.setdefault(d, 0)\n"
                "            indeg[u] = indeg.get(u, 0) + 1\n"
                "    return indeg\n"
            ),
            "dag/scheduler.py": (
                '"""Priority-aware topological DAG scheduler."""\n\n'
                "import heapq\n"
                "from collections import deque\n"
                "from .errors import CycleError\n"
                "from .graph import build_indegree\n\n\n"
                "def topo_sort(deps: dict[str, list[str]], priorities: dict[str, int] | None = None) -> list[str]:\n"
                "    prio = priorities or {}\n"
                "    indeg = build_indegree(deps)\n"
                "    children: dict[str, list[str]] = {n: [] for n in indeg}\n"
                "    for node, reqs in deps.items():\n"
                "        for r in reqs:\n"
                "            children.setdefault(r, []).append(node)\n"
                "    ready = deque([n for n, d in indeg.items() if d == 0])\n"
                "    order: list[str] = []\n"
                "    while ready:\n"
                "        cur = ready.popleft()\n"
                "        order.append(cur)\n"
                "        for nxt in children.get(cur, []):\n"
                "            indeg[nxt] -= 1\n"
                "            if indeg[nxt] == 0:\n"
                "                ready.append(nxt)\n"
                "    return order\n"
                + _py_helper_block("dag_scheduler", "dg")
            ),
            "fixtures/pipeline_graph.json": _make_json_fixture("pipeline_graph", 110),
            "tests/test_visible.py": (
                "import unittest\nfrom dag import topo_sort, CycleError\n\n"
                "class TestDagScheduler(unittest.TestCase):\n"
                "    def test_linear_chain(self):\n"
                "        self.assertEqual(topo_sort({'c': ['b'], 'b': ['a'], 'a': []}), ['a', 'b', 'c'])\n\n"
                "    def test_priority_tie_breaking(self):\n"
                "        deps = {'b': [], 'a': [], 'c': ['a']}\n"
                "        prio = {'b': 1, 'a': 5, 'c': 0}\n"
                "        self.assertEqual(topo_sort(deps, prio), ['b', 'a', 'c'])\n\n"
                "    def test_cycle_raises_error(self):\n"
                "        with self.assertRaises(CycleError):\n"
                "            topo_sort({'a': ['b'], 'b': ['a']})\n\n"
                + _py_passing_helper_tests("dag.scheduler", "dg")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom dag import topo_sort, CycleError\n\n"
                "class TestDagHidden(unittest.TestCase):\n"
                "    def test_alpha_tie_break(self):\n"
                "        deps = {'z': [], 'm': [], 'a': []}\n"
                "        self.assertEqual(topo_sort(deps, {'z': 2, 'm': 2, 'a': 2}), ['a', 'm', 'z'])\n\n"
                "    def test_partial_cycle_raises(self):\n"
                "        with self.assertRaises(CycleError):\n"
                "            topo_sort({'ok': [], 'a': ['ok', 'b'], 'b': ['a']})\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "dag/scheduler.py": [
                (
                    "    ready = deque([n for n, d in indeg.items() if d == 0])\n"
                    "    order: list[str] = []\n"
                    "    while ready:\n"
                    "        cur = ready.popleft()\n"
                    "        order.append(cur)\n"
                    "        for nxt in children.get(cur, []):\n"
                    "            indeg[nxt] -= 1\n"
                    "            if indeg[nxt] == 0:\n"
                    "                ready.append(nxt)\n"
                    "    return order\n",
                    "    ready = [(prio.get(n, 0), n) for n, d in indeg.items() if d == 0]\n"
                    "    heapq.heapify(ready)\n"
                    "    order: list[str] = []\n"
                    "    while ready:\n"
                    "        _, cur = heapq.heappop(ready)\n"
                    "        order.append(cur)\n"
                    "        for nxt in children.get(cur, []):\n"
                    "            indeg[nxt] -= 1\n"
                    "            if indeg[nxt] == 0:\n"
                    "                heapq.heappush(ready, (prio.get(nxt, 0), nxt))\n"
                    "    if len(order) != len(indeg):\n"
                    "        raise CycleError('cycle detected in dependency graph')\n"
                    "    return order\n",
                )
            ]
        },
    ))

    # 8. py_08_markdown_toc
    tasks.append(TaskSpec(
        task_id="py_08_markdown_toc",
        language="python",
        title="Markdown TOC fenced-code ignore and duplicate slug suffix bug",
        prompt=(
            "Fix `extract_headings` in `mdtoc/extract.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Heading-like lines inside fenced code blocks (`` ``` `` or `~~~`) must be ignored.\n"
            "2. Duplicate slugs must be deduplicated with `-1`, `-2`, ... suffixes."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="mdtoc/extract.py",
        fixture_path="fixtures/manual_sections.json",
        files={
            "README.md": "# Markdown TOC Extractor\n\nRun `python3 -m unittest -v`.\n",
            "mdtoc/__init__.py": "from .extract import extract_headings\nfrom .slug import slugify\n",
            "mdtoc/slug.py": (
                "import re\n\n"
                "def slugify(text: str) -> str:\n"
                "    s = re.sub(r'[^a-z0-9\\s-]', '', text.strip().lower())\n"
                "    s = re.sub(r'\\s+', '-', s)\n"
                "    return re.sub(r'-+', '-', s).strip('-')\n"
            ),
            "mdtoc/render.py": (
                "def render_toc(headings: list[tuple[int, str, str]]) -> str:\n"
                "    return '\\n'.join(f'{\"  \" * (lvl - 1)}- [{t}](#{slug})' for lvl, t, slug in headings)\n"
            ),
            "mdtoc/extract.py": (
                '"""Markdown heading extractor and slug deduplicator."""\n\n'
                "import re\n"
                "from .slug import slugify\n\n"
                "_HEADING_RE = re.compile(r'^(#{1,6})\\s+(.*?)\\s*$')\n\n\n"
                "def extract_headings(markdown: str) -> list[tuple[int, str, str]]:\n"
                "    out: list[tuple[int, str, str]] = []\n"
                "    for line in markdown.splitlines():\n"
                "        m = _HEADING_RE.match(line)\n"
                "        if not m:\n"
                "            continue\n"
                "        level = len(m.group(1))\n"
                "        title = m.group(2).strip()\n"
                "        slug = slugify(title)\n"
                "        out.append((level, title, slug))\n"
                "    return out\n"
                + _py_helper_block("markdown_toc", "mt")
            ),
            "fixtures/manual_sections.json": _make_json_fixture("manual_sections", 110),
            "tests/test_visible.py": (
                "import unittest\nfrom mdtoc import extract_headings\n\n"
                "class TestMarkdownToc(unittest.TestCase):\n"
                "    def test_basic_headings(self):\n"
                "        md = '# Title\\n## Setup\\n'\n"
                "        self.assertEqual(extract_headings(md), [(1, 'Title', 'title'), (2, 'Setup', 'setup')])\n\n"
                "    def test_ignores_fenced_code_blocks(self):\n"
                "        md = '# Intro\\n```bash\\n# not a heading\\n```\\n~~~py\\n## also not\\n~~~\\n## End\\n'\n"
                "        self.assertEqual(extract_headings(md), [(1, 'Intro', 'intro'), (2, 'End', 'end')])\n\n"
                "    def test_deduplicates_slugs(self):\n"
                "        md = '## API\\n## API\\n## API\\n'\n"
                "        self.assertEqual(extract_headings(md), [(2, 'API', 'api'), (2, 'API', 'api-1'), (2, 'API', 'api-2')])\n\n"
                + _py_passing_helper_tests("mdtoc.extract", "mt")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom mdtoc import extract_headings\n\n"
                "class TestMarkdownTocHidden(unittest.TestCase):\n"
                "    def test_mixed_fence_and_collision(self):\n"
                "        md = '## Notes\\n```md\\n## Notes\\n```\\n## Notes\\n## Notes-1\\n'\n"
                "        self.assertEqual([s for _, _, s in extract_headings(md)], ['notes', 'notes-1', 'notes-1-1'])\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "mdtoc/extract.py": [
                (
                    "def extract_headings(markdown: str) -> list[tuple[int, str, str]]:\n"
                    "    out: list[tuple[int, str, str]] = []\n"
                    "    for line in markdown.splitlines():\n"
                    "        m = _HEADING_RE.match(line)\n"
                    "        if not m:\n"
                    "            continue\n"
                    "        level = len(m.group(1))\n"
                    "        title = m.group(2).strip()\n"
                    "        slug = slugify(title)\n"
                    "        out.append((level, title, slug))\n"
                    "    return out\n",
                    "def extract_headings(markdown: str) -> list[tuple[int, str, str]]:\n"
                    "    out: list[tuple[int, str, str]] = []\n"
                    "    used: set[str] = set()\n"
                    "    fence: str | None = None\n"
                    "    for line in markdown.splitlines():\n"
                    "        stripped = line.lstrip()\n"
                    "        if fence is None:\n"
                    "            if stripped.startswith('```'):\n"
                    "                fence = '```'\n"
                    "                continue\n"
                    "            if stripped.startswith('~~~'):\n"
                    "                fence = '~~~'\n"
                    "                continue\n"
                    "        else:\n"
                    "            if stripped.startswith(fence):\n"
                    "                fence = None\n"
                    "            continue\n"
                    "        m = _HEADING_RE.match(line)\n"
                    "        if not m:\n"
                    "            continue\n"
                    "        level = len(m.group(1))\n"
                    "        title = m.group(2).strip()\n"
                    "        base = slugify(title)\n"
                    "        slug = base\n"
                    "        idx = 1\n"
                    "        while slug in used:\n"
                    "            slug = f'{base}-{idx}'\n"
                    "            idx += 1\n"
                    "        used.add(slug)\n"
                    "        out.append((level, title, slug))\n"
                    "    return out\n",
                )
            ]
        },
    ))

    # 9. py_09_http_router
    tasks.append(TaskSpec(
        task_id="py_09_http_router",
        language="python",
        title="HTTP router static-vs-param precedence and query decoding bug",
        prompt=(
            "Fix `Router.match` in `router/router.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Static route segments must take precedence over `:param` segments regardless of registration order.\n"
            "2. Query string values must decode `+` as space using `unquote_plus` (path params use `unquote`)."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="router/router.py",
        fixture_path="fixtures/route_table.json",
        files={
            "README.md": "# HTTP Router\n\nRun `python3 -m unittest -v`.\n",
            "router/__init__.py": "from .router import Router, RouteMatch\n",
            "router/errors.py": "class RouteNotFound(LookupError):\n    pass\n",
            "router/request.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\nclass RouteMatch:\n"
                "    handler: str\n    params: dict[str, str]\n    query: dict[str, str]\n"
            ),
            "router/router.py": (
                '"""HTTP path router with parameter extraction and query decoding."""\n\n'
                "from urllib.parse import unquote, unquote_plus\n"
                "from .errors import RouteNotFound\n"
                "from .request import RouteMatch\n\n\n"
                "class Router:\n"
                "    def __init__(self):\n"
                "        self._routes: list[tuple[str, list[str], str]] = []\n\n"
                "    def add(self, method: str, pattern: str, handler: str) -> None:\n"
                "        segs = [s for s in pattern.strip('/').split('/') if s]\n"
                "        self._routes.append((method.upper(), segs, handler))\n\n"
                "    def _parse_query(self, raw_query: str) -> dict[str, str]:\n"
                "        out: dict[str, str] = {}\n"
                "        if not raw_query:\n"
                "            return out\n"
                "        for pair in raw_query.split('&'):\n"
                "            if not pair:\n"
                "                continue\n"
                "            if '=' in pair:\n"
                "                k, v = pair.split('=', 1)\n"
                "                out[unquote(k)] = unquote(v)\n"
                "            else:\n"
                "                out[unquote(pair)] = ''\n"
                "        return out\n\n"
                "    def match(self, method: str, target: str) -> RouteMatch:\n"
                "        path, _, raw_query = target.partition('?')\n"
                "        segs = [s for s in path.strip('/').split('/') if s]\n"
                "        verb = method.upper()\n"
                "        for r_method, r_segs, handler in self._routes:\n"
                "            if r_method != verb or len(r_segs) != len(segs):\n"
                "                continue\n"
                "            params: dict[str, str] = {}\n"
                "            matched = True\n"
                "            for rs, ps in zip(r_segs, segs):\n"
                "                if rs.startswith(':'):\n"
                "                    params[rs[1:]] = unquote(ps)\n"
                "                elif rs != ps:\n"
                "                    matched = False\n"
                "                    break\n"
                "            if matched:\n"
                "                return RouteMatch(handler=handler, params=params, query=self._parse_query(raw_query))\n"
                "        raise RouteNotFound(f'no route for {verb} {path}')\n"
                + _py_helper_block("http_router", "hr")
            ),
            "fixtures/route_table.json": _make_json_fixture("route_table", 110),
            "tests/test_visible.py": (
                "import unittest\nfrom router import Router\n\n"
                "class TestHttpRouter(unittest.TestCase):\n"
                "    def test_param_route(self):\n"
                "        r = Router()\n"
                "        r.add('GET', '/users/:id', 'get_user')\n"
                "        m = r.match('GET', '/users/alice%20smith')\n"
                "        self.assertEqual(m.params['id'], 'alice smith')\n\n"
                "    def test_static_precedence_over_param(self):\n"
                "        r = Router()\n"
                "        r.add('GET', '/users/:id', 'get_user')\n"
                "        r.add('GET', '/users/me', 'get_me')\n"
                "        self.assertEqual(r.match('GET', '/users/me').handler, 'get_me')\n\n"
                "    def test_query_plus_decoding(self):\n"
                "        r = Router()\n"
                "        r.add('GET', '/search', 'search')\n"
                "        m = r.match('GET', '/search?q=hello+world&tag=a%26b')\n"
                "        self.assertEqual(m.query, {'q': 'hello world', 'tag': 'a&b'})\n\n"
                + _py_passing_helper_tests("router.router", "hr")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom router import Router\n\n"
                "class TestHttpRouterHidden(unittest.TestCase):\n"
                "    def test_multi_segment_static_score(self):\n"
                "        r = Router()\n"
                "        r.add('GET', '/api/:v/items/:id', 'generic')\n"
                "        r.add('GET', '/api/v1/items/:id', 'v1_item')\n"
                "        r.add('GET', '/api/v1/items/latest', 'v1_latest')\n"
                "        self.assertEqual(r.match('GET', '/api/v1/items/latest').handler, 'v1_latest')\n"
                "        self.assertEqual(r.match('GET', '/api/v1/items/42').handler, 'v1_item')\n\n"
                "    def test_path_plus_preserved(self):\n"
                "        r = Router()\n"
                "        r.add('GET', '/tags/:name', 'tag')\n"
                "        m = r.match('GET', '/tags/c++?label=c+plus+plus')\n"
                "        self.assertEqual(m.params['name'], 'c++')\n"
                "        self.assertEqual(m.query['label'], 'c plus plus')\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "router/router.py": [
                (
                    "                out[unquote(k)] = unquote(v)\n"
                    "            else:\n"
                    "                out[unquote(pair)] = ''\n",
                    "                out[unquote_plus(k)] = unquote_plus(v)\n"
                    "            else:\n"
                    "                out[unquote_plus(pair)] = ''\n",
                ),
                (
                    "        for r_method, r_segs, handler in self._routes:\n"
                    "            if r_method != verb or len(r_segs) != len(segs):\n"
                    "                continue\n"
                    "            params: dict[str, str] = {}\n"
                    "            matched = True\n"
                    "            for rs, ps in zip(r_segs, segs):\n"
                    "                if rs.startswith(':'):\n"
                    "                    params[rs[1:]] = unquote(ps)\n"
                    "                elif rs != ps:\n"
                    "                    matched = False\n"
                    "                    break\n"
                    "            if matched:\n"
                    "                return RouteMatch(handler=handler, params=params, query=self._parse_query(raw_query))\n",
                    "        best: tuple[tuple[int, ...], str, dict[str, str]] | None = None\n"
                    "        for r_method, r_segs, handler in self._routes:\n"
                    "            if r_method != verb or len(r_segs) != len(segs):\n"
                    "                continue\n"
                    "            params: dict[str, str] = {}\n"
                    "            score: list[int] = []\n"
                    "            matched = True\n"
                    "            for rs, ps in zip(r_segs, segs):\n"
                    "                if rs.startswith(':'):\n"
                    "                    params[rs[1:]] = unquote(ps)\n"
                    "                    score.append(0)\n"
                    "                elif rs == ps:\n"
                    "                    score.append(1)\n"
                    "                else:\n"
                    "                    matched = False\n"
                    "                    break\n"
                    "            if matched:\n"
                    "                key = tuple(score)\n"
                    "                if best is None or key > best[0]:\n"
                    "                    best = (key, handler, params)\n"
                    "        if best is not None:\n"
                    "            return RouteMatch(handler=best[1], params=best[2], query=self._parse_query(raw_query))\n",
                ),
            ]
        },
    ))

    # 10. py_10_ini_interpolator
    tasks.append(TaskSpec(
        task_id="py_10_ini_interpolator",
        language="python",
        title="INI recursive variable interpolation and circular reference bug",
        prompt=(
            "Fix `interpolate` in `inikit/interpolator.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. `${var}` references are only expanded once instead of recursively.\n"
            "2. Circular references (e.g. `a=${b}`, `b=${a}`) must raise `CircularReferenceError`."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="inikit/interpolator.py",
        fixture_path="fixtures/app_settings.json",
        files={
            "README.md": "# INI Interpolator\n\nRun `python3 -m unittest -v`.\n",
            "inikit/__init__.py": "from .interpolator import interpolate\nfrom .errors import CircularReferenceError\n",
            "inikit/errors.py": "class CircularReferenceError(ValueError):\n    pass\n",
            "inikit/parser.py": (
                "def parse_pairs(text: str) -> dict[str, str]:\n"
                "    out: dict[str, str] = {}\n"
                "    for line in text.splitlines():\n"
                "        s = line.strip()\n"
                "        if not s or s.startswith('#'):\n"
                "            continue\n"
                "        k, v = s.split('=', 1)\n"
                "        out[k.strip()] = v.strip()\n"
                "    return out\n"
            ),
            "inikit/interpolator.py": (
                '"""Recursive `${var}` interpolator for INI configs."""\n\n'
                "import re\n"
                "from .errors import CircularReferenceError\n\n"
                "_VAR_RE = re.compile(r'\\$\\{([^}]+)\\}')\n\n\n"
                "def interpolate(mapping: dict[str, str]) -> dict[str, str]:\n"
                "    out: dict[str, str] = {}\n"
                "    for key, val in mapping.items():\n"
                "        out[key] = _VAR_RE.sub(lambda m: mapping.get(m.group(1), m.group(0)), val)\n"
                "    return out\n"
                + _py_helper_block("ini_interpolator", "ii")
            ),
            "fixtures/app_settings.json": _make_json_fixture("app_settings", 110),
            "tests/test_visible.py": (
                "import unittest\nfrom inikit import interpolate, CircularReferenceError\n\n"
                "class TestIniInterpolator(unittest.TestCase):\n"
                "    def test_single_hop(self):\n"
                "        self.assertEqual(interpolate({'a': 'hi', 'b': '${a}!'})['b'], 'hi!')\n\n"
                "    def test_recursive_chain(self):\n"
                "        cfg = {'root': '/opt', 'app': '${root}/svc', 'bin': '${app}/bin'}\n"
                "        self.assertEqual(interpolate(cfg)['bin'], '/opt/svc/bin')\n\n"
                "    def test_circular_reference_raises(self):\n"
                "        with self.assertRaises(CircularReferenceError):\n"
                "            interpolate({'a': '${b}', 'b': '${a}'})\n\n"
                + _py_passing_helper_tests("inikit.interpolator", "ii")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom inikit import interpolate, CircularReferenceError\n\n"
                "class TestIniHidden(unittest.TestCase):\n"
                "    def test_self_cycle(self):\n"
                "        with self.assertRaises(CircularReferenceError):\n"
                "            interpolate({'x': '${x}'})\n\n"
                "    def test_diamond_not_a_cycle(self):\n"
                "        cfg = {'a': '1', 'b': '${a}2', 'c': '${a}3', 'd': '${b}-${c}'}\n"
                "        self.assertEqual(interpolate(cfg)['d'], '12-13')\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "inikit/interpolator.py": [
                (
                    "def interpolate(mapping: dict[str, str]) -> dict[str, str]:\n"
                    "    out: dict[str, str] = {}\n"
                    "    for key, val in mapping.items():\n"
                    "        out[key] = _VAR_RE.sub(lambda m: mapping.get(m.group(1), m.group(0)), val)\n"
                    "    return out\n",
                    "def interpolate(mapping: dict[str, str]) -> dict[str, str]:\n"
                    "    memo: dict[str, str] = {}\n"
                    "    def resolve(key: str, stack: set[str]) -> str:\n"
                    "        if key in memo:\n"
                    "            return memo[key]\n"
                    "        if key in stack:\n"
                    "            raise CircularReferenceError(f'circular reference involving {key}')\n"
                    "        stack.add(key)\n"
                    "        try:\n"
                    "            def repl(m: re.Match[str]) -> str:\n"
                    "                ref = m.group(1)\n"
                    "                if ref not in mapping:\n"
                    "                    return m.group(0)\n"
                    "                return resolve(ref, stack)\n"
                    "            res = _VAR_RE.sub(repl, mapping[key])\n"
                    "        finally:\n"
                    "            stack.remove(key)\n"
                    "        memo[key] = res\n"
                    "        return res\n"
                    "    return {k: resolve(k, set()) for k in mapping}\n",
                )
            ]
        },
    ))

    # 11. py_11_log_aggregator
    tasks.append(TaskSpec(
        task_id="py_11_log_aggregator",
        language="python",
        title="Sliding-window percentile calculation and malformed-line recovery bug",
        prompt=(
            "Fix `SlidingWindowAggregator` in `logagg/window.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. `prune(now)` evicts entries with `ts < now - window_s` instead of `ts <= now - window_s` (stale boundary items remain).\n"
            "2. `percentile(p, now)` uses `int(p / 100 * n)` without nearest-rank formula `max(0, math.ceil(p / 100 * n) - 1)`.\n"
            "3. `ingest_line(line)` crashes on malformed lines instead of incrementing `malformed_count` and returning `False`."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="logagg/window.py",
        fixture_path="fixtures/access_events.csv",
        files={
            "README.md": "# Log Aggregator\n\nRun `python3 -m unittest -v`.\n",
            "logagg/__init__.py": "from .window import SlidingWindowAggregator\n",
            "logagg/parser.py": (
                "def parse_log_line(line: str) -> tuple[float, float]:\n"
                "    parts = line.strip().split(',')\n"
                "    if len(parts) != 2:\n"
                "        raise ValueError('expected ts,latency')\n"
                "    return float(parts[0]), float(parts[1])\n"
            ),
            "logagg/stats.py": (
                "def mean(vals: list[float]) -> float:\n"
                "    return 0.0 if not vals else sum(vals) / len(vals)\n"
            ),
            "logagg/window.py": (
                '"""Sliding-window latency aggregator."""\n\n'
                "import math\n"
                "from .parser import parse_log_line\n\n\n"
                "class SlidingWindowAggregator:\n"
                "    def __init__(self, window_s: float = 60.0):\n"
                "        self.window_s = float(window_s)\n"
                "        self._samples: list[tuple[float, float]] = []\n"
                "        self.malformed_count = 0\n\n"
                "    def prune(self, now: float) -> None:\n"
                "        cutoff = float(now) - self.window_s\n"
                "        self._samples = [(ts, val) for ts, val in self._samples if ts >= cutoff]\n\n"
                "    def ingest_line(self, line: str) -> bool:\n"
                "        ts, latency = parse_log_line(line)\n"
                "        self._samples.append((ts, latency))\n"
                "        return True\n\n"
                "    def percentile(self, p: float, now: float) -> float | None:\n"
                "        self.prune(now)\n"
                "        if not self._samples:\n"
                "            return None\n"
                "        vals = sorted(v for _, v in self._samples)\n"
                "        idx = int((p / 100.0) * len(vals))\n"
                "        return vals[idx]\n"
                + _py_helper_block("log_aggregator", "la")
            ),
            "fixtures/access_events.csv": _make_csv_fixture("access_events", 250),
            "tests/test_visible.py": (
                "import unittest\nfrom logagg import SlidingWindowAggregator\n\n"
                "class TestLogAggregator(unittest.TestCase):\n"
                "    def test_ingest_valid_and_mean(self):\n"
                "        agg = SlidingWindowAggregator(window_s=10.0)\n"
                "        self.assertTrue(agg.ingest_line('5.0,100.0'))\n"
                "        self.assertEqual(agg.percentile(50, now=10.0), 100.0)\n\n"
                "    def test_prune_boundary(self):\n"
                "        agg = SlidingWindowAggregator(window_s=10.0)\n"
                "        agg.ingest_line('10.0,50.0')\n"
                "        agg.ingest_line('15.0,20.0')\n"
                "        self.assertEqual(agg.percentile(99, now=20.0), 20.0)\n\n"
                "    def test_percentile_p100_and_nearest_rank(self):\n"
                "        agg = SlidingWindowAggregator(window_s=60.0)\n"
                "        for v in (10, 20, 30, 40, 50):\n"
                "            agg.ingest_line(f'1.0,{v}')\n"
                "        self.assertEqual(agg.percentile(100, now=2.0), 50.0)\n"
                "        self.assertEqual(agg.percentile(50, now=2.0), 30.0)\n\n"
                "    def test_malformed_line_recovery(self):\n"
                "        agg = SlidingWindowAggregator()\n"
                "        self.assertFalse(agg.ingest_line('corrupt-line'))\n"
                "        self.assertEqual(agg.malformed_count, 1)\n\n"
                + _py_passing_helper_tests("logagg.window", "la")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom logagg import SlidingWindowAggregator\n\n"
                "class TestLogAggregatorHidden(unittest.TestCase):\n"
                "    def test_multiple_bad_lines(self):\n"
                "        agg = SlidingWindowAggregator(window_s=10.0)\n"
                "        self.assertFalse(agg.ingest_line(''))\n"
                "        self.assertFalse(agg.ingest_line('1.0,notanumber'))\n"
                "        self.assertTrue(agg.ingest_line('5.0,42.0'))\n"
                "        self.assertEqual(agg.malformed_count, 2)\n"
                "        self.assertEqual(agg.percentile(95, now=5.0), 42.0)\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "logagg/window.py": [
                (
                    "        self._samples = [(ts, val) for ts, val in self._samples if ts >= cutoff]\n\n"
                    "    def ingest_line(self, line: str) -> bool:\n"
                    "        ts, latency = parse_log_line(line)\n"
                    "        self._samples.append((ts, latency))\n"
                    "        return True\n\n"
                    "    def percentile(self, p: float, now: float) -> float | None:\n"
                    "        self.prune(now)\n"
                    "        if not self._samples:\n"
                    "            return None\n"
                    "        vals = sorted(v for _, v in self._samples)\n"
                    "        idx = int((p / 100.0) * len(vals))\n"
                    "        return vals[idx]\n",
                    "        self._samples = [(ts, val) for ts, val in self._samples if ts > cutoff]\n\n"
                    "    def ingest_line(self, line: str) -> bool:\n"
                    "        try:\n"
                    "            ts, latency = parse_log_line(line)\n"
                    "        except ValueError:\n"
                    "            self.malformed_count += 1\n"
                    "            return False\n"
                    "        self._samples.append((ts, latency))\n"
                    "        return True\n\n"
                    "    def percentile(self, p: float, now: float) -> float | None:\n"
                    "        self.prune(now)\n"
                    "        if not self._samples:\n"
                    "            return None\n"
                    "        vals = sorted(v for _, v in self._samples)\n"
                    "        idx = max(0, min(len(vals) - 1, math.ceil((p / 100.0) * len(vals)) - 1))\n"
                    "        return vals[idx]\n",
                )
            ]
        },
    ))

    # 12. py_12_diff_apply
    tasks.append(TaskSpec(
        task_id="py_12_diff_apply",
        language="python",
        title="Unified patch hunk offset tracking and context-mismatch bug",
        prompt=(
            "Fix `apply_patch` in `patcher/applier.py` so `python3 -m unittest -v` passes.\n\n"
            "Known bugs:\n"
            "1. Subsequent hunks do not shift `old_start` by the cumulative line-count delta of previous hunks.\n"
            "2. Context lines (`' '`) and removed lines (`'-'`) are overwritten without verifying they match the target file; mismatches must raise `PatchConflictError`."
        ),
        test_cmd=("python3", "-m", "unittest", "-v"),
        primary_source="patcher/applier.py",
        fixture_path="fixtures/source_manifest.json",
        files={
            "README.md": "# Unified Patch Applier\n\nRun `python3 -m unittest -v`.\n",
            "patcher/__init__.py": "from .applier import apply_patch\nfrom .errors import PatchConflictError\n",
            "patcher/errors.py": "class PatchConflictError(ValueError):\n    pass\n",
            "patcher/parser.py": (
                "from dataclasses import dataclass\nimport re\n\n"
                "_HUNK_RE = re.compile(r'^@@ -(\\d+)(?:,(\\d+))? \\+(\\d+)(?:,(\\d+))? @@')\n\n"
                "@dataclass\nclass Hunk:\n"
                "    old_start: int\n    lines: list[str]\n\n"
                "def parse_hunks(patch_text: str) -> list[Hunk]:\n"
                "    hunks: list[Hunk] = []\n    cur: Hunk | None = None\n"
                "    for line in patch_text.splitlines():\n"
                "        m = _HUNK_RE.match(line)\n"
                "        if m:\n"
                "            if cur is not None:\n"
                "                hunks.append(cur)\n"
                "            cur = Hunk(old_start=int(m.group(1)), lines=[])\n"
                "        elif cur is not None and (line.startswith(' ') or line.startswith('+') or line.startswith('-')):\n"
                "            cur.lines.append(line)\n"
                "    if cur is not None:\n"
                "        hunks.append(cur)\n"
                "    return hunks\n"
            ),
            "patcher/applier.py": (
                '"""Unified diff hunk applier."""\n\n'
                "from .errors import PatchConflictError\n"
                "from .parser import parse_hunks\n\n\n"
                "def apply_patch(original: str, patch_text: str) -> str:\n"
                "    had_trailing_nl = original.endswith('\\n')\n"
                "    lines = original.splitlines()\n"
                "    for hunk in parse_hunks(patch_text):\n"
                "        pos = max(0, hunk.old_start - 1)\n"
                "        replacement: list[str] = []\n"
                "        old_count = 0\n"
                "        for hline in hunk.lines:\n"
                "            tag, text = hline[0], hline[1:]\n"
                "            if tag == ' ':\n"
                "                replacement.append(text)\n"
                "                old_count += 1\n"
                "            elif tag == '-':\n"
                "                old_count += 1\n"
                "            elif tag == '+':\n"
                "                replacement.append(text)\n"
                "        lines[pos:pos + old_count] = replacement\n"
                "    result = '\\n'.join(lines)\n"
                "    if had_trailing_nl and result:\n"
                "        result += '\\n'\n"
                "    return result\n"
                + _py_helper_block("diff_apply", "da")
            ),
            "fixtures/source_manifest.json": _make_json_fixture("source_manifest", 110),
            "tests/test_visible.py": (
                "import unittest\nfrom patcher import apply_patch, PatchConflictError\n\n"
                "class TestDiffApply(unittest.TestCase):\n"
                "    def test_single_hunk(self):\n"
                "        orig = 'a\\nb\\nc\\n'\n"
                "        patch = '@@ -1,3 +1,3 @@\\n a\\n-b\\n+B\\n c\\n'\n"
                "        self.assertEqual(apply_patch(orig, patch), 'a\\nB\\nc\\n')\n\n"
                "    def test_multi_hunk_offset_tracking(self):\n"
                "        orig = '1\\n2\\n3\\n4\\n5\\n'\n"
                "        patch = '@@ -1,2 +1,3 @@\\n 1\\n+1a\\n 2\\n@@ -4,2 +5,2 @@\\n 4\\n-5\\n+FIVE\\n'\n"
                "        self.assertEqual(apply_patch(orig, patch), '1\\n1a\\n2\\n3\\n4\\nFIVE\\n')\n\n"
                "    def test_context_mismatch_raises(self):\n"
                "        orig = 'a\\nb\\nc\\n'\n"
                "        patch = '@@ -1,3 +1,3 @@\\n a\\n-WRONG\\n+B\\n c\\n'\n"
                "        with self.assertRaises(PatchConflictError):\n"
                "            apply_patch(orig, patch)\n\n"
                + _py_passing_helper_tests("patcher.applier", "da")
                + "\nif __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        hidden_tests={
            "tests/test_hidden_verify.py": (
                "import unittest\nfrom patcher import apply_patch, PatchConflictError\n\n"
                "class TestDiffApplyHidden(unittest.TestCase):\n"
                "    def test_context_line_mismatch_raises(self):\n"
                "        with self.assertRaises(PatchConflictError):\n"
                "            apply_patch('x\\ny\\n', '@@ -1,2 +1,2 @@\\n nope\\n-y\\n+Y\\n')\n\n"
                "    def test_shrinking_hunk_delta(self):\n"
                "        orig = '1\\n2\\n3\\n4\\n5\\n6\\n'\n"
                "        patch = '@@ -1,3 +1,1 @@\\n 1\\n-2\\n-3\\n@@ -5,2 +3,2 @@\\n-5\\n+FIVE\\n 6\\n'\n"
                "        self.assertEqual(apply_patch(orig, patch), '1\\n4\\nFIVE\\n6\\n')\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            ),
        },
        reference_fix={
            "patcher/applier.py": [
                (
                    "    for hunk in parse_hunks(patch_text):\n"
                    "        pos = max(0, hunk.old_start - 1)\n"
                    "        replacement: list[str] = []\n"
                    "        old_count = 0\n"
                    "        for hline in hunk.lines:\n"
                    "            tag, text = hline[0], hline[1:]\n"
                    "            if tag == ' ':\n"
                    "                replacement.append(text)\n"
                    "                old_count += 1\n"
                    "            elif tag == '-':\n"
                    "                old_count += 1\n"
                    "            elif tag == '+':\n"
                    "                replacement.append(text)\n"
                    "        lines[pos:pos + old_count] = replacement\n",
                    "    offset = 0\n"
                    "    for hunk in parse_hunks(patch_text):\n"
                    "        pos = max(0, hunk.old_start - 1 + offset)\n"
                    "        replacement: list[str] = []\n"
                    "        old_count = 0\n"
                    "        for hline in hunk.lines:\n"
                    "            tag, text = hline[0], hline[1:]\n"
                    "            if tag == ' ':\n"
                    "                if pos + old_count >= len(lines) or lines[pos + old_count] != text:\n"
                    "                    raise PatchConflictError(f'context mismatch at line {pos + old_count + 1}')\n"
                    "                replacement.append(text)\n"
                    "                old_count += 1\n"
                    "            elif tag == '-':\n"
                    "                if pos + old_count >= len(lines) or lines[pos + old_count] != text:\n"
                    "                    raise PatchConflictError(f'removal mismatch at line {pos + old_count + 1}')\n"
                    "                old_count += 1\n"
                    "            elif tag == '+':\n"
                    "                replacement.append(text)\n"
                    "        lines[pos:pos + old_count] = replacement\n"
                    "        offset += len(replacement) - old_count\n",
                )
            ]
        },
    ))

    return tasks


def _build_node_tasks() -> List[TaskSpec]:
    tasks: List[TaskSpec] = []

    def js_task(
        task_id: str,
        title: str,
        prompt: str,
        primary_source: str,
        prefix: str,
        extra_files: Dict[str, str],
        visible_core: str,
        hidden_code: str,
        reference_fix: Dict[str, PatchSpec],
        pkg_name: str,
    ) -> TaskSpec:
        files = {
            "package.json": _make_package_json(pkg_name),
            "package-lock.json": _make_package_lock(pkg_name, 72),
            "README.md": f"# {title}\n\nRun `node --test --test-reporter=spec test/visible.test.js`.\n\n{prompt}\n",
        }
        files.update(extra_files)
        files["test/visible.test.js"] = (
            "const { test } = require('node:test');\n"
            "const assert = require('node:assert/strict');\n"
            + visible_core
            + "\n"
            + _js_passing_helper_tests(f"../{primary_source}", prefix)
        )
        return TaskSpec(
            task_id=task_id,
            language="node",
            title=title,
            prompt=prompt,
            test_cmd=("node", "--test", "--test-reporter=spec", "test/visible.test.js"),
            primary_source=primary_source,
            fixture_path="package-lock.json",
            files=files,
            hidden_tests={
                "test/hidden.test.js": (
                    "const { test } = require('node:test');\n"
                    "const assert = require('node:assert/strict');\n"
                    + hidden_code
                )
            },
            reference_fix=reference_fix,
        )

    # 13. js_01_event_emitter
    tasks.append(js_task(
        task_id="js_01_event_emitter",
        title="Wildcard namespace listener removal and once re-entrancy bug",
        prompt=(
            "Fix `EventEmitter` in `src/emitter.js` so `node --test --test-reporter=spec test/visible.test.js` passes.\n\n"
            "Known bugs:\n"
            "1. `once()` unsubscribes the listener *after* calling `fn`, causing re-entrant `emit()` to recurse.\n"
            "2. `off(pattern, fn)` does not remove listeners registered under a wildcard pattern or matching wrapper created by `once()`."
        ),
        primary_source="src/emitter.js",
        prefix="ee",
        pkg_name="acme-event-emitter",
        extra_files={
            "src/wildcard.js": (
                "function matchPattern(pattern, event) {\n"
                "  if (pattern === event) return true;\n"
                "  if (pattern.endsWith('.*')) {\n"
                "    const prefix = pattern.slice(0, -1);\n"
                "    return event.startsWith(prefix);\n"
                "  }\n"
                "  return false;\n"
                "}\n"
                "module.exports = { matchPattern };\n"
            ),
            "src/diagnostics.js": "function countListeners(map) { let n = 0; for (const arr of map.values()) n += arr.length; return n; }\nmodule.exports = { countListeners };\n",
            "src/emitter.js": (
                "const { matchPattern } = require('./wildcard');\n\n"
                "class EventEmitter {\n"
                "  constructor() {\n"
                "    this._listeners = new Map();\n"
                "  }\n"
                "  on(pattern, fn) {\n"
                "    if (!this._listeners.has(pattern)) this._listeners.set(pattern, []);\n"
                "    this._listeners.get(pattern).push({ fn, orig: fn });\n"
                "    return this;\n"
                "  }\n"
                "  once(pattern, fn) {\n"
                "    const wrapper = (...args) => {\n"
                "      fn(...args);\n"
                "      this.off(pattern, wrapper);\n"
                "    };\n"
                "    if (!this._listeners.has(pattern)) this._listeners.set(pattern, []);\n"
                "    this._listeners.get(pattern).push({ fn: wrapper, orig: fn });\n"
                "    return this;\n"
                "  }\n"
                "  off(pattern, fn) {\n"
                "    const list = this._listeners.get(pattern);\n"
                "    if (!list) return this;\n"
                "    const next = list.filter((e) => e.fn !== fn);\n"
                "    if (next.length === 0) this._listeners.delete(pattern);\n"
                "    else this._listeners.set(pattern, next);\n"
                "    return this;\n"
                "  }\n"
                "  emit(event, ...args) {\n"
                "    const snapshot = [];\n"
                "    for (const [pattern, list] of this._listeners.entries()) {\n"
                "      if (matchPattern(pattern, event)) {\n"
                "        for (const entry of list) snapshot.push(entry.fn);\n"
                "      }\n"
                "    }\n"
                "    for (const fn of snapshot) fn(...args);\n"
                "    return snapshot.length > 0;\n"
                "  }\n"
                "}\n"
                + _js_helper_block("event_emitter", "ee")
                + "module.exports = { EventEmitter, __eeHelpers };\n"
            ),
        },
        visible_core=(
            "const { EventEmitter } = require('../src/emitter');\n"
            "test('basic on and emit', () => {\n"
            "  const em = new EventEmitter(); let n = 0;\n"
            "  em.on('user.created', (x) => { n += x; });\n"
            "  em.emit('user.created', 5);\n"
            "  assert.equal(n, 5);\n"
            "});\n"
            "test('once is safe on re-entrant emit', () => {\n"
            "  const em = new EventEmitter(); let calls = 0;\n"
            "  em.once('tick', () => { calls += 1; if (calls < 3) em.emit('tick'); });\n"
            "  em.emit('tick');\n"
            "  assert.equal(calls, 1);\n"
            "});\n"
            "test('off removes once listener by original function', () => {\n"
            "  const em = new EventEmitter(); let calls = 0;\n"
            "  const fn = () => { calls += 1; };\n"
            "  em.once('job.*', fn);\n"
            "  em.off('job.*', fn);\n"
            "  em.emit('job.done');\n"
            "  assert.equal(calls, 0);\n"
            "});\n"
        ),
        hidden_code=(
            "const { EventEmitter } = require('../src/emitter');\n"
            "test('wildcard once re-entrant emit fires once', () => {\n"
            "  const em = new EventEmitter(); let n = 0;\n"
            "  em.once('ns.*', () => { n++; em.emit('ns.sub'); });\n"
            "  em.emit('ns.start');\n"
            "  assert.equal(n, 1);\n"
            "});\n"
            "test('off with wildcard removes matching namespace listeners', () => {\n"
            "  const em = new EventEmitter(); let n = 0;\n"
            "  const fn = () => { n++; };\n"
            "  em.on('app.open', fn); em.on('app.close', fn);\n"
            "  em.off('app.*', fn);\n"
            "  em.emit('app.open'); em.emit('app.close');\n"
            "  assert.equal(n, 0);\n"
            "});\n"
        ),
        reference_fix={
            "src/emitter.js": [
                (
                    "    const wrapper = (...args) => {\n"
                    "      fn(...args);\n"
                    "      this.off(pattern, wrapper);\n"
                    "    };\n",
                    "    const wrapper = (...args) => {\n"
                    "      this.off(pattern, wrapper);\n"
                    "      fn(...args);\n"
                    "    };\n",
                ),
                (
                    "  off(pattern, fn) {\n"
                    "    const list = this._listeners.get(pattern);\n"
                    "    if (!list) return this;\n"
                    "    const next = list.filter((e) => e.fn !== fn);\n"
                    "    if (next.length === 0) this._listeners.delete(pattern);\n"
                    "    else this._listeners.set(pattern, next);\n"
                    "    return this;\n"
                    "  }\n",
                    "  off(pattern, fn) {\n"
                    "    for (const [key, list] of [...this._listeners.entries()]) {\n"
                    "      if (key === pattern || matchPattern(pattern, key)) {\n"
                    "        const next = list.filter((e) => e.fn !== fn && e.orig !== fn);\n"
                    "        if (next.length === 0) this._listeners.delete(key);\n"
                    "        else this._listeners.set(key, next);\n"
                    "      }\n"
                    "    }\n"
                    "    return this;\n"
                    "  }\n",
                ),
            ]
        },
    ))

    # 14. js_02_query_string
    tasks.append(js_task(
        task_id="js_02_query_string",
        title="Nested bracket query string parsing and percent-encoding bug",
        prompt=(
            "Fix `parseQuery` in `src/parser.js` so `node --test --test-reporter=spec test/visible.test.js` passes.\n\n"
            "Known bugs:\n"
            "1. Nested bracket keys like `user[profile][name]=ada` must produce nested objects (`{ user: { profile: { name: 'ada' } } }`).\n"
            "2. Percent-decoding must convert `+` to space and leave malformed `%ZZ` sequences unchanged instead of throwing."
        ),
        primary_source="src/parser.js",
        prefix="qs",
        pkg_name="acme-query-string",
        extra_files={
            "src/encoder.js": "function encodePair(k, v) { return `${encodeURIComponent(k)}=${encodeURIComponent(v)}`; }\nmodule.exports = { encodePair };\n",
            "src/utils.js": "function stripLeadingQuestion(s) { return s.startsWith('?') ? s.slice(1) : s; }\nmodule.exports = { stripLeadingQuestion };\n",
            "src/parser.js": (
                "const { stripLeadingQuestion } = require('./utils');\n\n"
                "function safeDecode(raw) {\n"
                "  return decodeURIComponent(raw);\n"
                "}\n\n"
                "function parseQuery(input) {\n"
                "  const clean = stripLeadingQuestion(String(input || ''));\n"
                "  const out = {};\n"
                "  if (!clean) return out;\n"
                "  for (const part of clean.split('&')) {\n"
                "    if (!part) continue;\n"
                "    const eq = part.indexOf('=');\n"
                "    const rawKey = eq === -1 ? part : part.slice(0, eq);\n"
                "    const rawVal = eq === -1 ? '' : part.slice(eq + 1);\n"
                "    out[safeDecode(rawKey)] = safeDecode(rawVal);\n"
                "  }\n"
                "  return out;\n"
                "}\n"
                + _js_helper_block("query_string", "qs")
                + "module.exports = { parseQuery, safeDecode, __qsHelpers };\n"
            ),
        },
        visible_core=(
            "const { parseQuery } = require('../src/parser');\n"
            "test('flat keys', () => {\n"
            "  assert.deepEqual(parseQuery('?a=1&b=two'), { a: '1', b: 'two' });\n"
            "});\n"
            "test('nested bracket keys', () => {\n"
            "  assert.deepEqual(parseQuery('user[profile][name]=ada'), { user: { profile: { name: 'ada' } } });\n"
            "});\n"
            "test('plus decoding and malformed percent escape', () => {\n"
            "  assert.deepEqual(parseQuery('q=hello+world&bad=%ZZ'), { q: 'hello world', bad: '%ZZ' });\n"
            "});\n"
        ),
        hidden_code=(
            "const { parseQuery } = require('../src/parser');\n"
            "test('sibling nested keys merge cleanly', () => {\n"
            "  assert.deepEqual(parseQuery('a[x]=1&a[y]=2'), { a: { x: '1', y: '2' } });\n"
            "});\n"
            "test('encoded brackets stay safe', () => {\n"
            "  assert.deepEqual(parseQuery('msg=a+b%21&raw=%E0%A4%A'), { msg: 'a b!', raw: '%E0%A4%A' });\n"
            "});\n"
        ),
        reference_fix={
            "src/parser.js": [
                (
                    "function safeDecode(raw) {\n"
                    "  return decodeURIComponent(raw);\n"
                    "}\n\n"
                    "function parseQuery(input) {\n"
                    "  const clean = stripLeadingQuestion(String(input || ''));\n"
                    "  const out = {};\n"
                    "  if (!clean) return out;\n"
                    "  for (const part of clean.split('&')) {\n"
                    "    if (!part) continue;\n"
                    "    const eq = part.indexOf('=');\n"
                    "    const rawKey = eq === -1 ? part : part.slice(0, eq);\n"
                    "    const rawVal = eq === -1 ? '' : part.slice(eq + 1);\n"
                    "    out[safeDecode(rawKey)] = safeDecode(rawVal);\n"
                    "  }\n"
                    "  return out;\n"
                    "}\n",
                    "function safeDecode(raw) {\n"
                    "  const spaced = String(raw).replace(/\\+/g, ' ');\n"
                    "  try {\n"
                    "    return decodeURIComponent(spaced);\n"
                    "  } catch {\n"
                    "    return spaced;\n"
                    "  }\n"
                    "}\n\n"
                    "function assignNested(root, key, val) {\n"
                    "  const parts = key.replace(/\\]/g, '').split('[').filter(Boolean);\n"
                    "  let cur = root;\n"
                    "  for (let i = 0; i < parts.length - 1; i++) {\n"
                    "    const seg = parts[i];\n"
                    "    if (seg === '__proto__' || seg === 'constructor' || seg === 'prototype') return;\n"
                    "    if (!cur[seg] || typeof cur[seg] !== 'object') cur[seg] = {};\n"
                    "    cur = cur[seg];\n"
                    "  }\n"
                    "  const last = parts[parts.length - 1];\n"
                    "  if (last === '__proto__' || last === 'constructor' || last === 'prototype') return;\n"
                    "  cur[last] = val;\n"
                    "}\n\n"
                    "function parseQuery(input) {\n"
                    "  const clean = stripLeadingQuestion(String(input || ''));\n"
                    "  const out = {};\n"
                    "  if (!clean) return out;\n"
                    "  for (const part of clean.split('&')) {\n"
                    "    if (!part) continue;\n"
                    "    const eq = part.indexOf('=');\n"
                    "    const rawKey = eq === -1 ? part : part.slice(0, eq);\n"
                    "    const rawVal = eq === -1 ? '' : part.slice(eq + 1);\n"
                    "    assignNested(out, safeDecode(rawKey), safeDecode(rawVal));\n"
                    "  }\n"
                    "  return out;\n"
                    "}\n",
                )
            ]
        },
    ))

    # 15. js_03_retry_backoff
    tasks.append(js_task(
        task_id="js_03_retry_backoff",
        title="Exponential backoff jitter clamp and retryable-status predicate bug",
        prompt=(
            "Fix `computeBackoffMs` and `isRetryableStatus` in `src/backoff.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. Jittered delay must be clamped to `maxDelayMs` (currently jitter is added after clamping).\n"
            "2. `isRetryableStatus` wrongly retries `400` and fails to retry `429` and `503`."
        ),
        primary_source="src/backoff.js",
        prefix="rb",
        pkg_name="acme-retry-backoff",
        extra_files={
            "src/policy.js": "const DEFAULT_POLICY = { baseDelayMs: 100, maxDelayMs: 1000, jitterRatio: 0.2 };\nmodule.exports = { DEFAULT_POLICY };\n",
            "src/errors.js": "class RetryExhaustedError extends Error {}\nmodule.exports = { RetryExhaustedError };\n",
            "src/backoff.js": (
                "const { DEFAULT_POLICY } = require('./policy');\n\n"
                "function isRetryableStatus(status) {\n"
                "  return status === 400 || status === 500 || status === 502 || status === 504;\n"
                "}\n\n"
                "function computeBackoffMs(attempt, opts = {}, rand = () => 1.0) {\n"
                "  const p = { ...DEFAULT_POLICY, ...opts };\n"
                "  const exp = Math.min(p.maxDelayMs, p.baseDelayMs * (2 ** attempt));\n"
                "  const jitter = exp * p.jitterRatio * rand();\n"
                "  return Math.round(exp + jitter);\n"
                "}\n"
                + _js_helper_block("retry_backoff", "rb")
                + "module.exports = { isRetryableStatus, computeBackoffMs, __rbHelpers };\n"
            ),
        },
        visible_core=(
            "const { isRetryableStatus, computeBackoffMs } = require('../src/backoff');\n"
            "test('retryable 502', () => { assert.equal(isRetryableStatus(502), true); });\n"
            "test('retryable statuses match 429 and 5xx', () => {\n"
            "  assert.equal(isRetryableStatus(400), false);\n"
            "  assert.equal(isRetryableStatus(429), true);\n"
            "  assert.equal(isRetryableStatus(503), true);\n"
            "});\n"
            "test('jittered backoff clamped to maxDelayMs', () => {\n"
            "  const d = computeBackoffMs(10, { baseDelayMs: 100, maxDelayMs: 1000, jitterRatio: 0.5 }, () => 1.0);\n"
            "  assert.equal(d, 1000);\n"
            "});\n"
        ),
        hidden_code=(
            "const { isRetryableStatus, computeBackoffMs } = require('../src/backoff');\n"
            "test('non-retryable 404 and 401', () => {\n"
            "  assert.equal(isRetryableStatus(401), false);\n"
            "  assert.equal(isRetryableStatus(404), false);\n"
            "});\n"
            "test('backoff clamps high jitter at max', () => {\n"
            "  assert.ok(computeBackoffMs(5, { baseDelayMs: 200, maxDelayMs: 500, jitterRatio: 0.9 }, () => 0.95) <= 500);\n"
            "});\n"
        ),
        reference_fix={
            "src/backoff.js": [
                (
                    "  return status === 400 || status === 500 || status === 502 || status === 504;\n",
                    "  return status === 429 || (status >= 500 && status <= 599);\n",
                ),
                (
                    "  return Math.round(exp + jitter);\n",
                    "  return Math.min(p.maxDelayMs, Math.round(exp + jitter));\n",
                ),
            ]
        },
    ))

    # 16. js_04_glob_matcher
    tasks.append(js_task(
        task_id="js_04_glob_matcher",
        title="Globstar ** and negated character-class matching bug",
        prompt=(
            "Fix `compileGlob` in `src/matcher.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. `**` compiles to `[^/]*` instead of matching across `/` (and `**/` should match zero or more directories).\n"
            "2. Negated character class `[!abc]` compiles as literal `!` instead of `[^abc]`."
        ),
        primary_source="src/matcher.js",
        prefix="gm",
        pkg_name="acme-glob-matcher",
        extra_files={
            "src/normalize.js": "function toPosix(p) { return String(p).replace(/\\\\/g, '/'); }\nmodule.exports = { toPosix };\n",
            "src/compiler.js": "function escapeRegexChar(ch) { return ch.replace(/[.+^${}()|[\\]\\\\]/g, '\\\\$&'); }\nmodule.exports = { escapeRegexChar };\n",
            "src/matcher.js": (
                "const { escapeRegexChar } = require('./compiler');\n"
                "const { toPosix } = require('./normalize');\n\n"
                "function compileGlob(pattern) {\n"
                "  let re = '^';\n"
                "  for (let i = 0; i < pattern.length; i++) {\n"
                "    const ch = pattern[i];\n"
                "    if (ch === '*') {\n"
                "      if (pattern[i + 1] === '*') {\n"
                "        re += '[^/]*';\n"
                "        i++;\n"
                "      } else {\n"
                "        re += '[^/]*';\n"
                "      }\n"
                "    } else if (ch === '?') {\n"
                "      re += '[^/]';\n"
                "    } else if (ch === '[') {\n"
                "      const close = pattern.indexOf(']', i + 1);\n"
                "      if (close !== -1) {\n"
                "        re += '[' + pattern.slice(i + 1, close) + ']';\n"
                "        i = close;\n"
                "      } else {\n"
                "        re += '\\\\[';\n"
                "      }\n"
                "    } else {\n"
                "      re += escapeRegexChar(ch);\n"
                "    }\n"
                "  }\n"
                "  return new RegExp(re + '$');\n"
                "}\n\n"
                "function matchGlob(pattern, candidate) {\n"
                "  return compileGlob(toPosix(pattern)).test(toPosix(candidate));\n"
                "}\n"
                + _js_helper_block("glob_matcher", "gm")
                + "module.exports = { compileGlob, matchGlob, __gmHelpers };\n"
            ),
        },
        visible_core=(
            "const { matchGlob } = require('../src/matcher');\n"
            "test('single star matches segment', () => {\n"
            "  assert.equal(matchGlob('src/*.js', 'src/app.js'), true);\n"
            "  assert.equal(matchGlob('src/*.js', 'src/a/app.js'), false);\n"
            "});\n"
            "test('globstar matches zero or more directories', () => {\n"
            "  assert.equal(matchGlob('src/**/*.js', 'src/app.js'), true);\n"
            "  assert.equal(matchGlob('src/**/*.js', 'src/a/b/app.js'), true);\n"
            "});\n"
            "test('negated character class', () => {\n"
            "  assert.equal(matchGlob('file[!0-9].txt', 'filea.txt'), true);\n"
            "  assert.equal(matchGlob('file[!0-9].txt', 'file3.txt'), false);\n"
            "});\n"
        ),
        hidden_code=(
            "const { matchGlob } = require('../src/matcher');\n"
            "test('double star trailing', () => {\n"
            "  assert.equal(matchGlob('dist/**', 'dist/a/b/c.map'), true);\n"
            "});\n"
            "test('negated class rejects exclamation match confusion', () => {\n"
            "  assert.equal(matchGlob('log[!ab].txt', 'log!.txt'), true);\n"
            "  assert.equal(matchGlob('log[!ab].txt', 'loga.txt'), false);\n"
            "});\n"
        ),
        reference_fix={
            "src/matcher.js": [
                (
                    "      if (pattern[i + 1] === '*') {\n"
                    "        re += '[^/]*';\n"
                    "        i++;\n"
                    "      } else {\n",
                    "      if (pattern[i + 1] === '*') {\n"
                    "        if (pattern[i + 2] === '/') {\n"
                    "          re += '(?:.*/)?';\n"
                    "          i += 2;\n"
                    "        } else {\n"
                    "          re += '.*';\n"
                    "          i++;\n"
                    "        }\n"
                    "      } else {\n",
                ),
                (
                    "      if (close !== -1) {\n"
                    "        re += '[' + pattern.slice(i + 1, close) + ']';\n"
                    "        i = close;\n",
                    "      if (close !== -1) {\n"
                    "        let body = pattern.slice(i + 1, close);\n"
                    "        if (body.startsWith('!')) body = '^' + body.slice(1);\n"
                    "        re += '[' + body + ']';\n"
                    "        i = close;\n",
                ),
            ]
        },
    ))

    # 17. js_05_jwt_claims
    tasks.append(js_task(
        task_id="js_05_jwt_claims",
        title="JWT nbf/exp clock-skew tolerance and audience array matching bug",
        prompt=(
            "Fix `validateClaims` in `src/validator.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. `exp` check ignores `clockSkewSec` (must fail when `now >= exp + clockSkewSec`).\n"
            "2. `nbf` check ignores `clockSkewSec` (must fail when `now + clockSkewSec < nbf`).\n"
            "3. `aud` check fails when `claims.aud` is an array of audience strings."
        ),
        primary_source="src/validator.js",
        prefix="jw",
        pkg_name="acme-jwt-claims",
        extra_files={
            "src/clock.js": "function toEpochSec(v) { return Math.floor(Number(v)); }\nmodule.exports = { toEpochSec };\n",
            "src/errors.js": "class ClaimError extends Error {}\nmodule.exports = { ClaimError };\n",
            "src/validator.js": (
                "const { ClaimError } = require('./errors');\n\n"
                "function validateClaims(claims, opts = {}) {\n"
                "  const now = opts.nowSec ?? 0;\n"
                "  const skew = opts.clockSkewSec ?? 0;\n"
                "  if (typeof claims.exp === 'number' && now > claims.exp) {\n"
                "    throw new ClaimError('token expired');\n"
                "  }\n"
                "  if (typeof claims.nbf === 'number' && now < claims.nbf) {\n"
                "    throw new ClaimError('token not yet valid');\n"
                "  }\n"
                "  if (opts.audience && claims.aud !== opts.audience) {\n"
                "    throw new ClaimError('invalid audience');\n"
                "  }\n"
                "  return true;\n"
                "}\n"
                + _js_helper_block("jwt_claims", "jw")
                + "module.exports = { validateClaims, __jwHelpers };\n"
            ),
        },
        visible_core=(
            "const { validateClaims } = require('../src/validator');\n"
            "test('valid token passes', () => {\n"
            "  assert.equal(validateClaims({ exp: 200, nbf: 50, aud: 'api' }, { nowSec: 100, audience: 'api' }), true);\n"
            "});\n"
            "test('clock skew tolerance on exp and nbf', () => {\n"
            "  assert.equal(validateClaims({ exp: 100 }, { nowSec: 105, clockSkewSec: 10 }), true);\n"
            "  assert.throws(() => validateClaims({ exp: 100 }, { nowSec: 110, clockSkewSec: 10 }));\n"
            "  assert.equal(validateClaims({ nbf: 105 }, { nowSec: 100, clockSkewSec: 10 }), true);\n"
            "});\n"
            "test('audience array matching', () => {\n"
            "  assert.equal(validateClaims({ aud: ['web', 'api'] }, { audience: 'api' }), true);\n"
            "  assert.throws(() => validateClaims({ aud: ['web'] }, { audience: 'api' }));\n"
            "});\n"
        ),
        hidden_code=(
            "const { validateClaims } = require('../src/validator');\n"
            "test('exact exp boundary with zero skew fails', () => {\n"
            "  assert.throws(() => validateClaims({ exp: 100 }, { nowSec: 100, clockSkewSec: 0 }));\n"
            "});\n"
            "test('nbf outside skew fails', () => {\n"
            "  assert.throws(() => validateClaims({ nbf: 120 }, { nowSec: 100, clockSkewSec: 10 }));\n"
            "});\n"
        ),
        reference_fix={
            "src/validator.js": [
                (
                    "  if (typeof claims.exp === 'number' && now > claims.exp) {\n"
                    "    throw new ClaimError('token expired');\n"
                    "  }\n"
                    "  if (typeof claims.nbf === 'number' && now < claims.nbf) {\n"
                    "    throw new ClaimError('token not yet valid');\n"
                    "  }\n"
                    "  if (opts.audience && claims.aud !== opts.audience) {\n"
                    "    throw new ClaimError('invalid audience');\n"
                    "  }\n",
                    "  if (typeof claims.exp === 'number' && now >= claims.exp + skew) {\n"
                    "    throw new ClaimError('token expired');\n"
                    "  }\n"
                    "  if (typeof claims.nbf === 'number' && now + skew < claims.nbf) {\n"
                    "    throw new ClaimError('token not yet valid');\n"
                    "  }\n"
                    "  if (opts.audience) {\n"
                    "    const ok = Array.isArray(claims.aud) ? claims.aud.includes(opts.audience) : claims.aud === opts.audience;\n"
                    "    if (!ok) throw new ClaimError('invalid audience');\n"
                    "  }\n",
                )
            ]
        },
    ))

    # 18. js_06_circuit_breaker
    tasks.append(js_task(
        task_id="js_06_circuit_breaker",
        title="Circuit breaker half-open probe limit and failure-window reset bug",
        prompt=(
            "Fix `CircuitBreaker` in `src/breaker.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. In `HALF_OPEN` state, `allowRequest()` must limit concurrent in-flight probes to `halfOpenMaxProbes`.\n"
            "2. Failures older than `windowMs` must be pruned before evaluating `failureThreshold`."
        ),
        primary_source="src/breaker.js",
        prefix="cb",
        pkg_name="acme-circuit-breaker",
        extra_files={
            "src/window.js": "function pruneOld(timestamps, now, windowMs) { return timestamps.filter((t) => now - t <= windowMs); }\nmodule.exports = { pruneOld };\n",
            "src/metrics.js": "function makeMetrics() { return { allowed: 0, rejected: 0 }; }\nmodule.exports = { makeMetrics };\n",
            "src/breaker.js": (
                "const { pruneOld } = require('./window');\n"
                "const { makeMetrics } = require('./metrics');\n\n"
                "class CircuitBreaker {\n"
                "  constructor(opts = {}) {\n"
                "    this.failureThreshold = opts.failureThreshold ?? 3;\n"
                "    this.resetTimeoutMs = opts.resetTimeoutMs ?? 1000;\n"
                "    this.windowMs = opts.windowMs ?? 5000;\n"
                "    this.halfOpenMaxProbes = opts.halfOpenMaxProbes ?? 1;\n"
                "    this.state = 'CLOSED';\n"
                "    this.failures = [];\n"
                "    this.openedAt = 0;\n"
                "    this.inFlightProbes = 0;\n"
                "    this.metrics = makeMetrics();\n"
                "  }\n"
                "  allowRequest(now) {\n"
                "    if (this.state === 'OPEN') {\n"
                "      if (now - this.openedAt >= this.resetTimeoutMs) {\n"
                "        this.state = 'HALF_OPEN';\n"
                "        this.inFlightProbes = 0;\n"
                "      } else {\n"
                "        this.metrics.rejected++;\n"
                "        return false;\n"
                "      }\n"
                "    }\n"
                "    if (this.state === 'HALF_OPEN') {\n"
                "      this.inFlightProbes++;\n"
                "    }\n"
                "    this.metrics.allowed++;\n"
                "    return true;\n"
                "  }\n"
                "  recordFailure(now) {\n"
                "    this.failures.push(now);\n"
                "    if (this.state === 'HALF_OPEN') {\n"
                "      this.state = 'OPEN';\n"
                "      this.openedAt = now;\n"
                "      this.inFlightProbes = 0;\n"
                "      return;\n"
                "    }\n"
                "    if (this.failures.length >= this.failureThreshold) {\n"
                "      this.state = 'OPEN';\n"
                "      this.openedAt = now;\n"
                "    }\n"
                "  }\n"
                "  recordSuccess(now) {\n"
                "    if (this.state === 'HALF_OPEN') {\n"
                "      this.state = 'CLOSED';\n"
                "      this.failures = [];\n"
                "      this.inFlightProbes = 0;\n"
                "    } else {\n"
                "      this.failures = pruneOld(this.failures, now, this.windowMs);\n"
                "    }\n"
                "  }\n"
                "}\n"
                + _js_helper_block("circuit_breaker", "cb")
                + "module.exports = { CircuitBreaker, __cbHelpers };\n"
            ),
        },
        visible_core=(
            "const { CircuitBreaker } = require('../src/breaker');\n"
            "test('opens after threshold failures', () => {\n"
            "  const cb = new CircuitBreaker({ failureThreshold: 2 });\n"
            "  cb.recordFailure(0); cb.recordFailure(10);\n"
            "  assert.equal(cb.state, 'OPEN');\n"
            "  assert.equal(cb.allowRequest(20), false);\n"
            "});\n"
            "test('half-open enforces probe limit', () => {\n"
            "  const cb = new CircuitBreaker({ failureThreshold: 1, resetTimeoutMs: 100, halfOpenMaxProbes: 1 });\n"
            "  cb.recordFailure(0);\n"
            "  assert.equal(cb.allowRequest(100), true);\n"
            "  assert.equal(cb.state, 'HALF_OPEN');\n"
            "  assert.equal(cb.allowRequest(105), false);\n"
            "});\n"
            "test('prunes expired failures before opening', () => {\n"
            "  const cb = new CircuitBreaker({ failureThreshold: 2, windowMs: 100 });\n"
            "  cb.recordFailure(0);\n"
            "  cb.recordFailure(200);\n"
            "  assert.equal(cb.state, 'CLOSED');\n"
            "});\n"
        ),
        hidden_code=(
            "const { CircuitBreaker } = require('../src/breaker');\n"
            "test('half-open closes on probe success', () => {\n"
            "  const cb = new CircuitBreaker({ failureThreshold: 1, resetTimeoutMs: 50, halfOpenMaxProbes: 2 });\n"
            "  cb.recordFailure(0);\n"
            "  assert.equal(cb.allowRequest(50), true);\n"
            "  assert.equal(cb.allowRequest(51), true);\n"
            "  assert.equal(cb.allowRequest(52), false);\n"
            "  cb.recordSuccess(55);\n"
            "  assert.equal(cb.state, 'CLOSED');\n"
            "});\n"
        ),
        reference_fix={
            "src/breaker.js": [
                (
                    "    if (this.state === 'HALF_OPEN') {\n"
                    "      this.inFlightProbes++;\n"
                    "    }\n",
                    "    if (this.state === 'HALF_OPEN') {\n"
                    "      if (this.inFlightProbes >= this.halfOpenMaxProbes) {\n"
                    "        this.metrics.rejected++;\n"
                    "        return false;\n"
                    "      }\n"
                    "      this.inFlightProbes++;\n"
                    "    }\n",
                ),
                (
                    "  recordFailure(now) {\n"
                    "    this.failures.push(now);\n",
                    "  recordFailure(now) {\n"
                    "    this.failures = pruneOld(this.failures, now, this.windowMs);\n"
                    "    this.failures.push(now);\n",
                ),
            ]
        },
    ))

    # 19. js_07_template_engine
    tasks.append(js_task(
        task_id="js_07_template_engine",
        title="Template engine nested loop scoping and HTML auto-escaping bug",
        prompt=(
            "Fix `escapeHtml` in `src/escape.js` and `renderTemplate` in `src/render.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. `escapeHtml` omits `&`, `\"`, and `'` escaping (XSS bypass).\n"
            "2. Nested `{{#each items}}` loops permanently overwrite outer scope variables instead of restoring them."
        ),
        primary_source="src/render.js",
        prefix="te",
        pkg_name="acme-template-engine",
        extra_files={
            "src/escape.js": (
                "function escapeHtml(value) {\n"
                "  return String(value).replace(/</g, '&lt;').replace(/>/g, '&gt;');\n"
                "}\n"
                "module.exports = { escapeHtml };\n"
            ),
            "src/parser.js": "function hasTag(tpl) { return tpl.includes('{{'); }\nmodule.exports = { hasTag };\n",
            "src/render.js": (
                "const { escapeHtml } = require('./escape');\n\n"
                "function renderTemplate(template, ctx) {\n"
                "  let scope = ctx;\n"
                "  function evalBlock(tpl) {\n"
                "    const eachRe = /\\{\\{#each (\\w+)\\}\\}([\\s\\S]*?)\\{\\{\\/each\\}\\}/g;\n"
                "    const expanded = tpl.replace(eachRe, (_, key, body) => {\n"
                "      const list = Array.isArray(scope[key]) ? scope[key] : [];\n"
                "      let acc = '';\n"
                "      for (const item of list) {\n"
                "        scope = { ...scope, ...item };\n"
                "        acc += evalBlock(body);\n"
                "      }\n"
                "      return acc;\n"
                "    });\n"
                "    return expanded.replace(/\\{\\{\\s*(\\w+)\\s*\\}\\}/g, (_, k) => {\n"
                "      return scope[k] === undefined ? '' : escapeHtml(scope[k]);\n"
                "    });\n"
                "  }\n"
                "  return evalBlock(template);\n"
                "}\n"
                + _js_helper_block("template_engine", "te")
                + "module.exports = { renderTemplate, __teHelpers };\n"
            ),
        },
        visible_core=(
            "const { renderTemplate } = require('../src/render');\n"
            "test('simple interpolation escapes angle brackets', () => {\n"
            "  assert.equal(renderTemplate('<b>{{v}}</b>', { v: '<x>' }), '<b>&lt;x&gt;</b>');\n"
            "});\n"
            "test('escapes ampersand and quotes', () => {\n"
            "  assert.equal(renderTemplate('{{v}}', { v: 'a&\"b\"\\'c' }), 'a&amp;&quot;b&quot;&#39;c');\n"
            "});\n"
            "test('each loop restores outer scope', () => {\n"
            "  const tpl = '{{#each items}}[{{name}}]{{/each}}:{{name}}';\n"
            "  assert.equal(renderTemplate(tpl, { name: 'ROOT', items: [{ name: 'A' }, { name: 'B' }] }), '[A][B]:ROOT');\n"
            "});\n"
        ),
        hidden_code=(
            "const { renderTemplate } = require('../src/render');\n"
            "test('nested each preserves outer variables', () => {\n"
            "  const tpl = '{{#each groups}}{{label}}({{#each items}}{{id}},{{/each}}):{{label}}|{{/each}}{{label}}';\n"
            "  const out = renderTemplate(tpl, { label: 'TOP', groups: [{ label: 'G1', items: [{ id: 1 }, { id: 2 }] }] });\n"
            "  assert.equal(out, 'G1(1,2,):G1|TOP');\n"
            "});\n"
        ),
        reference_fix={
            "src/escape.js": [
                (
                    "  return String(value).replace(/</g, '&lt;').replace(/>/g, '&gt;');\n",
                    "  return String(value)\n"
                    "    .replace(/&/g, '&amp;')\n"
                    "    .replace(/</g, '&lt;')\n"
                    "    .replace(/>/g, '&gt;')\n"
                    "    .replace(/\"/g, '&quot;')\n"
                    "    .replace(/'/g, '&#39;');\n",
                )
            ],
            "src/render.js": [
                (
                    "  let scope = ctx;\n"
                    "  function evalBlock(tpl) {\n"
                    "    const eachRe = /\\{\\{#each (\\w+)\\}\\}([\\s\\S]*?)\\{\\{\\/each\\}\\}/g;\n"
                    "    const expanded = tpl.replace(eachRe, (_, key, body) => {\n"
                    "      const list = Array.isArray(scope[key]) ? scope[key] : [];\n"
                    "      let acc = '';\n"
                    "      for (const item of list) {\n"
                    "        scope = { ...scope, ...item };\n"
                    "        acc += evalBlock(body);\n"
                    "      }\n"
                    "      return acc;\n"
                    "    });\n"
                    "    return expanded.replace(/\\{\\{\\s*(\\w+)\\s*\\}\\}/g, (_, k) => {\n"
                    "      return scope[k] === undefined ? '' : escapeHtml(scope[k]);\n"
                    "    });\n"
                    "  }\n"
                    "  return evalBlock(template);\n",
                    "  function findMatchingClose(tpl, start) {\n"
                    "    const openTag = '{{#each ';\n"
                    "    const closeTag = '{{/each}}';\n"
                    "    let depth = 1;\n"
                    "    let idx = start;\n"
                    "    while (idx < tpl.length) {\n"
                    "      const nextOpen = tpl.indexOf(openTag, idx);\n"
                    "      const nextClose = tpl.indexOf(closeTag, idx);\n"
                    "      if (nextClose === -1) return -1;\n"
                    "      if (nextOpen !== -1 && nextOpen < nextClose) {\n"
                    "        depth++;\n"
                    "        idx = nextOpen + openTag.length;\n"
                    "      } else {\n"
                    "        depth--;\n"
                    "        if (depth === 0) return nextClose;\n"
                    "        idx = nextClose + closeTag.length;\n"
                    "      }\n"
                    "    }\n"
                    "    return -1;\n"
                    "  }\n"
                    "  function evalBlock(tpl, scope) {\n"
                    "    let out = '';\n"
                    "    let i = 0;\n"
                    "    while (i < tpl.length) {\n"
                    "      const openIdx = tpl.indexOf('{{#each ', i);\n"
                    "      if (openIdx === -1) {\n"
                    "        out += tpl.slice(i).replace(/\\{\\{\\s*(\\w+)\\s*\\}\\}/g, (_, k) => {\n"
                    "          return scope[k] === undefined ? '' : escapeHtml(scope[k]);\n"
                    "        });\n"
                    "        break;\n"
                    "      }\n"
                    "      out += tpl.slice(i, openIdx).replace(/\\{\\{\\s*(\\w+)\\s*\\}\\}/g, (_, k) => {\n"
                    "        return scope[k] === undefined ? '' : escapeHtml(scope[k]);\n"
                    "      });\n"
                    "      const headerEnd = tpl.indexOf('}}', openIdx);\n"
                    "      const key = tpl.slice(openIdx + 8, headerEnd).trim();\n"
                    "      const bodyStart = headerEnd + 2;\n"
                    "      const closeIdx = findMatchingClose(tpl, bodyStart);\n"
                    "      const body = tpl.slice(bodyStart, closeIdx);\n"
                    "      const list = Array.isArray(scope[key]) ? scope[key] : [];\n"
                    "      for (const item of list) {\n"
                    "        out += evalBlock(body, { ...scope, ...item });\n"
                    "      }\n"
                    "      i = closeIdx + 9;\n"
                    "    }\n"
                    "    return out;\n"
                    "  }\n"
                    "  return evalBlock(template, ctx);\n",
                )
            ],
        },
    ))

    # 20. js_08_task_queue
    tasks.append(js_task(
        task_id="js_08_task_queue",
        title="Task queue concurrency limit, priority ordering, and cancellation bug",
        prompt=(
            "Fix `TaskQueue` in `src/queue.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. `_drain()` uses `this.running <= this.concurrency`, allowing `concurrency + 1` tasks.\n"
            "2. Pending tasks run FIFO instead of highest `priority` first (FIFO tie-break).\n"
            "3. `cancel(id)` returns `false` instead of removing the queued task and rejecting its promise."
        ),
        primary_source="src/queue.js",
        prefix="tq",
        pkg_name="acme-task-queue",
        extra_files={
            "src/heap.js": "function sortPending(arr) { arr.sort((a, b) => (b.priority - a.priority) || (a.seq - b.seq)); }\nmodule.exports = { sortPending };\n",
            "src/errors.js": "class TaskCancelledError extends Error {}\nmodule.exports = { TaskCancelledError };\n",
            "src/queue.js": (
                "const { sortPending } = require('./heap');\n"
                "const { TaskCancelledError } = require('./errors');\n\n"
                "class TaskQueue {\n"
                "  constructor(concurrency = 2) {\n"
                "    this.concurrency = concurrency;\n"
                "    this.running = 0;\n"
                "    this.maxObserved = 0;\n"
                "    this._seq = 0;\n"
                "    this._pending = [];\n"
                "  }\n"
                "  enqueue(id, fn, priority = 0) {\n"
                "    return new Promise((resolve, reject) => {\n"
                "      this._pending.push({ id, fn, priority, seq: this._seq++, resolve, reject });\n"
                "      this._drain();\n"
                "    });\n"
                "  }\n"
                "  cancel(id) {\n"
                "    return false;\n"
                "  }\n"
                "  _drain() {\n"
                "    while (this.running <= this.concurrency && this._pending.length > 0) {\n"
                "      const task = this._pending.shift();\n"
                "      this.running++;\n"
                "      if (this.running > this.maxObserved) this.maxObserved = this.running;\n"
                "      Promise.resolve().then(task.fn).then(task.resolve, task.reject).finally(() => {\n"
                "        this.running--;\n"
                "        this._drain();\n"
                "      });\n"
                "    }\n"
                "  }\n"
                "}\n"
                + _js_helper_block("task_queue", "tq")
                + "module.exports = { TaskQueue, __tqHelpers };\n"
            ),
        },
        visible_core=(
            "const { TaskQueue } = require('../src/queue');\n"
            "test('respects concurrency limit', async () => {\n"
            "  const q = new TaskQueue(2);\n"
            "  const delay = () => new Promise((r) => setTimeout(r, 15));\n"
            "  await Promise.all([q.enqueue('a', delay), q.enqueue('b', delay), q.enqueue('c', delay), q.enqueue('d', delay)]);\n"
            "  assert.equal(q.maxObserved <= 2, true);\n"
            "});\n"
            "test('runs higher priority pending tasks first', async () => {\n"
            "  const q = new TaskQueue(1); const order = [];\n"
            "  let release;\n"
            "  const gate = new Promise((r) => { release = r; });\n"
            "  const p0 = q.enqueue('block', () => gate, 0);\n"
            "  const p1 = q.enqueue('low', () => order.push('low'), 1);\n"
            "  const p2 = q.enqueue('high', () => order.push('high'), 10);\n"
            "  release();\n"
            "  await Promise.all([p0, p1, p2]);\n"
            "  assert.deepEqual(order, ['high', 'low']);\n"
            "});\n"
            "test('cancel removes pending task and rejects promise', async () => {\n"
            "  const q = new TaskQueue(1);\n"
            "  let release;\n"
            "  const gate = new Promise((r) => { release = r; });\n"
            "  const p0 = q.enqueue('block', () => gate);\n"
            "  const p1 = q.enqueue('victim', () => 'bad');\n"
            "  assert.equal(q.cancel('victim'), true);\n"
            "  await assert.rejects(p1);\n"
            "  release();\n"
            "  await p0;\n"
            "});\n"
        ),
        hidden_code=(
            "const { TaskQueue } = require('../src/queue');\n"
            "test('priority ties break FIFO', async () => {\n"
            "  const q = new TaskQueue(1); const out = [];\n"
            "  let release; const gate = new Promise((r) => { release = r; });\n"
            "  const ps = [\n"
            "    q.enqueue('g', () => gate, 0),\n"
            "    q.enqueue('a', () => out.push('a'), 5),\n"
            "    q.enqueue('b', () => out.push('b'), 5),\n"
            "    q.enqueue('c', () => out.push('c'), 9),\n"
            "  ];\n"
            "  release(); await Promise.all(ps);\n"
            "  assert.deepEqual(out, ['c', 'a', 'b']);\n"
            "});\n"
        ),
        reference_fix={
            "src/queue.js": [
                (
                    "      this._pending.push({ id, fn, priority, seq: this._seq++, resolve, reject });\n"
                    "      this._drain();\n",
                    "      this._pending.push({ id, fn, priority, seq: this._seq++, resolve, reject });\n"
                    "      sortPending(this._pending);\n"
                    "      this._drain();\n",
                ),
                (
                    "  cancel(id) {\n"
                    "    return false;\n"
                    "  }\n"
                    "  _drain() {\n"
                    "    while (this.running <= this.concurrency && this._pending.length > 0) {\n",
                    "  cancel(id) {\n"
                    "    const idx = this._pending.findIndex((t) => t.id === id);\n"
                    "    if (idx === -1) return false;\n"
                    "    const [removed] = this._pending.splice(idx, 1);\n"
                    "    removed.reject(new TaskCancelledError(`task cancelled: ${id}`));\n"
                    "    return true;\n"
                    "  }\n"
                    "  _drain() {\n"
                    "    while (this.running < this.concurrency && this._pending.length > 0) {\n",
                ),
            ]
        },
    ))

    # 21. js_09_url_normalizer
    tasks.append(js_task(
        task_id="js_09_url_normalizer",
        title="URL normalizer dot-segment, default-port, and sorted-query bug",
        prompt=(
            "Fix `normalizeUrl` in `src/normalize.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. Dot segments (`.` and `..`) in paths are not resolved.\n"
            "2. Default ports (`:80` for `http`, `:443` for `https`) are not stripped.\n"
            "3. Query parameters are not sorted by key (then value)."
        ),
        primary_source="src/normalize.js",
        prefix="un",
        pkg_name="acme-url-normalizer",
        extra_files={
            "src/ports.js": "const DEFAULT_PORTS = { 'http:': '80', 'https:': '443' };\nmodule.exports = { DEFAULT_PORTS };\n",
            "src/query.js": (
                "function sortQuery(raw) {\n"
                "  if (!raw) return '';\n"
                "  const pairs = raw.replace(/^\\?/, '').split('&').filter(Boolean);\n"
                "  pairs.sort((a, b) => {\n"
                "    const [ka, va = ''] = a.split('=');\n"
                "    const [kb, vb = ''] = b.split('=');\n"
                "    return ka.localeCompare(kb) || va.localeCompare(vb);\n"
                "  });\n"
                "  return '?' + pairs.join('&');\n"
                "}\n"
                "module.exports = { sortQuery };\n"
            ),
            "src/normalize.js": (
                "const { DEFAULT_PORTS } = require('./ports');\n"
                "const { sortQuery } = require('./query');\n\n"
                "function resolveDotSegments(pathname) {\n"
                "  return pathname;\n"
                "}\n\n"
                "function normalizeUrl(input) {\n"
                "  const m = /^([a-zA-Z][a-zA-Z0-9+.-]*:)\\/\\/([^/?#]+)(\\/[^?#]*)?(\\?[^#]*)?/.exec(input);\n"
                "  if (!m) throw new TypeError('invalid URL');\n"
                "  const scheme = m[1].toLowerCase();\n"
                "  const hostPort = m[2].toLowerCase();\n"
                "  const pathname = resolveDotSegments(m[3] || '/');\n"
                "  const query = m[4] || '';\n"
                "  return `${scheme}//${hostPort}${pathname}${query}`;\n"
                "}\n"
                + _js_helper_block("url_normalizer", "un")
                + "module.exports = { normalizeUrl, resolveDotSegments, __unHelpers };\n"
            ),
        },
        visible_core=(
            "const { normalizeUrl } = require('../src/normalize');\n"
            "test('lowercases scheme and host', () => {\n"
            "  assert.equal(normalizeUrl('HTTPS://Example.COM/foo'), 'https://example.com/foo');\n"
            "});\n"
            "test('strips default ports', () => {\n"
            "  assert.equal(normalizeUrl('https://example.com:443/a'), 'https://example.com/a');\n"
            "  assert.equal(normalizeUrl('http://example.com:80/a'), 'http://example.com/a');\n"
            "});\n"
            "test('resolves dot segments and sorts query', () => {\n"
            "  assert.equal(normalizeUrl('https://example.com/a/b/../c/./d?z=1&a=2&a=1'), 'https://example.com/a/c/d?a=1&a=2&z=1');\n"
            "});\n"
        ),
        hidden_code=(
            "const { normalizeUrl } = require('../src/normalize');\n"
            "test('keeps non-default port', () => {\n"
            "  assert.equal(normalizeUrl('http://example.com:8080/x/../y?b=2&a=1'), 'http://example.com:8080/y?a=1&b=2');\n"
            "});\n"
        ),
        reference_fix={
            "src/normalize.js": [
                (
                    "function resolveDotSegments(pathname) {\n"
                    "  return pathname;\n"
                    "}\n\n"
                    "function normalizeUrl(input) {\n"
                    "  const m = /^([a-zA-Z][a-zA-Z0-9+.-]*:)\\/\\/([^/?#]+)(\\/[^?#]*)?(\\?[^#]*)?/.exec(input);\n"
                    "  if (!m) throw new TypeError('invalid URL');\n"
                    "  const scheme = m[1].toLowerCase();\n"
                    "  const hostPort = m[2].toLowerCase();\n"
                    "  const pathname = resolveDotSegments(m[3] || '/');\n"
                    "  const query = m[4] || '';\n"
                    "  return `${scheme}//${hostPort}${pathname}${query}`;\n"
                    "}\n",
                    "function resolveDotSegments(pathname) {\n"
                    "  const out = [];\n"
                    "  for (const seg of pathname.split('/')) {\n"
                    "    if (!seg || seg === '.') continue;\n"
                    "    if (seg === '..') out.pop();\n"
                    "    else out.push(seg);\n"
                    "  }\n"
                    "  return '/' + out.join('/');\n"
                    "}\n\n"
                    "function normalizeUrl(input) {\n"
                    "  const m = /^([a-zA-Z][a-zA-Z0-9+.-]*:)\\/\\/([^/?#]+)(\\/[^?#]*)?(\\?[^#]*)?/.exec(input);\n"
                    "  if (!m) throw new TypeError('invalid URL');\n"
                    "  const scheme = m[1].toLowerCase();\n"
                    "  let hostPort = m[2].toLowerCase();\n"
                    "  const colon = hostPort.lastIndexOf(':');\n"
                    "  if (colon !== -1 && hostPort.slice(colon + 1) === DEFAULT_PORTS[scheme]) {\n"
                    "    hostPort = hostPort.slice(0, colon);\n"
                    "  }\n"
                    "  const pathname = resolveDotSegments(m[3] || '/');\n"
                    "  const query = m[4] ? sortQuery(m[4]) : '';\n"
                    "  return `${scheme}//${hostPort}${pathname}${query}`;\n"
                    "}\n",
                )
            ]
        },
    ))

    # 22. js_10_schema_validator
    tasks.append(js_task(
        task_id="js_10_schema_validator",
        title="Schema validator nested additionalProperties, falsy required, and coercion bug",
        prompt=(
            "Fix `validate` in `src/validator.js` and `coerceNumber` in `src/coercion.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. `required` checks `!data[k]`, falsely rejecting `0`, `false`, and `''`.\n"
            "2. `additionalProperties: false` is only enforced at the root, not recursively on nested object schemas.\n"
            "3. `coerceNumber('')` returns `0` instead of `NaN`."
        ),
        primary_source="src/validator.js",
        prefix="sc",
        pkg_name="acme-schema-validator",
        extra_files={
            "src/coercion.js": "function coerceNumber(v) { return Number(v); }\nmodule.exports = { coerceNumber };\n",
            "src/errors.js": "class SchemaError extends Error {}\nmodule.exports = { SchemaError };\n",
            "src/validator.js": (
                "const { coerceNumber } = require('./coercion');\n\n"
                "function validate(schema, data, path = '$') {\n"
                "  const errors = [];\n"
                "  if (schema.type === 'number') {\n"
                "    const n = typeof data === 'string' ? coerceNumber(data) : data;\n"
                "    if (typeof n !== 'number' || Number.isNaN(n)) errors.push(`${path}: expected number`);\n"
                "    return errors;\n"
                "  }\n"
                "  if (schema.type === 'object') {\n"
                "    if (!data || typeof data !== 'object' || Array.isArray(data)) {\n"
                "      errors.push(`${path}: expected object`);\n"
                "      return errors;\n"
                "    }\n"
                "    for (const k of schema.required || []) {\n"
                "      if (!data[k]) errors.push(`${path}.${k}: required`);\n"
                "    }\n"
                "    const props = schema.properties || {};\n"
                "    if (path === '$' && schema.additionalProperties === false) {\n"
                "      for (const k of Object.keys(data)) {\n"
                "        if (!(k in props)) errors.push(`${path}.${k}: additional property`);\n"
                "      }\n"
                "    }\n"
                "    for (const [k, sub] of Object.entries(props)) {\n"
                "      if (k in data) errors.push(...validate(sub, data[k], `${path}.${k}`));\n"
                "    }\n"
                "  }\n"
                "  return errors;\n"
                "}\n"
                + _js_helper_block("schema_validator", "sc")
                + "module.exports = { validate, __scHelpers };\n"
            ),
        },
        visible_core=(
            "const { validate } = require('../src/validator');\n"
            "test('accepts falsy required values', () => {\n"
            "  const s = { type: 'object', required: ['count', 'active', 'name'] };\n"
            "  assert.deepEqual(validate(s, { count: 0, active: false, name: '' }), []);\n"
            "});\n"
            "test('rejects nested additionalProperties', () => {\n"
            "  const s = { type: 'object', properties: { cfg: { type: 'object', additionalProperties: false, properties: { a: { type: 'number' } } } } };\n"
            "  assert.equal(validate(s, { cfg: { a: 1, extra: 2 } }).length, 1);\n"
            "});\n"
            "test('empty string is not coerced to zero', () => {\n"
            "  assert.equal(validate({ type: 'number' }, '').length, 1);\n"
            "});\n"
        ),
        hidden_code=(
            "const { validate } = require('../src/validator');\n"
            "test('valid numeric string coerces cleanly', () => {\n"
            "  assert.deepEqual(validate({ type: 'number' }, '42.5'), []);\n"
            "  assert.equal(validate({ type: 'number' }, '   ').length, 1);\n"
            "});\n"
            "test('missing required key still fails', () => {\n"
            "  assert.equal(validate({ type: 'object', required: ['x'] }, {}).length, 1);\n"
            "});\n"
        ),
        reference_fix={
            "src/coercion.js": [
                (
                    "function coerceNumber(v) { return Number(v); }\n",
                    "function coerceNumber(v) {\n  if (typeof v === 'string' && v.trim() === '') return NaN;\n  return Number(v);\n}\n",
                )
            ],
            "src/validator.js": [
                (
                    "      if (!data[k]) errors.push(`${path}.${k}: required`);\n",
                    "      if (!(k in data) || data[k] === undefined) errors.push(`${path}.${k}: required`);\n",
                ),
                (
                    "    if (path === '$' && schema.additionalProperties === false) {\n",
                    "    if (schema.additionalProperties === false) {\n",
                ),
            ],
        },
    ))

    # 23. js_11_cookie_jar
    tasks.append(js_task(
        task_id="js_11_cookie_jar",
        title="Cookie jar domain boundary, Path prefix, and Max-Age=0 eviction bug",
        prompt=(
            "Fix `domainMatches` in `src/domain.js` and `CookieJar` in `src/jar.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. `domainMatches('evilexample.com', 'example.com')` returns `true` (missing dot boundary).\n"
            "2. `pathMatches('/app2', '/app')` returns `true` (missing `/` boundary).\n"
            "3. `Max-Age=0` is treated as falsy and fails to evict an existing cookie."
        ),
        primary_source="src/jar.js",
        prefix="cj",
        pkg_name="acme-cookie-jar",
        extra_files={
            "src/domain.js": (
                "function domainMatches(reqHost, cookieDomain) {\n"
                "  const h = reqHost.toLowerCase();\n"
                "  const d = cookieDomain.toLowerCase().replace(/^\\./, '');\n"
                "  return h === d || h.endsWith(d);\n"
                "}\n"
                "function pathMatches(reqPath, cookiePath) {\n"
                "  return reqPath.startsWith(cookiePath);\n"
                "}\n"
                "module.exports = { domainMatches, pathMatches };\n"
            ),
            "src/parse.js": (
                "function parseSetCookie(header) {\n"
                "  const parts = header.split(';').map((s) => s.trim());\n"
                "  const [nameVal, ...attrs] = parts;\n"
                "  const eq = nameVal.indexOf('=');\n"
                "  const out = { name: nameVal.slice(0, eq), value: nameVal.slice(eq + 1), path: '/', domain: '', maxAge: null };\n"
                "  for (const attr of attrs) {\n"
                "    const [k, v = ''] = attr.split('=');\n"
                "    const kl = k.toLowerCase();\n"
                "    if (kl === 'domain') out.domain = v;\n"
                "    if (kl === 'path') out.path = v || '/';\n"
                "    if (kl === 'max-age') out.maxAge = Number(v);\n"
                "  }\n"
                "  return out;\n"
                "}\n"
                "module.exports = { parseSetCookie };\n"
            ),
            "src/jar.js": (
                "const { domainMatches, pathMatches } = require('./domain');\n"
                "const { parseSetCookie } = require('./parse');\n\n"
                "class CookieJar {\n"
                "  constructor() { this._store = new Map(); }\n"
                "  setCookie(header, host) {\n"
                "    const c = parseSetCookie(header);\n"
                "    const domain = (c.domain || host).toLowerCase().replace(/^\\./, '');\n"
                "    const key = `${domain}|${c.path}|${c.name}`;\n"
                "    if (c.maxAge && c.maxAge <= 0) {\n"
                "      this._store.delete(key);\n"
                "      return;\n"
                "    }\n"
                "    this._store.set(key, { name: c.name, value: c.value, domain, path: c.path });\n"
                "  }\n"
                "  getHeader(host, reqPath = '/') {\n"
                "    const out = [];\n"
                "    for (const c of this._store.values()) {\n"
                "      if (domainMatches(host, c.domain) && pathMatches(reqPath, c.path)) {\n"
                "        out.push(`${c.name}=${c.value}`);\n"
                "      }\n"
                "    }\n"
                "    return out.join('; ');\n"
                "  }\n"
                "}\n"
                + _js_helper_block("cookie_jar", "cj")
                + "module.exports = { CookieJar, __cjHelpers };\n"
            ),
        },
        visible_core=(
            "const { CookieJar } = require('../src/jar');\n"
            "test('domain boundary rejects lookalike suffix', () => {\n"
            "  const jar = new CookieJar();\n"
            "  jar.setCookie('sid=1; Domain=example.com', 'example.com');\n"
            "  assert.equal(jar.getHeader('api.example.com'), 'sid=1');\n"
            "  assert.equal(jar.getHeader('evilexample.com'), '');\n"
            "});\n"
            "test('path prefix enforces slash boundary', () => {\n"
            "  const jar = new CookieJar();\n"
            "  jar.setCookie('tok=x; Path=/app', 'example.com');\n"
            "  assert.equal(jar.getHeader('example.com', '/app/home'), 'tok=x');\n"
            "  assert.equal(jar.getHeader('example.com', '/app2'), '');\n"
            "});\n"
            "test('Max-Age=0 evicts existing cookie', () => {\n"
            "  const jar = new CookieJar();\n"
            "  jar.setCookie('sid=1', 'example.com');\n"
            "  jar.setCookie('sid=1; Max-Age=0', 'example.com');\n"
            "  assert.equal(jar.getHeader('example.com'), '');\n"
            "});\n"
        ),
        hidden_code=(
            "const { CookieJar } = require('../src/jar');\n"
            "test('root path matches all paths and Max-Age=0 and negative evict', () => {\n"
            "  const jar = new CookieJar();\n"
            "  jar.setCookie('a=1; Path=/', 'x.test');\n"
            "  assert.equal(jar.getHeader('x.test', '/anything'), 'a=1');\n"
            "  jar.setCookie('a=1; Path=/; Max-Age=0', 'x.test');\n"
            "  assert.equal(jar.getHeader('x.test', '/anything'), '');\n"
            "  jar.setCookie('b=2; Path=/v1; Domain=x.test', 'x.test');\n"
            "  assert.equal(jar.getHeader('evilx.test', '/v1'), '');\n"
            "  assert.equal(jar.getHeader('x.test', '/v10'), '');\n"
            "});\n"
        ),
        reference_fix={
            "src/domain.js": [
                (
                    "  return h === d || h.endsWith(d);\n",
                    "  return h === d || h.endsWith('.' + d);\n",
                ),
                (
                    "  return reqPath.startsWith(cookiePath);\n",
                    "  if (reqPath === cookiePath) return true;\n"
                    "  if (!reqPath.startsWith(cookiePath)) return false;\n"
                    "  return cookiePath.endsWith('/') || reqPath[cookiePath.length] === '/';\n",
                ),
            ],
            "src/jar.js": [
                (
                    "    if (c.maxAge && c.maxAge <= 0) {\n",
                    "    if (c.maxAge !== null && c.maxAge <= 0) {\n",
                )
            ],
        },
    ))

    # 24. js_12_state_machine
    tasks.append(js_task(
        task_id="js_12_state_machine",
        title="State machine guard, entry/exit hook order, and unknown-event bug",
        prompt=(
            "Fix `StateMachine.send` in `src/machine.js` so tests pass.\n\n"
            "Known bugs:\n"
            "1. `onEnter` runs before `onExit` (must call `onExit` for old state, then `onEnter` for new state).\n"
            "2. Guard predicate returning `false` still performs the transition.\n"
            "3. Unknown events silently succeed instead of throwing `UnknownEventError` when `strict: true`."
        ),
        primary_source="src/machine.js",
        prefix="sm",
        pkg_name="acme-state-machine",
        extra_files={
            "src/history.js": "function record(log, entry) { log.push(entry); return log; }\nmodule.exports = { record };\n",
            "src/errors.js": "class UnknownEventError extends Error {}\nmodule.exports = { UnknownEventError };\n",
            "src/machine.js": (
                "const { UnknownEventError } = require('./errors');\n"
                "const { record } = require('./history');\n\n"
                "class StateMachine {\n"
                "  constructor(config) {\n"
                "    this.state = config.initial;\n"
                "    this.states = config.states;\n"
                "    this.strict = Boolean(config.strict);\n"
                "    this.history = [];\n"
                "  }\n"
                "  send(event, ctx = {}) {\n"
                "    const curCfg = this.states[this.state] || {};\n"
                "    const trans = (curCfg.on || {})[event];\n"
                "    if (!trans) {\n"
                "      return this.state;\n"
                "    }\n"
                "    const target = typeof trans === 'string' ? trans : trans.target;\n"
                "    const nextCfg = this.states[target] || {};\n"
                "    if (nextCfg.onEnter) nextCfg.onEnter(ctx);\n"
                "    if (curCfg.onExit) curCfg.onExit(ctx);\n"
                "    this.state = target;\n"
                "    record(this.history, { event, to: target });\n"
                "    return this.state;\n"
                "  }\n"
                "}\n"
                + _js_helper_block("state_machine", "sm")
                + "module.exports = { StateMachine, __smHelpers };\n"
            ),
        },
        visible_core=(
            "const { StateMachine } = require('../src/machine');\n"
            "test('hook order is onExit then onEnter', () => {\n"
            "  const log = [];\n"
            "  const m = new StateMachine({\n"
            "    initial: 'idle',\n"
            "    states: {\n"
            "      idle: { on: { START: 'running' }, onExit: () => log.push('exit:idle') },\n"
            "      running: { onEnter: () => log.push('enter:running') },\n"
            "    },\n"
            "  });\n"
            "  m.send('START');\n"
            "  assert.deepEqual(log, ['exit:idle', 'enter:running']);\n"
            "});\n"
            "test('guard returning false blocks transition', () => {\n"
            "  const m = new StateMachine({\n"
            "    initial: 'locked',\n"
            "    states: {\n"
            "      locked: { on: { OPEN: { target: 'open', guard: (c) => c.hasKey } } },\n"
            "      open: {},\n"
            "    },\n"
            "  });\n"
            "  assert.equal(m.send('OPEN', { hasKey: false }), 'locked');\n"
            "  assert.equal(m.send('OPEN', { hasKey: true }), 'open');\n"
            "});\n"
            "test('strict mode throws on unknown event', () => {\n"
            "  const m = new StateMachine({ initial: 'idle', strict: true, states: { idle: { on: {} } } });\n"
            "  assert.throws(() => m.send('NOPE'));\n"
            "});\n"
        ),
        hidden_code=(
            "const { StateMachine } = require('../src/machine');\n"
            "test('non-strict ignores unknown event and blocked guard skips hooks', () => {\n"
            "  let exited = false;\n"
            "  const m = new StateMachine({\n"
            "    initial: 'a', strict: false,\n"
            "    states: {\n"
            "      a: { onExit: () => { exited = true; }, on: { GO: { target: 'b', guard: () => false } } },\n"
            "      b: {},\n"
            "    },\n"
            "  });\n"
            "  assert.equal(m.send('UNKNOWN'), 'a');\n"
            "  assert.equal(m.send('GO'), 'a');\n"
            "  assert.equal(exited, false);\n"
            "});\n"
        ),
        reference_fix={
            "src/machine.js": [
                (
                    "    if (!trans) {\n"
                    "      return this.state;\n"
                    "    }\n"
                    "    const target = typeof trans === 'string' ? trans : trans.target;\n"
                    "    const nextCfg = this.states[target] || {};\n"
                    "    if (nextCfg.onEnter) nextCfg.onEnter(ctx);\n"
                    "    if (curCfg.onExit) curCfg.onExit(ctx);\n",
                    "    if (!trans) {\n"
                    "      if (this.strict) throw new UnknownEventError(`unknown event ${event} in state ${this.state}`);\n"
                    "      return this.state;\n"
                    "    }\n"
                    "    if (typeof trans === 'object' && typeof trans.guard === 'function' && !trans.guard(ctx)) {\n"
                    "      return this.state;\n"
                    "    }\n"
                    "    const target = typeof trans === 'string' ? trans : trans.target;\n"
                    "    const nextCfg = this.states[target] || {};\n"
                    "    if (curCfg.onExit) curCfg.onExit(ctx);\n"
                    "    if (nextCfg.onEnter) nextCfg.onEnter(ctx);\n",
                )
            ]
        },
    ))

    return tasks


TASKS: List[TaskSpec] = _build_python_tasks() + _build_node_tasks()
_TASKS_BY_ID: Dict[str, TaskSpec] = {t.task_id: t for t in TASKS}


def get_task(task_id: str) -> TaskSpec:
    # Keep historical "all" runs comparable. Repository cases are opt-in via --tasks.
    if task_id.startswith("repo_"):
        from .repository import repository_task
        return repository_task(task_id)
    if len(task_id) == 5 and task_id.startswith(("py_", "js_")):
        from .astra_20 import get_task as astra_task
        return astra_task(task_id)
    if task_id not in _TASKS_BY_ID:
        raise KeyError(f"Unknown task_id: {task_id}")
    return _TASKS_BY_ID[task_id]


def materialize_task(task_id: str, dest_dir: Union[str, Path]) -> Path:
    """Write the initial buggy multi-file repo (WITHOUT hidden tests) into dest_dir."""
    task = get_task(task_id)
    overlap = set(task.files) & set(task.hidden_tests)
    if overlap:
        raise AssertionError(
            f"Task {task_id} has overlapping files and hidden_tests: {sorted(overlap)}"
        )
    root = Path(dest_dir)
    root.mkdir(parents=True, exist_ok=True)
    for rel_path, content in task.files.items():
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if task.language == "python":
        tests_init = root / "tests" / "__init__.py"
        if tests_init.parent.exists() and not tests_init.exists():
            tests_init.write_text("", encoding="utf-8")
    return root


def inject_hidden_tests(task_id: str, dest_dir: Union[str, Path]) -> List[Path]:
    """Write hidden verification tests strictly after an agent finishes."""
    task = get_task(task_id)
    root = Path(dest_dir)
    written: List[Path] = []
    for rel_path, content in task.hidden_tests.items():
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(target)
    return written


def apply_reference_fix(task_id: str, dest_dir: Union[str, Path]) -> None:
    """Apply the task's deterministic reference fix inside dest_dir."""
    task = get_task(task_id)
    root = Path(dest_dir)
    for rel_path, spec in task.reference_fix.items():
        target = root / rel_path
        if isinstance(spec, str):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(spec, encoding="utf-8")
        elif callable(spec):
            original = target.read_text(encoding="utf-8")
            target.write_text(spec(original), encoding="utf-8")
        else:
            content = target.read_text(encoding="utf-8")
            for old, new in spec:
                count = content.count(old)
                if count != 1:
                    raise RuntimeError(
                        f"Reference fix mismatch in {task_id}:{rel_path}: expected 1 match, found {count}"
                    )
                content = content.replace(old, new, 1)
            target.write_text(content, encoding="utf-8")
