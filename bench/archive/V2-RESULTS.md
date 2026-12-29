# Blood Transfusion v2 — Cross-Agent Cost Optimization Results

Verified offline and local-loopback measurements across **38,287 real recorded requests** (`$1,040.40` at API list rates) spanning **Claude Code** (170 sessions, 5,902 requests), **Codex** (242 sessions, 7,475 requests), and **OpenCode** (665 sessions, 24,910 requests), plus 200 KB and 9.2 MB release microbenchmarks.

Every claim below cites exact commands, provider-reported token usage fields, and conservative assumptions.

---

## 1. Where Everyday Coding Money Actually Goes (Real Audit: `$1,040.40`)

Running `./transfusion audit` on this machine's local logs (zero network calls, zero credentials read):

| Agent | Sessions | Requests | Cache Hit | Recorded Spend | Top Cost Leaks |
|---|---:|---:|---:|---:|---|
| **Claude Code** (`Opus 5.6`, `Sonnet 5.6`, `Haiku 5.5`) | 170 | 5,902 | 95.0% | `$763.33` | 1h tail cache writes (`~$59.73` / 7.8%), 4 rarely-used MCPs (`~$34.37` / 4.5%), late auto-compact at 365K vs 200K (`~$32.39` / 4.2%), 52/60 unused skills (`~$13.49` / 1.8%), Haiku >100K 5x cliff |
| **Codex** (`GPT-6.3 Astra`, `GPT-6.2 Sol`, `GPT-6 Luna`) | 242 | 7,475 | 96.4% | `$269.74` | Fast mode 2x billing (`~$24.15` / 9.0% across 841 Fast requests), late auto-compact at 245K vs 130K (`~$19.03` / 7.1%), 38/38 unused skills (`~$2.77` / 1.0%) |
| **OpenCode** (Anthropic, OpenAI, DeepSeek, GLM, free tiers) | 665 | 24,910 | 96.8% | `$7.33` *(22,696 free/plan reqs)* | 95/115 unused skills (`~4.7K tok/req`), 900 zero-cache requests (`49.35M` uncached input tokens), 150 MB raw `read`/`shell` outputs |
| **Total** | **1,077** | **38,287** | **96.4%** | **`$1,040.40`** | **`$108.62` (10.4%) automatic via `on` + `tune`; up to `$185.96` (17.9%) with lean cleanup** |

---

## 2. What Blood Transfusion v2 Ships (6 Compounding Optimizations)

