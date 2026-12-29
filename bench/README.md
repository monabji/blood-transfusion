# TRANSFUSION Benchmark Harness (`bench/`)

**Canonical report:** [`../BENCHMARKS.md`](../BENCHMARKS.md) (auto-generated from `bench/results/` by `bench/update_benchmarks.py`). Legacy per-experiment reports are preserved in [`archive/`](archive/).

Reproducible benchmark suite for **TRANSFUSION**: live paired v3 A/B coding evaluations, latency/memory/footprint vs. Node.js and Python, prompt-cache prefix integrity, end-to-end coding-agent A/B evaluation, SVG chart rendering, and Markdown report generation.

All visualization and reporting scripts use **Python 3 stdlib only** (no `matplotlib`, `numpy`, or third-party packages).

> [!WARNING]
> **Do not quote the checked-in Benchmark 2C (live Anthropic cache audit) costs as savings.** That run used `--tools Read`, which made Claude Code send every MCP tool schema upfront, so its baseline was inflated. The costs stored in `bench2_cache_audit_anthropic.json` and `bench2_cache_turns_anthropic.csv` also ignore Haiku 5.5's higher price for prompts over 100,000 tokens. The raw files are kept as recorded. [`archive/RESULTS.md`](archive/RESULTS.md) shows the recomputed costs, and `run_cache_audit.py` was rerun with normal tools. The [follow-up](archive/PHASE5-FOLLOWUP.md) reports unequal starting cache warmth and a separate paired coding evaluation.

## Canonical Report & v3 Paired A/B Harness

### Refreshing `../BENCHMARKS.md` (`update_benchmarks.py`)
```bash
# Deterministic offline regeneration from bench/results/ (default --out BENCHMARKS.md)
python3 bench/update_benchmarks.py

# Refresh release bench-spike timings and append an optimization changelog entry
python3 bench/update_benchmarks.py --run-bench-spike --binary ./transfusion --log-run "description of change"

# Refresh local aggregate spend audit snapshot (aggregates only; no prompts/keys)
python3 bench/update_benchmarks.py --run-audit --binary ./transfusion
```
`update_benchmarks.py` reads `bench/results/v3_live_ab_*.jsonl`, `v3_bench_spike.json` (falling back to `phase5-followup/spike.txt`), `v3_audit_snapshot.json`, `run_changelog.jsonl`, and historical artifacts to deterministically write `../BENCHMARKS.md`.

### Running v3 Live Paired A/B Coding Benchmarks (`run_v3_ab.py`)
```bash
# Claude Sonnet 5.6 (treatment arm adds --autocompact 193000)
python3 bench/run_v3_ab.py --model sonnet --binary ./transfusion --update-benchmarks

# OpenCode models (flash-free, ember-free, gemini-helium; treatment arm applies OpenCode v2 tuning)
python3 bench/run_v3_ab.py --model flash-free --limit 4 --resume --update-benchmarks
```
- Supports `--model sonnet|flash-free|ember-free|gemini-helium`, `--tasks`, `--limit`, `--timeout`, `--resume`, `--out`, and `--update-benchmarks`.
- Alternates arm order (`vanilla` vs. `transfusion`) per task to reduce cache-warmth order bias.
- Verifies every attempt against visible tests, hidden tests, and anti-tamper checks on a fresh repo copy.
- Writes **numeric telemetry only** (zero prompts, code, or credentials) to `bench/results/v3_live_ab_<model>.jsonl`.

## Directory Layout

