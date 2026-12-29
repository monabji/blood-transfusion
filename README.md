https://github.com/user-attachments/assets/54939f84-4fa1-4e5e-9e0f-17d7d6a69c42

# Blood Transfusion

**Cut your Claude Code, Codex, and OpenCode bill without touching coding quality — in under 0.3 ms.**

Blood Transfusion is a local, prompt-cache-aware LLM proxy and cost optimizer written in [Blood](https://github.com/anomalyco/blood). Zero extra LLM calls. Zero cloud telemetry. Zero broken edits.

```sh
./transfusion audit                     # See where every dollar is leaking across all 3 agents (< 3s, 100% local)
./transfusion on --mode=balanced        # Start the sub-millisecond local proxy for Claude Code, Codex & OpenCode
./transfusion tune --apply              # Fix late auto-compact & Fast-mode defaults (atomic backup + --undo)
./transfusion receipt --svg --out r.svg # Export a 1200x630 dark-mode savings receipt card (anonymized)
```

---

## Real Numbers (Provider-Billed Usage, Zero Fluff)

Measured against real local histories (**38,287 requests / `$1,040.40`** across Claude Code, Codex, and OpenCode) and paired live benchmarks. Full methodology in [`bench/V2-RESULTS.md`](bench/V2-RESULTS.md).

| Agent & Model | Automatic (`on` + `tune`) | + Lean Cleanup (`/fast` off, unused MCPs/skills) | Specialized Workloads (Live Paired / Verified) |
|---|---:|---:|---|
| **Claude Code · Opus 5.6** | **~12–18%** *(5m tail cache + 200K compact)* | **~18–26%** | Short jobs (`--local-tools` / `--lean`): **-39% to -47% cost, 19% faster** ([`SHORT-JOBS.md`](bench/SHORT-JOBS.md)) |
| **Claude Code · Sonnet 5.6** | **~15–20%** *(5m tail cache + 200K compact)* | **~22–28%** | Short jobs: **-47.3% cost, 19.4% faster** ([`SHORT-JOBS.md`](bench/SHORT-JOBS.md)) |
| **Claude Code · Haiku 5.5** | **~8–15%** | **~50–70%** *(avoids the 100K **5x** price cliff)* | 14-turn CPython reviews: **-69.7% cost** ([`LONG-SESSIONS.md`](bench/LONG-SESSIONS.md)) |
| **Codex · GPT-6.3 Astra** | **~7–15%** *(130K compact vs 245K)* | **~12–20%** *(**55–62%** if Fast mode was on)* | `--standard-tier` Fast-mode guard: **-50% instant cut** |
| **Codex · GPT-6 Luna** | **~8–16%** | **~12–20%** | 14-turn CPython reviews: **-26.8% cost** ([`LONG-SESSIONS.md`](bench/LONG-SESSIONS.md)) |
| **OpenCode** | **~10–25%** *(cached)* / **60–76%** *(uncached Anthropic)* | **~15–78%** | Auto `cache_control` breakpoint injection for uncached Anthropic calls |

**Proxy overhead (200 KB release benchmarks, `bench-spike`):**
- Warm cache hit E2E: **`4 µs` p95**
- Cold Safe mode: **`245 µs` p95** (`0.24 ms`)
- Cold Balanced mode: **`306 µs` p95** (`0.31 ms`)
- 9.2 MB screenshot-heavy Opus request: **`568 µs` p95** (`0.57 ms`)
- Zero-buffer SSE streaming tap: **`12 µs` p95**

---

## Why It Works (6 Compounding Optimizations)

1. **Adaptive 5-Minute Tail Cache (`transfusion on`)**
   Claude Code defaults to 1-hour cache writes (`2x` input price) even during tight back-to-back agent loops. Transfusion keeps `system` and `tools` on 1-hour cache and drops only the conversation tail to 5-minute writes (`1.25x` input — **37.5% cheaper writes**) with zero text changes. If a session pauses past 5 minutes, it automatically backs off to 1-hour.
2. **Opt-In Smart Cache Keepalive (`--keepalive`)**
   For active `>=80K` Anthropic sessions, sends a tiny `max_tokens: 1` prefix-identical read ping (`~$0.04`) at 4m30s so a 7-minute build or code review doesn't trigger a `$1.50` cold cache rewrite — keeping both your bill low and TTFT hot. Strictly in-memory (zero credentials stored) and honestly debits ping cost from reported savings.
3. **Anthropic Auto-Cache Breakpoint Injection (OpenCode & Raw SDKs)**
   When an Anthropic `/v1/messages` request arrives with **zero** `cache_control` markers (`>=4 KB`), Transfusion deterministically injects 5-minute sliding-window breakpoints on `tools`, `system`, and tail messages — turning 0% cache hit rates into **85–95% cache hits (60–76% prompt cost cut)**. Strictly no-op on Claude Code.
4. **One-Command Reversible Tuner (`transfusion tune --apply` / `--undo`)**
   Default auto-compact thresholds (`~365K` on Claude Code, `~245K` on Codex) make you re-read massive dead history on every single tool call. `transfusion tune --apply` sets empirically optimal native thresholds (`200K` Claude, `130K` Codex, disables Codex Fast 2x billing if set, preserves OpenCode cache prefix) with atomic backups and surgical `--undo`.
5. **Cross-Agent Cost Audit & Lean Profiler (`transfusion audit` / `transfusion lean`)**
   Scans your local Claude Code, Codex, and OpenCode logs in seconds (100% offline) to pinpoint exact dollar leaks using per-session attribution: unused/rare MCP servers, dead skills loaded on every turn, Haiku 100K 5x cliff crossings, and Codex Fast mode spend.
6. **Prefix-Stable Pure Compression v2 (`safe` / `balanced` / `aggressive`)**
   Full `gzip` and `zstd` request/response handling across Anthropic and OpenAI Responses. Compresses each tool result **once**, memoizes exact compressed bytes in SQLite + in-memory LRU, and replays byte-identical bytes on all later turns:
   - Collapses noisy build/test logs (`blood`, `pytest`, `cargo`, `vitest`, `jest`, `go test`, `cmake`, `ninja`), vendor directory listings, Playwright accessibility snapshots, and inline web base64/SVG bloat while preserving 100% of errors, tracebacks, diffs, and line numbers.
   - Explicit range reads (`offset`/`limit`) always pass through 100% uncompressed.

---

## Build

Install [Blood](https://github.com/anomalyco/blood) `v0.0.24`, then build the native release binary:

```sh
export PATH="$HOME/.blood/bin:$PATH"
blood build --release -o ./transfusion
```

---

## Quickstart

### 1. Audit your current spend (read-only, 100% local)

```sh
./transfusion audit
./transfusion lean          # Per-MCP & per-skill cost attribution across Claude Code, Codex & OpenCode
```

### 2. Turn on always-on filtering + optimal agent settings

```sh
./transfusion on --mode=balanced
./transfusion tune          # Preview exact config changes (dry-run)
./transfusion tune --apply  # Apply with atomic backup (reversible via `transfusion tune --undo`)
./transfusion status        # Live connection status + proactive cost advisories
```

Or open the interactive TUI with `./transfusion` (try `./transfusion demo` with sample data).

### 3. Or wrap a single session without editing global configs

```sh
./transfusion run --mode=balanced --lean -- claude
./transfusion run --mode=balanced --lean --codex-chatgpt -- codex
./transfusion run --mode=balanced -- opencode
```

### 4. Inspect diffs, stats & shareable receipts

```sh
./transfusion stats --days 7
./transfusion inspect last --unified
./transfusion receipt --since 7d --md --copy
./transfusion receipt --since 7d --svg --out receipt.svg
```

---

## Modes & Key Flags

| Option | What It Does |
| --- | --- |
| `--mode=safe` (default) | 5m tail cache, auto-cache injection, log/test/listing/snapshot compactor, duplicate file dedup, junk/SVG/data-URI guard. |
| `--mode=balanced` | Adds query-aware code excerpts with exact preserved line numbers. |
| `--mode=aggressive` | Also minifies tool schemas deterministically once per session. |
| `--passthrough` | Records provider-billed telemetry and forwards original bytes untouched. |
| `--standard-tier` | Downgrades OpenAI/Codex `service_tier` (`priority`/`fast`/`ultrafast`) to `default` (saves 50% on Astra). |
| `--keepalive` | Opt-in 5m cache keepalive pings for active `>=80K` Anthropic sessions (`max_tokens: 1`). |
| `--lean` (`run` only) | Launches Claude Code with `--autocompact 200000` or Codex with `130000` + `--standard-tier`. |

---

## Non-Negotiable Guarantees

- **Prompt-Cache Prefix Invariance:** Every compressed block is memoized once and replayed byte-identically on later turns. System prompts and tool schemas never drift mid-session.
- **Edit-Safety:** Never renumbers lines or changes indentation inside kept code hunks. Explicit `offset`/`limit` reads always bypass slicing verbatim.
- **Fail-Open Proxy:** Any parse, decompression, cache, or compression error immediately forwards the unmodified original request upstream.
- **Zero-Buffer Streaming:** Every SSE chunk flushes downstream immediately; usage metadata is tapped passively after write.
- **Strict Local Privacy:** Binds to `127.0.0.1` only. Never logs, prints, or stores `x-api-key`, `Authorization`, cookies, or bearer tokens in SQLite, HUD, receipts, or SVG cards.

---

## Docs & Benchmarks

- [v2 Cross-Agent Results & Benchmarks](bench/V2-RESULTS.md)
- [Cost Optimization Forensic Audit](bench/COST-OPTIMIZATION.md)
- [Short Jobs Study (39–47% Lean Savings)](bench/SHORT-JOBS.md)
- [Long Sessions Study (14-Turn CPython Reviews)](bench/LONG-SESSIONS.md)
- [Benchmark Harness & Reproduction](bench/README.md)
- [Blood Toolchain Notes](docs/blood-notes.md)