| Capability | Command / Flag | What It Does | Quality Impact | Speed Impact |
|---|---|---|---|---|
| **1. Adaptive 5m Tail Cache** | Automatic (`transfusion on`) | Converts Claude Code's 1h (2x) tail cache writes to 5m (1.25x) while keeping `system`/`tools` at 1h; backs off to 1h if a session pauses >5m | **Zero** (0 prompt bytes changed) | Neutral |
| **2. Opt-In Smart Cache Keepalive** | `--keepalive` | Sends `max_tokens: 1` prefix-identical read pings (`$0.04` vs `$1.25–$2.00` rewrite) at 4m30s for active `>=80K` caches (up to 4 pings during `tool_use`, 2 on `end_turn`); refuses explicit `thinking.budget_tokens`; debits ping cost honestly | **Zero** (0 prompt bytes changed) | **3–5x faster TTFT** after 5–15m pauses |
| **3. Anthropic Auto-Cache Injection** | Automatic (`transfusion on`) | For OpenCode / raw Anthropic API clients sending **zero** `cache_control` markers (`>=4 KB`), injects deterministic 5m sliding-window breakpoints on `tools`, `system`, and tail messages (100% no-op on Claude Code) | **Zero** (0 text changed) | **2–4x faster TTFT** on uncached clients |
| **4. Reversible Agent Cost Tuner** | `transfusion tune --apply` / `--undo` | Tunes `autoCompactWindow: 200000` (Claude, vs ~365K), `model_auto_compact_token_limit = 130000` (Codex, vs ~245K), Codex `service_tier = "default"`, and OpenCode `compaction.auto = true` with atomic backups & surgical `--undo` | **Neutral / better** (uses each agent's own native summarizer; avoids 350K context rot) | **15–35% faster TTFT** in long sessions |
| **5. Codex Fast-Mode Proxy Guard** | `--standard-tier` | Rewrites top-level `"service_tier": "priority"|"fast"|"ultrafast"` -> `"default"` on OpenAI `/v1/responses` and `/v1/chat/completions` (cuts Astra billing by **50%** whenever Fast mode was enabled) | **Zero** (identical model weights) | Standard tier latency |
| **6. Full Gzip/Zstd + Compression v2 + Fast Image Skip** | Automatic (`safe` / `balanced` / `aggressive`) | Fixes gzip-encoded Codex `/v1/responses` filtering & headerless SSE usage tapping; compacts passing test runs (`blood`/`pytest`/`cargo`/`vitest`/`go`/`unittest`), vendor/path listings, Playwright accessibility snapshots, and inline `data:image`/SVG web bloat; skips multi-MB base64 image payloads in `<0.6 ms` | **Edit-safe** (exact line numbers preserved; explicit `offset`/`limit` ranges untouched; errors/tracebacks/diffs preserved) | **139x faster** on 9.2 MB screenshot requests (`79 ms -> 0.57 ms` p95) |

---

## 3. Honest Savings Breakdown (By Agent, Model, and Workload)

| Agent & Model | Everyday Coding (`on` + `tune`) | Everyday Coding (`on` + `tune` + Lean / `/fast` off) | Special High-Leverage Workloads |
|---|---:|---:|---|
| **Claude Code · Opus 5.6** | **~12–18%** *(5m tail cache + 200K compact; super-linear synergy in replay: 17.9%)* | **~18–26%** *(+ disabling unused/rare MCPs & skills)* | Short jobs with `--local-tools` / `--lean`: **39–47% cost, 18–19% faster** (`bench/SHORT-JOBS.md`) |
| **Claude Code · Sonnet 5.6** | **~15–20%** *(5m tail cache + 200K compact)* | **~22–28%** *(+ lean MCPs & skills)* | Short jobs: **47.3% cost, 19.4% faster** (`bench/SHORT-JOBS.md`) |
| **Claude Code · Haiku 5.5** | **~8–15%** *(5m cache + lean)* | **~50–70%** *(staying under 100K avoids the **5x** price cliff!)* | 14-turn CPython module reviews: **69.7% cost** (`bench/LONG-SESSIONS.md`) |
| **Codex · GPT-6.3 Astra** | **~7–15%** *(130K compact vs 245K + gzip Responses fix)* | **~12–20%** *(or **55–62%** if Fast mode was enabled!)* | Fast mode guard (`--standard-tier`): **50% instant cut** |
| **Codex · GPT-6.2 Sol / Luna** | **~8–16%** *(Sol 130K compact)* | **~12–20%** *(+ lean skills/MCPs)* | 14-turn CPython reviews (Luna): **26.8% cost** (`bench/LONG-SESSIONS.md`) |
| **OpenCode (Anthropic / OpenAI)** | **~10–25%** *(cached)* / **60–76%** *(uncached Anthropic via auto-cache inject)* | **~15–78%** *(+ unused skills/MCP cleanup + v2 read/shell passes)* | Uncached Anthropic/OpenRouter clients: **60–76% instant prompt cut** |

---

## 4. Verification & Latency Gates (`v2`)

All Section 5 Definition-of-Done gates verified on release builds (`blood v0.0.24`):

- **Typecheck:** `blood check` -> `ok: check`
- **Lint:** `blood lint` -> **0 warnings** across the entire workspace
- **Unit, Property, Fuzz & Loopback E2E Tests:** `blood test --release` -> **383 / 383 passed** (`0` failed, `0` skipped, `0` refused)
- **Determinism & Privacy:** `transfusion audit --json`, `transfusion lean --json`, `transfusion tune --json`, and `transfusion receipt --svg` verified byte-identical across repeated runs with **0 credential patterns**
- **Latency (`./transfusion bench-spike`, 200 KB release payloads):**
  - HTTP Framing: **`p95 = 24 µs`**
  - Warm LRU Cache Hit: **`p95 = 7 µs`**
  - Warm Phase 3 E2E: **`p95 = 4 µs`**
  - Cold Safe (Logs + Dedup + Junk v2): **`p95 = 245 µs`** (`0.245 ms`)
  - Cold Balanced (+ Query-Aware Slicer): **`p95 = 306 µs`** (`0.306 ms`)
  - SSE Usage Tap (1,000 deltas): **`p95 = 12 µs`**
  - Synthetic 9.2 MB Multimodal Screenshot Request: **`p95 = 568 µs`** (`0.568 ms`, down from `79 ms`)