| Path | Purpose |
| :--- | :--- |
| `update_benchmarks.py` | Deterministic generator for the canonical [`../BENCHMARKS.md`](../BENCHMARKS.md) report; optionally captures `--run-bench-spike`, `--run-audit`, and `--log-run`. |
| `run_v3_ab.py` | Live paired A/B coding-task harness (`sonnet`, `flash-free`, `ember-free`, `gemini-helium`) with alternating arm order, visible/hidden/anti-tamper verification, and numeric-only JSONL output. |
| `test_update_benchmarks.py` | Offline unit tests for `update_benchmarks.py` and `run_v3_ab.py` (determinism, parsing, aggregation, CLI/catalog helpers). |
| `archive/` | 16 archived legacy per-experiment markdown reports consolidated into [`../BENCHMARKS.md`](../BENCHMARKS.md). |
| `generate_corpus.py` | Generates the 500-payload synthetic/realistic corpus (`10 KB` → `2 MB`) across logs, dedup, junk, slicer, tools, mixed, and passthrough categories. |
| `generate_trajectory_15turn.py` | Generates the deterministic 15-turn Anthropic `cache_control` trajectory fixture. |
| `generate_trajectory_adaptive.py` | Generates the 8-turn repair session for the offline adaptive replay. `--min-bytes` grows it for latency runs. |
| `verify_parity.py` | Verifies byte-identical compression output parity across Blood, Node.js, and Python. |
| `run_microbench.py` | **Benchmark 1:** Compares Blood vs. Node.js vs. Python (`p50`/`p95`/`p99` µs, Peak RSS via `VmHWM` + `wait4`, binary/runtime sizes, pass attribution). |
| `run_cache_audit.py` | **Benchmark 2:** Part A deterministic 15-turn prefix audit (with turn-8 SQLite restart & naive baseline contrast) + Part B live server-side KV cache audit. With `--driver claude` it loads tools normally, adds a no-proxy `direct` arm and primes every arm first. |
| `run_prefix_audit.py` | Compares any Claude Code arms with chosen `--tools`, binary and mode, and lists what fills the first request. |
| `run_agent_eval.py` | **Benchmark 3:** 24-task / 96-run coding-agent eval (`passthrough`, `safe`, `balanced`, `aggressive`) measuring Pass@1, tokens, failed `Edit` rate, TTFT, wall time, retries, and usage-priced cost. |
| `run_growth_bench.py` | **Benchmark 4:** Sessions of 100 KiB to 2 MiB that grow a little each turn. Reports cold and warm turns apart, and checks an older binary sends the same bytes. |
| `run_session_rss.py` | **Benchmark 4:** Memory and latency of the real proxy with 8 and 16 concurrent ~2 MiB sessions, against a local stand-in upstream. |
| `bill_breakdown.py` | Splits recorded Claude Haiku 5.5 cost into input, cache read, cache write and output, from the Benchmark 2C and 3 CSVs. Offline. |
| `render_charts.py` | Pure-Python SVG renderer producing `latency_comparison.svg`, `cache_integrity.svg`, `agent_ab_eval.svg`, `pass_attribution.svg`, and `growth_cold_warm.svg`. |
| `generate_report.py` | Deterministic report generator producing `bench/RESULTS.md` directly from raw JSON/CSV artifacts (zero hardcoded numbers). |
| `ref_node/` | Node.js reference implementation of all 5 compression passes + tests. |
| `ref_python/` | Python reference implementation of all 5 compression passes + tests. |
| `tasks/` | 24 reproducible coding tasks (visible + hidden verification tests). |
| `fixtures/` | Committed sample corpus and 15-turn Anthropic trajectory fixtures. |
| `results/` | Raw JSON/CSV benchmark outputs (`bench1_*`, `bench2_*`, `bench3_*`, `bench4_*`). |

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

#### Corpus reproducibility

`generate_corpus.py` with the default seed rebuilds the exact corpus behind the published results from a clean clone. The "mixed" payloads embed real repo files, so those files are pinned as snapshots from commit `2167481` in `fixtures/corpus_sources/`. Later edits to the live files do not change the corpus.

`fixtures/corpus_500.manifest.json` holds the corpus SHA-256 and one SHA-256 per payload (the JSONL line without its newline).

- The generator checks its output against the manifest. On a mismatch it lists the differing payloads, exits with an error and leaves any existing corpus in place. Other seeds are not checked.
- `run_microbench.py` records `corpus_sha256` and `corpus_matches_manifest` in its JSON, and warns when the corpus does not match. Results recorded before this check was added do not have these fields.

