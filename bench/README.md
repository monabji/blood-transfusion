# TRANSFUSION Benchmark Harness (`bench/`)

Reproducible benchmark suite for **Phase 5**: latency/memory/footprint vs. Node.js and Python, prompt-cache prefix integrity, end-to-end coding-agent A/B evaluation, SVG chart rendering, and Markdown report generation.

All visualization and reporting scripts use **Python 3 stdlib only** (no `matplotlib`, `numpy`, or third-party packages).

## Directory Layout

| Path | Purpose |
| :--- | :--- |
| `generate_corpus.py` | Generates the 500-payload synthetic/realistic corpus (`10 KB` → `2 MB`) across logs, dedup, junk, slicer, tools, mixed, and passthrough categories. |
| `generate_trajectory_15turn.py` | Generates the deterministic 15-turn Anthropic `cache_control` trajectory fixture. |
| `verify_parity.py` | Verifies byte-identical compression output parity across Blood, Node.js, and Python. |
| `run_microbench.py` | **Benchmark 1:** Compares Blood vs. Node.js vs. Python (`p50`/`p95`/`p99` µs, Peak RSS via `VmHWM` + `wait4`, binary/runtime sizes, pass attribution). |
| `run_cache_audit.py` | **Benchmark 2:** Part A deterministic 15-turn prefix audit (with turn-8 SQLite restart & naive baseline contrast) + Part B live server-side KV cache audit. |
| `run_agent_eval.py` | **Benchmark 3:** 24-task / 72-run A/B coding-agent eval (`passthrough` vs. `safe` vs. `balanced`) measuring Pass@1, tokens, failed `Edit` rate, TTFT, wall time, and billed vs. list-rate equiv. USD. |
| `render_charts.py` | Pure-Python SVG renderer producing `latency_comparison.svg`, `cache_integrity.svg`, `agent_ab_eval.svg`, and `pass_attribution.svg`. |
| `generate_report.py` | Deterministic report generator producing `bench/RESULTS.md` directly from raw JSON/CSV artifacts (zero hardcoded numbers). |
| `ref_node/` | Node.js reference implementation of all 5 compression passes + tests. |
| `ref_python/` | Python reference implementation of all 5 compression passes + tests. |
| `tasks/` | 24 reproducible coding tasks (visible + hidden verification tests). |
| `fixtures/` | Committed sample corpus and 15-turn Anthropic trajectory fixtures. |
| `results/` | Raw JSON/CSV benchmark outputs (`bench1_*`, `bench2_*`, `bench3_*`). |

## Prerequisites

- Release Blood binary built at `./transfusion`:
  ```bash
  blood build --release -o ./transfusion
  ```
- Python 3 (stdlib only) for harness, charts, and report generation.
- Node.js (for Benchmark 1 Node comparison and JS coding tasks in Benchmark 3).
- For live runs: `opencode` (with NVIDIA NIM credentials) or `claude` CLI / `ANTHROPIC_API_KEY`.

## Running the Benchmarks

### Benchmark 1 — Microbenchmark (Blood vs. Node.js vs. Python)
```bash
python3 bench/generate_corpus.py --out bench/data/corpus_500.jsonl
python3 bench/verify_parity.py
python3 bench/run_microbench.py \
  --out-json bench/results/bench1_microbench.json \
  --out-buckets-csv bench/results/bench1_latency_by_bucket.csv \
  --out-attribution-csv bench/results/bench1_pass_attribution.csv
```

### Benchmark 2 — Prompt-Cache Integrity Audit
```bash
# Offline deterministic 15-turn prefix check only (no API calls)
python3 bench/run_cache_audit.py --skip-live

# Live audit via OpenCode / NVIDIA NIM
python3 bench/run_cache_audit.py --driver opencode-nvidia

# Live audit via Anthropic API (isolated dir so main bench2_cache_audit.json is not overwritten)
python3 bench/run_cache_audit.py --driver anthropic-http --results-dir /tmp/tf_anthropic_audit
cp /tmp/tf_anthropic_audit/bench2_cache_audit.json bench/results/bench2_cache_audit_anthropic.json
```

### Benchmark 3 — End-to-End Agent Quality A/B Eval
```bash
# NVIDIA NIM via OpenCode
python3 bench/run_agent_eval.py --driver opencode-nvidia --concurrency 2 --resume

# Live Anthropic via Claude Code
python3 bench/run_agent_eval.py --driver claude --concurrency 2 --resume
```

### Rendering Charts & Report
```bash
python3 bench/render_charts.py --results-dir bench/results --out-dir bench/charts
python3 bench/generate_report.py \
  --results-dir bench/results \
  --out bench/RESULTS.md \
  --charts-dir bench/charts
```
Both scripts auto-detect `bench/results/bench2_cache_audit_anthropic.json` if present (or accept `--anthropic-audit <path>`).

## Replaying Your Own Recorded Sessions

If you captured local traffic using `transfusion --record`, you can replay it directly through the compression pipeline without making upstream API calls:

```bash
./transfusion bench replay --from-db ~/.transfusion/transfusion.sqlite --mode balanced
```

## Security & Honesty Notes

- Never commit API keys, `*.sqlite` databases, or raw session traces.
- Reports separate provider-reported `actual_billed_usd` (e.g., `$0.00` on free/dev tiers) from list-rate equivalents (`equiv_sonnet4_usd`, `equiv_gpt41_usd`).
- All benchmark numbers, deltas, and caveats in `RESULTS.md` and `charts/*.svg` are computed dynamically from the raw files in `bench/results/`.
