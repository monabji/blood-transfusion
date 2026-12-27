<img src="assets/icon.svg" width="64" height="64" alt="">

# Blood Transfusion

A local, sub-millisecond (`< 1ms` p95), prompt-cache-aware LLM proxy written in **Blood** (`anomalyco/blood`) that sits between AI coding agents (`claude`, `opencode`, `codex`) and Anthropic/OpenAI APIs to cut token waste and billed cost without hurting coding accuracy or breaking prompt caching.

## Quick Start

Build with Blood `v0.0.24`:

```bash
export PATH="$HOME/.blood/bin:$PATH"
blood build --release -o ./transfusion
```

### 1. Run an agent directly (recommended)

Starts Transfusion on an ephemeral loopback port, injects `ANTHROPIC_BASE_URL` and `OPENAI_BASE_URL`, and prints a summary when the agent exits:

```bash
./transfusion run -- claude
./transfusion run --mode=balanced -- opencode
./transfusion run --mode=aggressive -- codex
```

### 2. Run standalone with the Live ANSI HUD

```bash
./transfusion              # Live HUD on http://127.0.0.1:7777 (--copy copies export line)
./transfusion --compact    # Single-line tmux/split-pane status bar
./transfusion --no-hud     # Plain text request logs
```

Then in another shell:

```bash
export ANTHROPIC_BASE_URL=http://127.0.0.1:7777
export OPENAI_BASE_URL=http://127.0.0.1:7777
```

### 3. Inspect, measure, and share

```bash
./transfusion inspect last                 # Side-by-side diff of latest compressed request
./transfusion inspect <req_id> --unified   # Unified diff for a specific request or prefix
./transfusion stats --days 7               # Daily/weekly/project/model & per-pass breakdown
./transfusion stats --json                 # Machine-readable telemetry JSON
./transfusion receipt                      # Strictly anonymized ASCII Savings Receipt
./transfusion receipt --markdown --copy    # Shareable Markdown card copied to clipboard
```

## Compression Modes

| Flag | Passes Enabled |
| :--- | :--- |
| `--mode=safe` *(default)* | Logs compactor, file-read dedup/diff-on-reread, lockfile/minified/blob guard |
| `--mode=balanced` | Safe + line-number-preserving query-aware code slicer |
| `--mode=aggressive` | Balanced + deterministic session-pinned `tools[]` schema minifier |
| `--passthrough` | Telemetry only (zero payload modification) |

## Benchmark Highlights (Phase 5)

Full methodology, raw JSON/CSV data, and charts live in [`bench/RESULTS.md`](./bench/RESULTS.md) and [`bench/README.md`](./bench/README.md): [latency_comparison.svg](./bench/charts/latency_comparison.svg) · [cache_integrity.svg](./bench/charts/cache_integrity.svg) · [agent_ab_eval.svg](./bench/charts/agent_ab_eval.svg) · [pass_attribution.svg](./bench/charts/pass_attribution.svg).

| Benchmark | Key Result |
| :--- | :--- |
| **Bench 1 — Microbench** (`500` payloads, `balanced`, `session_replay`) | **73.5%** reduction (`safe`: **64.2%**); Blood p50 **918 µs** / p95 **9,165 µs** / **277.8 MiB** RSS (`6.1×` faster p95 than Node.js `v26.12.0`, `15.8×` faster than Python `3.14.8`); `10–25 KiB` p95 **271 µs**, `25–100 KiB` **898 µs**, `100–250 KiB` **2,413 µs** |
| **Bench 2A — Deterministic 15-turn prefix audit** (`balanced`, restart @ T8) | **0** prefix breaks across 37 `cache_control` breakpoints vs. **9** for naive stateless (**67.2%** byte reduction) |
| **Bench 2B — Live KV cache** (`opencode-nvidia`) | `passthrough` **92.8%** · `safe` **91.9%** · `balanced` **94.4%** hit rate (unpriced/free-tier `$0.0000`, `0` fail-open) |
| **Bench 2C — Live Anthropic 15-turn audit** (`claude`) | `balanced` **99.0%** hit rate · **-22.3%** cache writes (`35,408` → `27,511`) · **-6.2%** billed USD (`$0.038147` → `$0.035789`) |
| **Bench 3 — 24-task Agent A/B** (`proxy_priced`) | Pass@1: `passthrough` **95.8%** (23/24, `$0.2448`) · `safe` **95.8%** (23/24, `$0.2453`) · `balanced` **91.7%** (22/24, `$0.2459`), `0` failed edits in all 3 modes |

**Honest caveats:**
- Bench 1 ran on battery `power-saver` / `powersave` governor (not recorded in `bench1_microbench.json` metadata); `100–250 KiB` `balanced` p95 (`2.41 ms`) exceeds `1 ms`. Python footprint (`71.9 KiB`) counts only the `python3` stub + reference script (excludes `libpython`/stdlib).
- Bench 3 uses prompted multi-file bugfix tasks with generated contextual helper functions; actual billed USD is nearly flat on short ~5-turn runs (`$0.2448` / `$0.2453` / `$0.2459`, distinct from synthetic Sonnet 4 / GPT-4.1 list-rate equivs `$5.3991`–`$5.4733` / `$2.4554`–`$2.6143`) because Claude Code's fixed system prompt dominates. `js_07_template_engine` passed in `passthrough`/`safe` and failed hidden tests in `balanced`; `js_01_event_emitter` failed in all 3 modes.

```bash
./transfusion bench replay --from-db ~/.transfusion/transfusion.sqlite --mode balanced
./transfusion bench cache-check --trajectory bench/fixtures/trajectory_15turn_anthropic.jsonl --mode balanced --restart-turn 8
```

## Core Invariants

- **Prompt-Cache Prefix Invariance:** Each `tool_result` is compressed once on first appearance, memoized in `bsqlite` + in-memory LRU, and replayed byte-identically on later turns.
- **Edit-Safety:** Never renumbers lines or alters indentation inside kept code hunks; explicit-range requests (`offset`/`limit`, `StartLine`/`EndLine`, `sed`/`head`/`tail`/`awk`) pass through verbatim.
- **Fail-Open & Zero-Buffer SSE:** Parse/cache/DB errors forward the original request untouched; SSE chunks flush immediately while usage is tapped passively.
- **Local Privacy:** Binds to `127.0.0.1` by default, never persists/logs API keys or auth headers, and `transfusion receipt` strictly omits project names, paths, session IDs, and custom model suffixes.

See [`PHASES.md`](./PHASES.md) for the roadmap and verified benchmarks, and [`docs/blood-notes.md`](./docs/blood-notes.md) for Blood `v0.0.24` notes.
