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

## Core Invariants

- **Prompt-Cache Prefix Invariance:** Each `tool_result` is compressed once on first appearance, memoized in `bsqlite` + in-memory LRU, and replayed byte-identically on later turns.
- **Edit-Safety:** Never renumbers lines or alters indentation inside kept code hunks; explicit-range requests (`offset`/`limit`, `StartLine`/`EndLine`, `sed`/`head`/`tail`/`awk`) pass through verbatim.
- **Fail-Open & Zero-Buffer SSE:** Parse/cache/DB errors forward the original request untouched; SSE chunks flush immediately while usage is tapped passively.
- **Local Privacy:** Binds to `127.0.0.1` by default, never persists/logs API keys or auth headers, and `transfusion receipt` strictly omits project names, paths, session IDs, and custom model suffixes.

See [`PHASES.md`](./PHASES.md) for the roadmap and verified benchmarks, and [`docs/blood-notes.md`](./docs/blood-notes.md) for Blood `v0.0.24` notes.
