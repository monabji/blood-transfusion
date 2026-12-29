# Blood Transfusion v3 — Model-Specific Optimization & Universal Protocol Results

Date: 2026-12-29
Commit baseline: v3 (`main`, 454/454 release tests passing, 0 lint warnings)
Focus models: **Claude Sonnet 5.6**, **Gemini Helium**, **DeepSeek v4.1 Flash / Flash Free (OpenCode)**, **Muse Ember 1.1 Free (OpenCode)** — plus **Claude Opus 5.6**, **Claude Haiku 5.5**, and **GPT-6.3 Astra**.

---

## 1. Architectural Blind Spots Eliminated in v3

Before v3, Blood Transfusion only intercepted Anthropic (`/v1/messages`) and OpenAI (`/v1/responses`, `/v1/chat/completions`) and only wired `provider.anthropic` and `provider.openai` in OpenCode. As a result, **0%** of OpenCode's free/Zen/Go models (`deepseek-v4.1-flash-free`, `muse-ember-1.1-free`, `deepseek-v4.1-flash`) and **0%** of Google Gemini native traffic (`gemini-helium`) flowed through the proxy.

v3 upgrades Blood Transfusion into a **4-protocol, 7-provider universal local proxy** on a single `127.0.0.1:7777` listener:

| Provider / Gateway | Local Prefix | Upstream Endpoint | Wire Protocol(s) |
|---|---|---|---|
| **Anthropic** (Claude Code / OpenCode) | `/v1/messages` | `https://api.anthropic.com` | Anthropic Messages |
| **OpenAI / Codex** | `/v1/responses`, `/v1/chat/completions` | `https://api.openai.com` / ChatGPT Codex | OpenAI Responses & Chat |
| **Google Gemini** (`gemini-helium`) | `/v1beta/models/*` & `/up/google/v1beta/*` | `https://generativelanguage.googleapis.com` | **Native Gemini (`google.gemini`)** |
| **OpenCode Zen** (`deepseek-v4.1-flash-free`, `muse-ember-1.1-free`, `sonnet-5-6`, `gemini-helium`) | `/up/opencode/v1/*` | `https://opencode.ai/inference/{anthropic,openai,google}/...` | Auto-dispatched by path |
| **OpenCode Go** (`deepseek-v4.1-flash`, `muse-ember-1.1-free`) | `/up/opencode-go/v1/*` | `https://opencode.ai/inference/go/openai/v1/*` | OpenAI Chat & Responses |
| **DeepSeek Direct** (`deepseek-flash`) | `/up/deepseek/v1/*` | `https://api.deepseek.com/v1/*` | OpenAI Chat + `prompt_cache_hit_tokens` |
| **OpenRouter** | `/up/openrouter/v1/*` | `https://openrouter.ai/api/v1/*` | OpenAI Chat & Responses |

Unknown `/up/<name>/` prefixes return a local HTTP `404` immediately without forwarding any credentials upstream.

---

## 2. Model-by-Model Optimization Matrix (Any User, Any Codebase)

### Claude Sonnet 5.6 (`$2.00` in · `$2.50` 5m write · `$4.00` 1h write · `$0.10` cache read · `$10.00` out)
- **Adaptive 5m Tail Cache (`lifetime.blood`):** Cuts conversation-tail cache write costs by **37.5%** (`2.0× -> 1.25×` input rate) with zero text changes; automatically backs off to 1h on sessions that pause >5 minutes.
- **Per-Model `autoCompactWindow` (`tune --apply`):** Sets Claude Code `modelSettings["claude-sonnet-5-6"].autoCompactWindow = 160000` (Balanced) / `140000` (Max), keeping Opus 5.6 at `200000` and Haiku 5.5 at `100000` (Claude Code 2.1.358's minimum honored window, compacting near ~67K to stay below Haiku's 100K **5× price cliff**).
- **Exact-Duplicate Image Deduplication (`prefix.blood`):** Keeps the first occurrence of every screenshot untouched and replaces byte-identical 2nd+ duplicates in the same session with a deterministic text stub (`[duplicate image omitted by transfusion: identical to earlier image in this session (sha256:...)]`), memoized for 100% prefix invariance and honestly capped at `1,600` estimated vision tokens (`6,400` byte proxy) rather than raw base64 size.
- **Measured impact:**
  - Replay on 40 real Sonnet 5.6 sessions (`$98.11`, 1,545 reqs): **11.5%** from 5m tail cache alone (`$11.25`), **13.2%–24.5%** combined with Sonnet compaction tuning depending on post-compaction re-reads; **-47.3% cost / 19.4% faster** on short jobs with `--lean` / `--local-tools`.
  - Live loopback Turn 2 duplicate 60 KB PNG test: **-49.6% upload size** (`120,930B -> 60,959B`) in **`377 µs`**, zero prefix drift.

