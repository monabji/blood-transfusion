https://github.com/user-attachments/assets/d5a0cd22-d4d7-4c19-8b4f-f8a081b5e6dd

# Blood Transfusion

**Cut your Claude Code, Codex, OpenCode, and Gemini bills without hurting coding quality — in under 0.3 ms.**

Blood Transfusion is a local, prompt-cache-aware LLM proxy and cost optimizer written in [Blood](https://github.com/anomalyco/blood). One single binary on `127.0.0.1:7777` handles **Anthropic, OpenAI Chat, OpenAI Responses, and native Google Gemini** across **7 providers** (Anthropic, OpenAI, Google, OpenCode Zen, OpenCode Go, DeepSeek, OpenRouter). Zero extra LLM calls. Zero cloud telemetry. Zero broken edits.

```sh
./transfusion audit                     # Per-model cost & latency leak audit across all agents (< 3s, 100% offline)
./transfusion on --mode=balanced        # Start the sub-millisecond local proxy for Claude Code, Codex & OpenCode
./transfusion tune --apply              # Model-specific compaction & output caps (atomic backup + --undo)
./transfusion receipt --svg --out r.svg # Export a 1200x630 dark-mode savings receipt card (anonymized)
```

---

## Real Numbers by Model (Provider-Billed Usage, Zero Fluff)

Measured against real coding histories (**38,511 requests / `$1,059.55`**), live paired benchmarks, and loopback E2E verification. Full methodology in [`bench/V3-MODEL-RESULTS.md`](bench/V3-MODEL-RESULTS.md) and [`bench/V2-RESULTS.md`](bench/V2-RESULTS.md).

| Model & Agent | Automatic (`on` + `tune`) | + Lean / Workload Impact | How Blood Transfusion Optimizes It |
|---|---:|---:|---|
| **Claude Sonnet 5.6** *(Claude Code / OpenCode)* | **~13–24%** *(5m tail cache + 160K window)* | **-47.3% cost, 19.4% faster** *(short jobs)* | 5m tail cache (37.5% cheaper writes), per-model `160K` `autoCompactWindow`, exact-duplicate screenshot dedup, auto-cache injection on OpenCode/SDKs |
| **Gemini Helium** *(Google / OpenCode / CLI)* | **~20–45%** *(on heavy tool/read loops)* | **66% smaller payloads** *(loopback E2E)* | First-class native `/v1beta/models/*:streamGenerateContent` proxy, `functionDeclarations` schema minifier, prefix-stable `functionResponse` compression preserving **95% implicit cache** (`$1.50 -> $0.075/M`), exact `thoughtsTokenCount` billing |
| **DeepSeek v4.1 Flash / Free** *(OpenCode / Direct)* | **~30–68% fewer cached reads · 41–47% faster TTFT** | **2× longer sessions** before 200K cap | Multi-upstream `/up/opencode` + `/up/opencode-go` + `/up/deepseek` routing, native `prompt_cache_hit_tokens` tap (**98% cache discount**), OpenCode `read` re-read dedup & slicing, JSONL log compactor, `-fast` (2–5×) / `-ultra-fast` (10×) advisories, honest `$0.00` free-tier tracking |
| **Muse Ember 1.1 Free** *(OpenCode)* | **2×–5.4× faster TTFT** *(stays below 200K cliff)* | **-99.6% on binary dumps** *(129 KB -> 527 B)* | OpenAI Responses `function_call_output` compression, ELF/`U+FFFD` binary dump guard, background compaction + `32 KB` tool output cap, proactive 160K/200K cliff alerts, dedicated free-tier **Tokens Trimmed** share card |
| **Claude Opus 5.6** *(Claude Code)* | **~12–21%** *(5m tail cache + 200K window)* | **-39% to -47% cost** *(short jobs)* | 5m tail cache, 200K compaction window, exact-duplicate image dedup, opt-in `--keepalive` |
| **Claude Haiku 5.5** *(Claude Code)* | **up to ~70–79%** *(avoids 100K **5× cliff**)* | **-69.7%** *(14-turn CPython reviews)* | Sets `modelSettings.claude-haiku-5-5.autoCompactWindow = 100000` (compacts ~67K, never crossing 100K 5× rates) |
| **GPT-6.3 Astra** *(Codex)* | **~7–15%** *(130K compact vs 245K)* | **-50% instant** *(`--standard-tier` / `/fast` off)* | Gzip/zstd Responses decoding & headerless SSE tap, 130K auto-compact, `--standard-tier` 2× Fast-mode guard |

**Proxy overhead (200 KB release benchmarks, `bench-spike`):**
- Warm cache hit E2E: **`4 µs` p95**
- Framing (200 KB): **`27 µs` p95**
- Cold Safe mode: **`258 µs` p95** (`0.26 ms`)
- Cold Balanced mode: **`308 µs` p95** (`0.31 ms`)
- Zero-buffer SSE streaming tap (1,000 deltas): **`12 µs` p95**

---

## Why It Works (8 Compounding Optimizations)

1. **Universal 4-Protocol, 7-Provider Local Gateway (`transfusion on`)**
   Routes Claude Code, Codex, Gemini CLI/SDKs, and **all 7 OpenCode providers** (`anthropic`, `openai`, `google`, `opencode`, `opencode-go`, `deepseek`, `openrouter`) through one sub-millisecond `127.0.0.1:7777` proxy via explicit `/up/<provider>/...` prefixes and native `/v1beta/models/*` paths. Unknown `/up/` prefixes return a local `404` without forwarding credentials.
2. **Native Google Gemini Helium Engine**
   First-class support for `POST /v1beta/models/{model}:streamGenerateContent` and `:generateContent`: minifies `tools[].functionDeclarations[]`, compresses `contents[].parts[].functionResponse` once and replays byte-identically to preserve Gemini's **95% implicit prefix cache**, and accurately taps `usageMetadata` (`cachedContentTokenCount` + `thoughtsTokenCount` billed at output rates) while redacting `?key=` and `x-goog-api-key` everywhere.
3. **Adaptive 5-Minute Tail Cache + Opt-In Keepalive (`--keepalive`)**
   Keeps Anthropic `system` and `tools` on 1-hour cache while dropping the conversation tail to 5-minute writes (**37.5% cheaper writes**) with zero text changes and automatic pause backoff. Optional `--keepalive` sends `max_tokens: 1` prefix-identical read pings (`~$0.04`) on active `>=80K` sessions to prevent `$1.50` cold rewrites during 5–15 minute breaks.
4. **Universal Exact-Duplicate Image Deduplication**
   Across **all four wire formats** (Anthropic `image`, OpenAI Chat `image_url`, OpenAI Responses `input_image`, Gemini `inlineData`), keeps the first occurrence of every screenshot 100% untouched and replaces byte-identical 2nd+ duplicates in the same session with a schema-valid deterministic text stub — cutting multi-MB per-turn uploads and duplicate vision tokens with 100% prefix invariance.
5. **Model-Aware Reversible Tuner (`transfusion tune --apply` / `--undo`)**
   - **Claude Code:** sets `autoCompactWindow: 200000` (Opus), `modelSettings["claude-sonnet-5-6"]: 160000` (Sonnet), and `modelSettings["claude-haiku-5-5"]: 100000` (dodges Haiku's 100K 5× cliff).
   - **Codex:** sets `model_auto_compact_token_limit = 130000` and disables 2× Fast mode if set.
   - **OpenCode v2:** enables `compaction.auto = true`, `compaction.background = true`, and caps `tool_output` (`1000` lines / `32 KB`, keeping full output on disk) so DeepSeek Free stays inside 200K and Muse Ember avoids its 5.4× 200K TTFT cliff.
6. **Prefix-Stable Pure Compression v3 (`safe` / `balanced` / `aggressive`)**
   Full `gzip` and `zstd` request/response handling. Compresses each tool result once, memoizes exact compressed bytes in SQLite + LRU, and replays byte-identically:
   - Collapses test/build logs (`blood`, `pytest`, `cargo`, `vitest`, `jest`, `go test`, `cmake`, `ninja`), structured JSONL event logs (preserving 100% of errors, `4xx`/`5xx` statuses, and numeric severities `>=40`), vendor directory listings, Playwright snapshots, lockfiles, lossily decoded ELF/binary dumps (`\x7fELF` / `U+FFFD`), and inline base64/SVG bloat.
   - Deduplicates re-read files (`Read file <path>, lines 1-N`) and slices large unranged code reads with exact line numbers preserved. Explicit `offset`/`limit` ranges always pass through 100% uncompressed.
7. **Anthropic Auto-Cache Breakpoint Injection (OpenCode & Raw SDKs)**
   When an Anthropic `/v1/messages` request `>=4 KB` has **zero** `cache_control` markers, deterministically injects 5-minute breakpoints on non-deferred tools, system, and tail messages (**60–76% prompt cost cut**). Strictly no-op on Claude Code.
8. **Offline Per-Model Cost Audit & Shareable SVG Receipt Cards**
   `transfusion audit` scans local Claude Code, Codex, and OpenCode logs offline in seconds with **Per-Model Optimization Highlights** (Sonnet 5.6, Astra, DeepSeek v4.1 Flash/Free, Muse Ember, Gemini Helium/4). `transfusion receipt --svg` renders a crisp 1200×630 dark-mode share card with exact dollar-weighted cache/text split, top-5 models, and a dedicated **Tokens Trimmed** hero mode for free-tier models.

---

## Build

Install [Blood](https://github.com/anomalyco/blood) `v0.0.24`, then build the native release binary:

```sh
export PATH="$HOME/.blood/bin:$PATH"
blood build --release -o ./transfusion
```

---

## Quickstart

### 1. Audit your current spend & per-model leaks (read-only, 100% local)

```sh
./transfusion audit
./transfusion lean          # Per-MCP & per-skill cost attribution across Claude Code, Codex & OpenCode
```

### 2. Turn on always-on filtering + optimal per-model agent settings

```sh
./transfusion on --mode=balanced
./transfusion tune          # Preview exact config changes (dry-run)
./transfusion tune --apply  # Apply with atomic backup (reversible via `transfusion tune --undo`)
./transfusion status        # Live connection status + proactive cost/cliff advisories
```

Or open the interactive TUI with `./transfusion` (try `./transfusion demo` for a multi-model live preview).

### 3. Or wrap a single session without editing global configs

```sh
./transfusion run --mode=balanced --lean -- claude --model claude-sonnet-5-6
./transfusion run --mode=balanced --lean --codex-chatgpt -- codex
./transfusion run --mode=balanced -- opencode
./transfusion run --mode=balanced -- gemini
```

`transfusion run` automatically sets `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`, `GOOGLE_GEMINI_BASE_URL`, `GEMINI_API_BASE_URL`, and `DEEPSEEK_BASE_URL`.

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
| `--mode=safe` (default) | 5m tail cache, auto-cache injection, duplicate-image dedup, log/JSONL/test/listing/snapshot compactor, duplicate file dedup, junk/ELF/SVG/data-URI guard. |
| `--mode=balanced` | Adds query-aware code excerpts with exact preserved line numbers. |
| `--mode=aggressive` | Also minifies Anthropic, OpenAI, and Gemini `functionDeclarations` tool schemas deterministically once per session. |
| `--passthrough` | Records provider-billed telemetry and forwards original bytes untouched. |
| `--standard-tier` | Downgrades OpenAI/Codex `service_tier` (`priority`/`fast`/`ultrafast`) to `default` (saves 50% on Astra). |
| `--keepalive` | Opt-in 5m cache keepalive pings for active `>=80K` Anthropic sessions (`max_tokens: 1`). |
| `--lean` (`run` only) | Applies model-aware auto-compact windows (`160K` Sonnet, `100K` Haiku, `200K` Opus, `130K` Codex + `--standard-tier`). |

---

## Non-Negotiable Guarantees

- **Prompt-Cache Prefix Invariance:** Every compressed block and duplicate-image stub is memoized once and replayed byte-identically on later turns. System prompts and tool schemas never drift mid-session.
- **Edit-Safety:** Never renumbers lines or changes indentation inside kept code hunks. Explicit `offset`/`limit` reads always bypass slicing verbatim.
- **Fail-Open Proxy:** Any parse, decompression, cache, or compression error immediately forwards the unmodified original request upstream.
- **Zero-Buffer Streaming:** Every SSE chunk flushes downstream immediately; usage metadata is tapped passively after write.
- **Strict Local Privacy:** Binds to `127.0.0.1` only. Never logs, prints, or stores `x-api-key`, `x-goog-api-key`, `?key=`, `AIza...`, `Authorization`, cookies, or bearer tokens in SQLite, HUD, stderr, receipts, or SVG cards.

---

## Docs & Benchmarks

- [v3 Model-Specific Results & Universal Protocol Benchmarks](bench/V3-MODEL-RESULTS.md)
- [v2 Cross-Agent Results & Benchmarks](bench/V2-RESULTS.md)
- [Cost Optimization Forensic Audit](bench/COST-OPTIMIZATION.md)
- [Short Jobs Study (39–47% Lean Savings)](bench/SHORT-JOBS.md)
- [Long Sessions Study (14-Turn CPython Reviews)](bench/LONG-SESSIONS.md)
- [Benchmark Harness & Reproduction](bench/README.md)
- [Blood Toolchain Notes](docs/blood-notes.md)