### Benchmark 2 — Prompt-Cache Integrity Audit
```bash
# Offline deterministic 15-turn prefix check, all four modes (no API calls)
python3 bench/run_cache_audit.py --skip-live

# Live audit via Claude Code. The separate directory keeps the offline files intact.
# Without --include-aggressive only direct, passthrough, safe and balanced run.
python3 bench/run_cache_audit.py --driver claude --include-aggressive --results-dir /tmp/tf_anthropic_audit
cp /tmp/tf_anthropic_audit/bench2_cache_audit.json bench/results/bench2_cache_audit_anthropic.json
cp /tmp/tf_anthropic_audit/bench2_cache_turns.csv bench/results/bench2_cache_turns_anthropic.csv
cp /tmp/tf_anthropic_audit/bench2_cache_requests.json bench/results/bench2_cache_requests_anthropic.json

# Optional live audit via OpenCode / NVIDIA NIM (overwrites the unsuffixed files)
python3 bench/run_cache_audit.py --driver opencode-nvidia --include-aggressive
```
`--driver anthropic-http` sends the trajectory directly to the Messages API and needs `ANTHROPIC_API_KEY`.

### Benchmark 3 — End-to-End Agent Quality A/B Eval
```bash
# Live Anthropic via Claude Code. --modes defaults to the first three modes only.
python3 bench/run_agent_eval.py --driver claude \
  --modes passthrough,safe,balanced,aggressive --concurrency 3
```
Add `--resume` to continue an interrupted run. For a fresh run, point `--jsonl`, `--out-json` and `--out-csv` at a new directory so old rows are not reused.

### Benchmark 4 — Growing Sessions, Cold vs. Warm
```bash
# --baseline-bin is optional: a release build of an older commit to compare against
python3 bench/run_growth_bench.py --baseline-bin /tmp/transfusion-before \
  --out-json bench/results/bench4_growth.json
python3 bench/run_session_rss.py --baseline-bin /tmp/transfusion-before \
  --out-json bench/results/bench4_session_rss.json
```
Both scripts hold `/tmp/transfusion-bench.lock` while timing. Warm numbers describe later turns of a session that is still in memory. Never quote them as overall latency.

### Cost by Token Type
```bash
python3 bench/bill_breakdown.py \
  --turns bench/results/bench2_cache_turns_anthropic.csv \
  --requests bench/results/bench2_cache_requests_anthropic.json \
  --eval bench/results/bench3_agent_eval.csv
```
The script reads rates from `src/metrics/pricing.blood`. It reprices the cache audit from per-request tokens, and exits with an error if usage or recorded eval totals do not reconcile.

### Rendering Charts & Report
```bash
python3 bench/render_charts.py --results-dir bench/results --out-dir bench/charts
python3 bench/generate_report.py \
  --results-dir bench/results \
  --out bench/RESULTS.md \
  --charts-dir bench/charts
```
Both scripts auto-detect `bench/results/bench2_cache_audit_anthropic.json` if present (or accept `--anthropic-audit <path>`). The report includes the token-type cost tables, cost and time including retries, and a table of targets met and missed.

## Provenance of the Checked-In Live Results

- **Model and driver:** `claude-haiku-5-5` through Claude Code, one run on 2026-12-27.
- **Build:** the live runs used a release build of commit `2e2204d`. Later commits changed prefix storage and the tool minifier. Replaying the 500-payload corpus in `safe`, `balanced` and `aggressive` gave the same SHA-256 for all 1,500 outputs on that build and on the later `main` build. This covers compression output, not live cost or timing.
- **Per-request usage:** `bench2_cache_requests_anthropic.json` was extracted on 2026-12-28 from Claude Code's session transcripts for that same run. It holds token counts and Claude Code's reported cost only. It adds up to every recorded turn exactly.
- **Offline audit:** `bench2_cache_audit.json` holds only the deterministic check, rerun on the later `main` build. `bench2_cache_turns.csv` has a header and no rows because no live turns ran with it.
- **NVIDIA:** there is no current result. Repeated attempts got HTTP 429 on turn 1, and the older NVIDIA numbers were removed because they came from an earlier build.