### Gemini Helium (`$1.50` in · `$0.075` implicit cache read [95% off] · `$7.50` out + thinking)
- **First-Class Native Protocol (`RouteKind.GoogleGemini`):** Routes `/v1beta/models/gemini-helium:streamGenerateContent` & `:generateContent` directly (and via `/up/google/v1beta` and `/up/opencode/v1`), extracting model name and streaming mode directly from the URL target while redacting `?key=` and `x-goog-api-key` everywhere (SQLite, logs, error messages, traces).
- **Prefix-Stable Compression for Gemini Native:**
  - Deterministic `tools[].functionDeclarations[]` schema minifier (Balanced/Aggressive, turn 1 onward — preserves all parameter names, types, enums, and required fields while cutting verbose descriptions & examples).
  - Deterministic `contents[].parts[].functionResponse` compression (Logs, Dedup/Diff, Junk/ELF/JSONL, Query-Aware Slicer) memoized in SQLite + LRU so Gemini's **95% implicit prefix cache (`$1.50 -> $0.075/M`)** holds across turns.
  - Exact-duplicate `inlineData` image deduplication (`{"text": "..."}` schema-valid stub).
- **Honest `usageMetadata` Billing (`tap.blood` + `pricing.blood`):**
  - Parses `cachedContentTokenCount` (`cache_read`), `promptTokenCount - cachedContentTokenCount` (uncached `input`), and **`candidatesTokenCount + thoughtsTokenCount`** (`output`, matching Google's billing of thinking tokens at `$7.50/M`).
- **Live loopback E2E verification:** `11,783B -> 3,982B` (**`-66.2%`** payload size) in **`295 µs`**, exact 7-decimal billing (`$0.0110625`), zero leaked `AIza...` keys.

### DeepSeek v4.1 Flash / Flash Free (`$0.15/$0.30` in · `$0.003/$0.006` cache read [98% off] · `$0.60/$1.20` out · Free = 200K cap)
- **Universal OpenCode Wiring (`transfusion on`):** Links `opencode`, `opencode-go`, `deepseek`, and `openrouter` in `opencode.json` so 100% of DeepSeek traffic routes through Transfusion.
- **98% Prefix Cache Protection + Native DeepSeek Usage Tap (`tap.blood`):** Reads DeepSeek's native `prompt_cache_hit_tokens` and `prompt_cache_miss_tokens` (preventing 50× cost overstatement on direct DeepSeek endpoints) and preserves requested `-free` model IDs even when upstream gateways echo paid aliases (`deepseek-v4.1-flash`).
- **OpenCode Format Mastery (`logs.blood`, `dedup.blood`, `slicer.blood`):**
  - Compacts timestamped & Pino/Bunyan structured JSONL event logs (requiring positive log evidence while preserving 100% of errors, tab-spaced `4xx`/`5xx` statuses, numeric severity `>=40`, `"ok":false`, `"refused"`, `"timed out"`).
  - Deduplicates repeated OpenCode `read` calls (`Read file <path>, lines 1-N\n1: ...` — 22.5%–40.1% of read bytes in recorded sessions) and slices large unranged reads (`91.7%–94.8%` of read bytes) with exact line numbers preserved.
- **OpenCode v2 Tuning (`tune --apply`):** Enables `compaction.auto = true`, `compaction.background = true`, and tightens `tool_output.max_lines: 1000` / `tool_output.max_bytes: 32768` (full output stays on disk) so single shell dumps don't blow out `-free`'s 200K context cap.
- **Proactive Advisories & Audit:** Flags `deepseek-v4.1-flash-free` approaching 150K/200K, flags `-fast` (2×–5×) and `-ultra-fast` (10×) spend, and surfaces `variant: "max"` reasoning share (`62%–67%` of output tokens; `2.0×` reasoning vs `high` on Flash Free). Keeping context under 130K cuts recorded cache-read tokens by **29.6% (`-free`) to 68.1% (`opencode-go`)** and improves median TTFT from **`2.65s -> 1.57s` (41% faster)** on `-free` and **`3.62s -> 1.93s` (47% faster)** on `opencode-go`.

### Muse Ember 1.1 Free (`$0.07` in · `$0.002` cache read [97% off] · `$0.35` out · Free = `$0.00` billed)
- **200K TTFT Cliff Protection:** Recorded sessions show median TTFT jumping **5.4×** past 200K (`1,479ms` <25K -> `3,721ms` at 150–200K -> **`7,977ms`** at 200K+). `transfusion on` + `transfusion tune --apply` (`compaction.background: true`, `tool_output.max_bytes: 32768`) + OpenAI Responses `function_call_output` compression keep sessions below the cliff, with live advisories at 160K and 200K.
- **UTF-8 Lossy ELF / Binary Dump Guard (`junk.blood`):** Catches lossily decoded executables (`\x7fELF` + `U+FFFD` replacement runs) without false positives on Latin-1/UTF-8 prose. On a real 129,524-byte `cat /usr/bin/mise` dump from a `muse-ember-1.1-free` session: **`129,524B -> 527B` (`-99.6%`)** in **`694 µs`**.
- **Free-Tier Receipt & HUD Polish:** Free-tier models (`*-free`, `*:free`) are never flagged as `"unpriced"`; the 1200×630 SVG share card automatically displays a dedicated **Tokens Trimmed** hero metric for pure free-tier users alongside cache hit rate and p95 latency.

---

## 3. Verification Gates & Latency Benchmarks (`main` @ v3)

All `AGENTS.md` Section 5 verification gates passed after two independent cross-model reviews (Astra 6.3 Medium reviewed Opus 5.6's commits; Opus 5.6 High reviewed Astra 6.3's commits; all 2 P0 + 8 P1 + 2 P2 findings were resolved with regression tests):

- `blood check`: **`ok: check`**
- `blood lint`: **exit 0, 0 warnings**
- `blood test --release`: **`454 / 454` passed** (`0` failed, `0` skipped, `0` refused; +69 new tests vs v2)
- `blood build --release -o ./transfusion`: **`ok: built transfusion.main -> ./transfusion`**
- Determinism & Privacy: `receipt --svg`, `audit --json`, and `tune --json` verified byte-identical across consecutive runs; zero credential leakage (`AIza...`, `?key=`, `x-goog-api-key`, `Authorization`, `x-api-key`) in SQLite, logs, stderr, or SVG cards.

### Release `bench-spike` Latency (200 KB payloads, `< 1 ms` p95 gate)

| Benchmark | p50 | p95 | p99 | Gate (`<1000 µs`) |
|---|---:|---:|---:|:---:|
| Framing (200 KB) | `26 µs` | **`27 µs`** | `44 µs` | PASS |
| Warm LRU (200 KB, 10 blocks) | `7 µs` | **`7 µs`** | `9 µs` | PASS |
| Warm E2E | `4 µs` | **`4 µs`** | `8 µs` | PASS |
| Pass 1 — Logs (incl. JSONL SIMD) | `100 µs` | **`104 µs`** | `118 µs` | PASS |
| Pass 2 — Dedup / Myers Diff | `76 µs` | **`79 µs`** | `84 µs` | PASS |
| Pass 3 — Junk / ELF Guard | `101 µs` | **`104 µs`** | `110 µs` | PASS |
| Pass 4 — Query-Aware Slicer | `128 µs` | **`134 µs`** | `146 µs` | PASS |
| Pass 5 — Tool Schema Minifier (Anthropic/OpenAI/Gemini) | `446 µs` | **`458 µs`** | `474 µs` | PASS |
| Slicer Stress (4,500 functions) | `510 µs` | **`527 µs`** | `705 µs` | PASS |
| Cold Safe (200 KB) | `249 µs` | **`258 µs`** | `301 µs` | PASS |
| Cold Balanced (200 KB) | `292 µs` | **`308 µs`** | `318 µs` | PASS |
| Zero-Buffer SSE Tap (1,000 deltas) | `12 µs` | **`12 µs`** | `22 µs` | PASS |

Reproduce model audits read-only on your own local histories anytime via:
```sh
./transfusion audit
python3 bench/v3_model_audit.py
```
