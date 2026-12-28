<img src="assets/icon.svg" width="64" height="64" alt="">

# Blood Transfusion

Blood Transfusion is a local proxy for Claude Code, Codex and OpenCode. It trims large tool results once, saves the decision in SQLite and replays the same bytes on later turns. It runs on loopback and makes no extra model calls.

![Cost, accuracy and prompt growth in paired review sessions](bench/charts/long-sessions.svg)

**The strongest use case is reading large files.** On 14-turn code reviews, Balanced reduced usage-based cost by **69.7% on Haiku 5.5** and **26.8% on GPT-6 Luna**. Both took longer. On a separate Luna editing baseline, both arms fixed **27/28** bugs. The proxy removed no bytes and Balanced cost 22.7% more. [See tasks, uncertainty, timing and limitations](bench/LONG-SESSIONS.md).

## Quick Start

Build with Blood `v0.0.24`:

```bash
export PATH="$HOME/.blood/bin:$PATH"
blood build --release -o ./transfusion
```

### 1. Run an agent directly (recommended)

Starts Transfusion on an ephemeral loopback port, injects `ANTHROPIC_BASE_URL` and `OPENAI_BASE_URL`, and prints a summary when the agent exits:

```bash
./transfusion run --mode=balanced -- claude
./transfusion run --mode=balanced --codex-chatgpt -- codex -m gpt-6-luna
./transfusion run --mode=balanced -- opencode
```

**Codex** users signed in with ChatGPT can use `--codex-chatgpt` to route HTTP Responses through Transfusion for that invocation. Codex manages the login. The flag selects the ChatGPT backend and rejects upstream overrides. For API keys, omit the flag and point the provider at the proxy’s `/v1` endpoint.

**OpenCode** providers with their own base URL can ignore the environment. Start `./transfusion --mode=balanced` and set your OpenAI-compatible provider’s `options.baseURL` to `http://127.0.0.1:7777/v1` when using the OpenAI API. For other hosts, configure the matching upstream explicitly. Check `./transfusion stats` for traffic before assuming a client is connected.

For continuous Claude Code jobs, try `./transfusion run --short-cache -- claude -p "…"`. This sets [Claude Code’s conversation cache lifetime](https://code.claude.com/docs/en/env-vars) to five minutes in the child process. It can lower write costs when the client would otherwise use one hour. Keep the default for interactive sessions with longer pauses, where rewriting expired context can cost more. This flag does not change the model, tools, subagent cache setting or prompt text.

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
export ENABLE_TOOL_SEARCH=true   # keeps MCP tools deferred on Claude Code before 2.1.304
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

## Phase 5 follow-up

In [12 large source audits](bench/PHASE5-PREFILL.md), balanced mode used **64.6% fewer new input tokens** on the large requests and cost **57.1% less** across complete jobs at reported API rates. Both modes answered all 12 correctly. The trial repeated three questions and startup cache warmth differed. Median time to first output on large requests rose from 2.04 to 2.39 seconds.

On 24 coding tasks, balanced mode with `--short-cache` cost 22.3% less, passed the same 23 tasks and took 16.7% longer. The speed target remains open.

In a [24-task Claude Code comparison](bench/PHASE5-FOLLOWUP.md), aggressive mode with `--short-cache` cost **27.6% less** at API rates and passed **23/24** tasks versus **22/24** in passthrough. Median streaming TTFT rose from 1,233 to 1,474 ms and total task time rose 17.1%. A separate five-minute passthrough control cost almost as little. The shorter cache lifetime accounts for much of the observed difference. The pilot lost one task, so accuracy parity remains unproven.

## Earlier Phase 5 benchmarks

Full methodology, raw JSON/CSV data, and charts live in [`bench/RESULTS.md`](./bench/RESULTS.md) and [`bench/README.md`](./bench/README.md): [latency_comparison.svg](./bench/charts/latency_comparison.svg) · [cache_integrity.svg](./bench/charts/cache_integrity.svg) · [agent_ab_eval.svg](./bench/charts/agent_ab_eval.svg) · [pass_attribution.svg](./bench/charts/pass_attribution.svg) · [growth_cold_warm.svg](./bench/charts/growth_cold_warm.svg).

| Benchmark | Key Result |
| :--- | :--- |
| **Bench 1 — Microbench** (`500` payloads, `balanced`, `session_replay`) | **81.7%** size reduction (`safe`: **64.2%**); Blood p50 **173 µs** / p95 **1,607 µs** / **183.8 MiB** RSS (`18.7×` faster p95 than Node.js `v26.12.0`, `42.6×` faster than Python `3.14.8`); `10–25 KiB` p95 **69 µs**, `25–100 KiB` **214 µs**, `100–250 KiB` **519 µs** |
| **Bench 2A — Deterministic 15-turn prefix audit** (`balanced`, restart @ T8) | **0** prefix breaks across 37 `cache_control` breakpoints vs. **9** for naive stateless (**74.0%** byte reduction) |
| **Bench 2C — Live Anthropic 15-turn audit** (`claude`) | **No valid cost result yet.** See the correction below. |
| **Bench 3 — 24-task Agent A/B** (`proxy_priced`) | Pass@1 and cost: `passthrough` **22/24**, `$0.2458` · `safe` **23/24**, `$0.2475` · `balanced` **23/24**, `$0.2477` · `aggressive` **22/24**, `$0.2369`; `0` failed edits in all 4 modes |
| **Bench 4 — Growing sessions** (`balanced`, one session) | **First turn:** p95 **1.18 ms** at 100 KiB to **10.4 ms** at 2 MiB, unchanged. **Later turns of a session still in memory:** p95 **95 µs** at 100 KiB to **321 µs** at 2 MiB, down from 384 µs and 2.21 ms. With 16 concurrent 2 MiB sessions, warm p95 got worse. |

> [!WARNING]
> **Correction (2026-12-28): do not quote the earlier Bench 2C costs, including "`aggressive` -11.2%", as savings.** The audit ran Claude Code with `--tools Read`, which sends about 73K tokens of MCP schemas that a normal session defers, so the baseline was inflated and most of the saving was on schemas normal users never load. The costs also ignored Claude Haiku 5.5's 5× price for prompts over 100,000 tokens. [`bench/RESULTS.md`](./bench/RESULTS.md) has the recomputed costs. They are not savings either. The follow-up used normal tool loading and a direct baseline. The arms began with unequal cache warmth, so their costs are not comparable.

**Targets missed in the earlier runs**
- **Cost:** the 25–45% reduction target was missed in every mode. `safe` and `balanced` cost slightly more than `passthrough` in Bench 3, the only live benchmark with a usable cost comparison.
- **Speed:** no mode finished Bench 3 faster than `passthrough`, and agent-eval median TTFT was slower in all three compression modes (`612`–`686 ms` vs. `572 ms`).
- **Latency:** compression p95 is above `1 ms` for payloads over 250 KiB, reaching **4.13 ms** at `1–2 MiB`.

**Honest caveats:**
- The earlier live results are one run per mode (or per task and mode) on build `2e2204d`, so small differences may be noise.
- Bench 1 used the `performance` governor on a shared machine (1-minute load average 4.3 to 5.9 on 32 logical cores). The Python footprint (`79.9 KiB`) counts only the `python3` stub and reference script, not `libpython` or the stdlib.
- Bench 3 uses prompted multi-file bugfix tasks with generated contextual helper functions. There is no current NVIDIA result (Bench 2B).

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