- **Benchmarks 1 and 4:** recorded on 2026-12-28 from a release build of the source at commit `9ad8733`, governor `performance`, 1-minute load average 1.3 at the start of Benchmark 1. The "before" build in Benchmark 4 is commit `b612e14`.

The artifacts do not record a commit or binary hash, so update this section whenever you replace them.

## Reading the Results

- **Cost** is provider-reported token usage priced by the proxy at list rates. It is not an invoice.
- **Retries** are discarded transport attempts. The `total_attempt_*` fields include their cost and time. Extra agent turns are normal requests and count in every total.
- **Wall time** in Benchmark 2 is the full agent command for each turn. In Benchmark 3, all-attempt wall is summed over tasks that may overlap, so it is not elapsed suite time.
- **TTFT** is the first upstream response body chunk, which can arrive before any generated text.
- **Stripped bytes** are bytes removed from requests. Do not convert them, including tool-schema bytes, into token savings.
- **Sample size** is one live run per mode, or one per task and mode. Agent paths vary between runs, so small differences do not show a saving, a speedup or an accuracy change.
- **Cache warmth** was not controlled in the checked-in live run. New `--driver claude` runs prime every arm and set `setup.comparable` to false if the arms still start unequally. Other drivers are not primed, so compare `first_turn_cache_read` first.

## Replaying Your Own Recorded Sessions

If you captured local traffic using `transfusion --record`, you can replay it directly through the compression pipeline without making upstream API calls:

```bash
./transfusion bench replay --from-db ~/.transfusion/transfusion.sqlite --mode balanced
```

## Security & Honesty Notes

- Never commit API keys, `*.sqlite` databases, or raw session traces.
- Despite its name, `actual_billed_usd` is priced by the proxy from provider-reported usage (`$0.00` when the model is unpriced or on a free tier). `equiv_sonnet4_usd` and `equiv_gpt41_usd` are synthetic list-rate estimates for other models.
- All benchmark numbers, deltas, and caveats in `RESULTS.md` and `charts/*.svg` are computed dynamically from the raw files in `bench/results/`.

### Short-job cache experiments

Append `-5m` to a Claude mode to pass `--short-cache` to the proxy before the child starts. Keep the full mode name in the output so resume cannot confuse different cache policies. Use a separate directory for each build. To reproduce the three-way comparison, run

```bash
mkdir -p bench/tmp/short
python3 bench/run_agent_eval.py --driver claude --concurrency 3 \
  --modes passthrough,balanced-5m,aggressive-5m \
  --jsonl bench/tmp/short/runs.jsonl --out-json bench/tmp/short/results.json \
  --out-csv bench/tmp/short/results.csv
```

Use `passthrough-5m` as a control for the lifetime change alone. On builds from `87c651b` onward, SSE timing starts at the proxy after request reception and ends at arrival of the chunk completing the first nonempty generated fragment, including reasoning or tool calls. The older metric was time to first body chunk. Compare only like builds. The harness now reports request-weighted p95, median streaming TTFT, and the number of timed streams alongside the historical task-weighted summaries. Missing or zero TTFT samples are counted separately from positive observations.

## Offline adaptive-compression replay

Compares Balanced with and without keeping the file named by a `Fix` prompt whole. It is a separate
program: the shipped `transfusion` binary cannot select this policy.

```bash
blood run --release transfusion.adaptive_bench.main -- bench/fixtures/trajectory_adaptive_anthropic.jsonl
python3 bench/generate_trajectory_adaptive.py --min-bytes 200000 --out /tmp/adaptive-200k.jsonl
blood run --release transfusion.adaptive_bench.main -- /tmp/adaptive-200k.jsonl 200
```

Each arm fixes its policy and owns a private, never-evicting in-memory cache from turn one. The report lists
what each arm sent for every tool result and compares the literal prefix at every earlier breakpoint. The pair
is invalid (exit 1, no timings) if either arm fails open, fills its cache, loses a memo, breaks a prefix or
rewrites an explicit range. The result says nothing about tool calls, accuracy, cost or completion time.

## Pre-launch live study

[`archive/PRELAUNCH.md`](archive/PRELAUNCH.md) has the matched before and after results, including where Balanced does not help.
