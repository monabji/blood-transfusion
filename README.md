https://github.com/user-attachments/assets/d5a0cd22-d4d7-4c19-8b4f-f8a081b5e6dd

# Blood Transfusion

[![License](https://img.shields.io/badge/license-Apache--2.0-f0283f?style=flat-square)](LICENSE)
[![Release](https://img.shields.io/github/v/release/monabji/blood-transfusion?style=flat-square&color=86d8a4)](https://github.com/monabji/blood-transfusion/releases)
[![Written in Blood](https://img.shields.io/badge/written%20in-Blood%20v0.0.24-bd1a30?style=flat-square)](https://github.com/anomalyco/blood)
[![Tests](https://img.shields.io/badge/tests-524%20passing-86d8a4?style=flat-square)](BENCHMARKS.md)

**Your coding agent's prompt cache breaks silently. See the exact byte that broke it, audit your hidden spend in 1 second offline, and stop paying to resend the same context.**

Blood Transfusion is a local, sub-millisecond, prompt-cache-aware proxy for **Claude Code**, **Codex**, **OpenCode**, and **Gemini**. It is a single ~11 MB native binary written in [Blood](https://github.com/anomalyco/blood) that speaks 4 wire protocols across 7 providers. On a 200 KB request it adds **~0.32 ms p95 cold** in Balanced mode and **4 µs warm** — and **< 1 ms live p95** across Claude Sonnet 5.6 (`879 µs`), Claude Opus 5.6 (`902 µs`), GPT-6.3 Astra (`764 µs`), and Muse Ember 1.1 (`775 µs`). Zero extra LLM calls. Zero telemetry.

```sh
curl -fsSL https://raw.githubusercontent.com/monabji/blood-transfusion/main/install.sh | sh
```

<sub>Prebuilt SHA-256 verified binaries for **macOS Apple Silicon (`darwin-aarch64`)**, **Linux x86_64**, and **Linux ARM64 (`linux-aarch64`)**. Falls back automatically to building from source with [Blood](https://github.com/anomalyco/blood) `v0.0.24`.</sub>

```sh
transfusion audit --png --copy         # 100% offline Billing Autopsy card from your local agent logs
transfusion on --mode=balanced         # Start local :7777 proxy (smart OpenCode provider linking)
transfusion tune --apply               # Reversible model-aware compaction & output caps (--undo anytime)
transfusion receipt --png --copy       # Copy 2400×1260 live Donor Card PNG straight to clipboard
```

---

## Audit your hidden spend in 1 second (100% offline)

Before you even turn on a proxy, `transfusion audit` scans your existing local **Claude Code**, **Codex**, and **OpenCode** logs read-only — finding unused MCP servers, Fast-mode 2× surcharges, unused skills, Haiku >100K 5× cliff hits, and past silent cache busts. Run `transfusion audit --png --copy` to copy a strictly anonymized 2400×1260 **Billing Autopsy** card (zero server names, skill names, file paths, or secrets):

![Blood Transfusion Billing Autopsy Card](assets/audit-autopsy-live.png)

<sub>Generated 100% offline by `transfusion audit --png` from local agent histories (`1,148` sessions, `39,246` requests). Private MCP names, skill names, project names, and paths are never rendered on the card.</sub>

---

## Find the exact byte that broke your cache

Agents resend the entire conversation on every turn. That is affordable only while the prefix stays byte-identical, because providers bill cached prefixes at 2–5% of the uncached rate. If an MCP server mutates a single character in a tool description, everything after it is billed again at full price. Nothing errors, and the agent keeps working.

| Model | Cached input, per 1M | Uncached input, per 1M | Price of a miss |
|---|---:|---:|---:|
| Claude Sonnet 5.6 | $0.10 | $2.00 | **20×** |
| Gemini Helium | $0.075 | $1.50 | **20×** |
| DeepSeek v4.1 Flash | $0.003 | $0.15 | **50×** |

<sub>List prices from [`pricing.blood`](src/metrics/pricing.blood). Anthropic cache writes cost 1.25×–2.0× plain input, so a real Sonnet miss can exceed 20×.</sub>

The proxy compares consecutive requests, alerts you live when the hit rate collapses, and shows the exact byte diff:

```sh
transfusion inspect --cache-diff          # The latest bust
transfusion inspect --cache-diff --all    # Every bust on record
```

**Example output** (illustrative data, real format):

```text
CACHE BUST
──────────────────────────────────────────────────────────────────────────────
Culprit   MCP 'jira' mutated tool 'list_issues'
Where     tools, byte 18342 of the outgoing body
Cache     97.1% → 0.0% hit in 42.0s
Cost      $0.2664 wasted, 28.8x the price of a cache hit (96.0K tokens missed)
Request   req_example_42  after req_example_41
          claude-sonnet-5-6  anthropic  2026-12-29T09:12:41Z

- before …ription":"List issues. 7 open in this sprint"
+ after  …ription":"List issues. 8 open in this sprint"
                                 ^ first difference

Fix       Pin or restart that MCP server so its tool list and descriptions stay fixed, or disable it if unused.
```

It also classifies timestamps and UUIDs in prompts, rewritten history, model switches, changed settings, and upstream provider evictions.

---

## Real numbers (174 live paired A/B runs · 348 agent sessions)

Everything in this section comes straight from [`BENCHMARKS.md`](BENCHMARKS.md) and its checked-in [raw JSONL traces](bench/results/), including every metric that doesn't flatter us.

![Blood Transfusion Donor Card](assets/receipt-v3-live.png)

<sub>A real 2400×1260 Retina PNG rendered by `transfusion receipt --png` from the proxied treatment side of all **174 live paired v3 A/B sessions** (`1,069` requests across 5 frontier models: `950 µs p95 < 1 ms`, `3.0 MB` removed, `~751.2K` tokens trimmed, `Logs 63.0% / Junk 37.0%`). The card's `$0.31` is the proxy's conservative per-request estimate; the exact matched vanilla-vs-treatment API bills are below.</sub>

### Live paired v3 A/B coding benchmarks

Across **174 complete pairs (348 live coding agent sessions)** on 24 real Python & Node.js bug-fix tasks, each pair ran vanilla (`--passthrough`) vs Blood Transfusion (`--mode=balanced`) on fresh repo copies with alternating arm order across tasks and reps, verified against the same visible and hidden tests. Arrows read **vanilla → treatment**.

| | Claude Sonnet 5.6 | DeepSeek v4.1 Flash | Muse Ember 1.1 | Claude Opus 5.6 | GPT-6.3 Astra |
|---|---:|---:|---:|---:|---:|
| Matched pairs (runs) | **50** (100) | **50** (100) | **50** (100) | **12** (24) | **12** (24) |
| Pass@1 solved | 47/50 → **47/50** | 49/50 → **50/50** | 50/50 → **50/50** | 11/12 → **11/12** | 11/12 → **11/12** |
| Real API bill Δ | **-5.0%** (`38/50` cheaper) | **-10.6%** (`37/50` cheaper) | **-6.1%** (`30/50` cheaper) | **-8.0%** (`10/12` cheaper) | `+3.8%` *(0 B trimmed)* |
| Cache hit rate | 84.3% → **84.8%** | 82.6% → **84.8%** | 91.7% → **92.9%** | 82.6% → **83.1%** | 86.7% → **86.7%** |
| Est. tokens trimmed | 55.9K | **162.8K** | **556.6K** | 36.9K | 0 |
| End-to-end wall time | 1,027.6 → **1,017.1 s** (`-1.0%`) | 1,628.8 → 1,669.1 s (`+2.5%`) | 1,653.4 → 1,688.4 s (`+2.1%`) | 274.0 → **262.7 s** (`-4.1%`) | 295.2 → **287.3 s** (`-2.7%`) |
| Live proxy p95 (`prep` p95) | **879 µs** (`698 µs`) | 1,216 µs (**`814 µs`**) | **775 µs** (`673 µs`) | **902 µs** (`740 µs`) | **764 µs** (`508 µs`) |
| Fail-open events | **0** | **0** | **0** | **0** | **0** |

**Read these with care:**

- **Statistically significant cost savings on short ~20–30s tasks:** Across all 174 pairs, total API-billed spend fell from `$14.737` to `$13.960` (**`-5.3%`**) with Pass@1 rising `168/174 → 169/174` and **0 fail-open events**. Paired t-tests confirm significance on **Sonnet 5.6** (`t = -3.23`, `p = 0.002`), **DeepSeek v4.1 Flash** (`t = -2.81`, `p = 0.007`), and **Opus 5.6** (`t = -2.37`, `p = 0.037`).
- **Why savings are 5–11% here vs 27–70% in longer sessions:** These 24 catalog tasks are tiny ~100-line single-file repos (so the `>250`-line code slicer and file-reread deduplicator rarely trigger — `Logs` and `Junk` alone drove all `812K` trimmed tokens!). On **GPT-6.3 Astra**, Codex read tiny files cleanly and triggered `0` bytes of compression, so its `+3.8%` delta (`t = +0.64`) is pure run-to-run sampling noise on an untouched prompt. In multi-turn reviews and longer sessions (see [`BENCHMARKS.md`](BENCHMARKS.md#prior-paired-studies-consolidated-summary)), savings reached **26.8%–69.7%**.
- **Wall time & latency:** End-to-end wall time improved on **Sonnet 5.6 (-1.0%)**, **Opus 5.6 (-4.1%)**, and **GPT-6.3 Astra (-2.7%)**, and was `+2.1%–2.5%` slower on DeepSeek and Muse Ember. Live `proxy_us` p95 is strictly **< 1 ms** on 4 of 5 models (`764–902 µs`), and request-prep `prep_us` p95 is **< 1 ms on all 5 models** (`508–814 µs`; DeepSeek's extra `~400 µs` is passive post-flush response stream tapping, which never delays downstream chunks).
- **Gemini Helium** native `/v1beta` support is verified by loopback end-to-end and prefix-invariance tests; no live paired run yet.

### Proxy speed & memory (Blood vs Node.js vs Python)

Release build (`transfusion 0.1.0`), 200 KB `bench-spike` suite:

| Path | p50 | p95 | p99 |
|---|---:|---:|---:|
| Warm end-to-end | 4 µs | **4 µs** | 6 µs |
| SSE tap — Anthropic, 1,000 deltas | 12 µs | **12 µs** | 29 µs |
| SSE tap — OpenAI Chat / DeepSeek, 1,000 deltas | 13 µs | **17 µs** | 26 µs |
| Request framing (200 KB) | 26 µs | **28 µs** | 78 µs |
| Cold, Safe mode (200 KB) | 248 µs | **304 µs** | 334 µs |
| Cold, Balanced mode (200 KB) | 293 µs | **321 µs** | 328 µs |

Replaying 500 recorded payloads of up to 2 MiB (Balanced mode), Blood hit **1.6 ms p95** (183.8 MiB RSS) vs **30.0 ms p95** for our identical Node.js reference (521.3 MiB RSS, **19× slower**) and **68.5 ms p95** for Python (258.3 MiB RSS, **43× slower**), with 100% matching output hashes across all 500 payloads.

---

## How prefix-stable compression works

![How Prefix-Stable Compression Works](assets/how-it-works.png)

<sub>200 KB p95. Naive breaks (`9/37`) measured in Balanced/Aggressive modes on the 15-turn cache-integrity fixture (with a SQLite restart at turn 8). 20×–50× is the list-price gap between cached and uncached input.</sub>

1. **One local gateway.** Anthropic Messages, OpenAI Chat, OpenAI Responses, and native Gemini all flow through `127.0.0.1:7777` to Anthropic, OpenAI, Google, OpenCode Zen, OpenCode Go, DeepSeek, and OpenRouter.
2. **Compress once, replay byte-identically.** Each `tool_result` is compressed once on the turn it first appears, memoized in `bsqlite` + bounded LRU, and replayed bit-for-bit on every later turn — **0/37 prefix breaks** even across proxy restarts.
3. **Strip noise, keep failures & line numbers.** Pure, effect-free Blood passes compact test/build logs, JSONL streams, lockfiles, minified bundles, binary/ELF dumps, and repeated file reads. Balanced mode excerpts large (`>250`-line) code reads while preserving verbatim line numbers and passing explicit `offset`/`limit` reads through 100% raw.
4. **Deduplicate repeated screenshots.** The first copy of an image stays untouched; byte-identical repeats in the same session become a short deterministic text stub.
5. **Preserve client cache lifetimes & fill gaps.** Client-managed `cache_control` TTLs are preserved untouched on the live proxy path; large Anthropic requests (`>= 4 KB`) missing breakpoints automatically receive `5m` markers. Opt into `5m` Claude Code cache TTL per session with `transfusion run --short-cache`.
6. **Tune each agent safely.** `transfusion tune` previews model-aware compaction windows (`193K` Sonnet, `100K` Haiku, `200K` Opus, `130K` Codex) and OpenCode `32 KB` tool-output caps. `--apply` backs up configs first; `--undo` restores them cleanly.

---

## Built-in arterial TUI (`transfusion` / `transfusion demo`)

Run `transfusion` on its own for the interactive terminal app — toggle filtering, switch modes, watch live EKG request pulses, inspect before/after diffs, and export Donor Cards. Run `transfusion demo` to explore it immediately with sample data:

<table>
  <tr>
    <td><img src="assets/app-home.png" alt="Blood Transfusion TUI Home" /></td>
    <td><img src="assets/app-vitals.png" alt="Blood Transfusion TUI Vitals" /></td>
  </tr>
</table>

---

## Usage

```sh
# 1. Offline audit & shareable Billing Autopsy card (read-only, zero proxy)
transfusion audit
transfusion audit --png --copy            # 2400×1260 strictly anonymized PNG to clipboard
transfusion lean                          # Cost breakdown per MCP server and skill

# 2. Always-on local proxy (smart OpenCode linking: only links your authenticated providers)
transfusion on --mode=balanced
transfusion status
transfusion tune                          # Preview compaction/cap tuning, then --apply (--undo anytime)
transfusion off                           # New sessions go straight to the provider

# 3. Or wrap one session without touching global config
transfusion run --mode=balanced --lean -- claude --model claude-sonnet-5-6
transfusion run --mode=balanced --lean --codex-chatgpt -- codex
transfusion run --mode=balanced -- opencode
transfusion run --mode=balanced -- gemini

# 4. Inspect diffs, cache busts & share Donor Cards
transfusion stats --days 7
transfusion inspect last --unified        # Exact before/after diff of what was stripped
transfusion inspect --cache-diff          # Exact byte & culprit behind any silent cache bust
transfusion receipt --png --copy          # 2400×1260 Donor Card PNG straight to clipboard
```

### Modes and flags

| Option | What it does |
| --- | --- |
| `--mode=safe` (default) | Caching, log compaction, and file, image, and junk dedup |
| `--mode=balanced` | Adds query-aware code excerpts with verbatim line numbers |
| `--mode=aggressive` | Also deterministically minifies tool schemas from turn 1 onward |
| `--passthrough` | Records real usage telemetry and forwards original bytes untouched |
| `--standard-tier` | Rewrites OpenAI/Codex `priority`/`fast` requests to standard tier |
| `--short-cache` (`run` only) | Sets `CLAUDE_CODE_PROMPT_CACHE_TTL=5m` for that session |
| `--keepalive` | Opt-in 5m cache pings for active Anthropic sessions `>= 80K` tokens (small billed requests) |
| `--lean` (`run` only) | Applies calibrated compaction windows for that session (`193K` Sonnet, `100K` Haiku, `200K` Opus, `130K` Codex) |
| `--all-providers` (`on` only) | Links all 7 OpenCode providers instead of only your authenticated ones |

---

## Guarantees

- **Prompt-cache prefix invariance.** Compressed blocks replay byte-identically (`0/37` prefix breaks across all modes, including a mid-session SQLite restart).
- **Edit-safety.** Kept code is never renumbered or reindented. Reads with explicit `offset`/`limit` or shell range commands pass through 100% raw.
- **Fail-open proxy.** Any JSON parse, cache I/O, or compression failure immediately forwards the unmodified request upstream.
- **Zero-buffer SSE streaming.** Every SSE chunk is flushed downstream immediately; passive usage tapping runs after the write.
- **Local & private.** Binds strictly to `127.0.0.1`. API keys, bearer tokens, cookies, and `?key=` parameters are never logged, persisted, or rendered on cards.

---

## Build from source

With [Blood](https://github.com/anomalyco/blood) `v0.0.24` installed:

```sh
curl -fsSL https://blood-lang.org/install.sh | sh -s -- --version v0.0.24
export PATH="$HOME/.blood/bin:$PATH"
git clone https://github.com/monabji/blood-transfusion.git
cd blood-transfusion
blood pkg fetch
blood build --release -o ./transfusion
```

## Docs and benchmarks

- [`BENCHMARKS.md`](BENCHMARKS.md): all 174 live paired runs, microbenchmarks, cache-integrity proof, and honest engineering log of dropped experiments
- [`bench/README.md`](bench/README.md): reproduce every benchmark yourself
- [`scripts/demo.sh`](scripts/demo.sh): 20-second read-only terminal demo
- [`docs/blood-notes.md`](docs/blood-notes.md): verified Blood `v0.0.24` toolchain & stdlib notes

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
