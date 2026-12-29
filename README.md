https://github.com/user-attachments/assets/d5a0cd22-d4d7-4c19-8b4f-f8a081b5e6dd

# Blood Transfusion

**Your coding agent's prompt cache breaks silently. See the exact byte that broke it, and stop paying to resend the same context.**

Blood Transfusion is a local, prompt-cache-aware proxy for Claude Code, Codex, OpenCode and Gemini. It is a single ~11 MB native binary written in [Blood](https://github.com/anomalyco/blood) that speaks 4 wire protocols across 7 providers. On a 200 KB request it adds under 0.3 ms p95 cold in Balanced mode and 4 µs warm. It makes no extra LLM calls and sends no telemetry anywhere.

```sh
curl -fsSL https://raw.githubusercontent.com/monabji/blood-transfusion/main/install.sh | sh
```

<sub>Prebuilt binaries are verified against their SHA-256 checksums. If there is no build for your platform, the script compiles from source, which needs [Blood](https://github.com/anomalyco/blood) `v0.0.24`.</sub>

```sh
transfusion audit                      # Offline cost & silent cache-bust audit across all agents
transfusion on --mode=balanced         # Start local :7777 proxy (smart OpenCode provider linking)
transfusion tune --apply               # Reversible model-aware compaction & output caps (--undo anytime)
transfusion receipt --png --copy       # Copy 2400x1260 arterial Donor Card PNG straight to clipboard
```

![Blood Transfusion Donor Card](assets/receipt-v3-live.png)

<sub>A real 2400×1260 Retina PNG rendered by `transfusion receipt --png` from the proxied side of our 30 live paired v3 A/B sessions (`Sonnet 5.6`, `DeepSeek v4.1 Flash Free`, `Muse Ember 1.1 Free`). Its $0.04 is the proxy's own estimate from removed text; the paired bill comparison is [below](#real-numbers).</sub>

---

## Find the byte that broke your cache

Agents resend the whole conversation on every turn. That is affordable only while the start of the request stays byte-identical, because providers bill a cached prefix at a small fraction of the normal rate. If an MCP server changes one character in a tool description, everything after it is billed again at full price. Nothing errors, and the agent keeps working.

| Model | Cached input, per 1M | Uncached input, per 1M | Price of a miss |
|---|---:|---:|---:|
| Claude Sonnet 5.6 | $0.10 | $2.00 | **20×** |
| Gemini Helium | $0.075 | $1.50 | **20×** |
| DeepSeek v4.1 Flash | $0.003 | $0.15 | **50×** |

<sub>List prices from [`pricing.blood`](src/metrics/pricing.blood). Anthropic cache writes cost more than plain input, so a real Sonnet miss can exceed 20×.</sub>

The proxy compares consecutive requests, warns you live when the hit rate collapses, and shows what changed:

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

It also identifies timestamps and UUIDs in prompts, rewritten history, model switches, changed settings, and evictions on the provider's side.

**You can check before enabling the proxy.** `transfusion audit` finds past silent cache busts in your existing Claude Code, Codex and OpenCode logs, 100% offline. The byte-level diff needs the proxy, because those logs don't contain the full requests.

---

## Real numbers

Everything in this section comes from [`BENCHMARKS.md`](BENCHMARKS.md) and its [raw results](bench/results/), including the parts that don't flatter us.

### Live paired v3 A/B benchmarks

There are 30 complete pairs of real bug-fix tasks. Each task ran with and without Blood Transfusion on fresh copies, with the same visible and hidden tests. Arrows read without → with.

| | Claude Sonnet 5.6 | DeepSeek v4.1 Flash Free | Muse Ember 1.1 Free |
|---|---:|---:|---:|
| Complete pairs | 12 | 10 | 8 |
| Tasks solved | 11/12 → 11/12 | 9/10 → **10/10** | 8/8 → 8/8 |
| API cost | **-7.35%** | free | free |
| Cache hit rate | 83.7% → **85.3%** | 80.8% → **87.7%** | 85.6% → **87.5%** |
| Est. tokens trimmed | 12.3K | 67.5K | 30.8K |
| Median TTFT | 1,670 → **1,606 ms** | 2,040 → **1,996 ms** | 2,452 → 2,564 ms |
| Total agent time | 235.5 → 240.4 s | 233.2 → 288.6 s | 260.1 → 286.9 s |
| Fail-open events | 0 | 0 | 0 |

**Read these with care:**

- **Total time went up on all three models.** TTFT improved slightly on two. We don't claim faster task completion here.
- **The Sonnet saving is small and includes a cold start.** These tasks take about 20 seconds each, and the very first run, without the proxy, paid for a colder cache. Leaving that pair out, the saving is 5.1%. Cost is provider-reported usage at API rates, so a subscription bill may differ.
- **Muse Ember had 10 pairs.** Two hit `429` rate limits and are left out above. [`BENCHMARKS.md`](BENCHMARKS.md) counts them as failures on both sides, 8/10 → 8/10.
- **Gemini Helium has no live paired run yet.** Its native `/v1beta` support is verified by loopback end-to-end and prefix-invariance tests.

### Proxy overhead

Release build, 200 KB `bench-spike` suite:

| Path | p95 |
|---|---:|
| Warm end-to-end | **4 µs** |
| SSE tap, 1,000 deltas | **12 µs** |
| Request framing | **24 µs** |
| Cold, Safe mode | **261 µs** |
| Cold, Balanced mode | **295 µs** |

Larger requests take longer. Replaying 500 recorded payloads of up to 2 MiB, p95 was 1.6 ms for Blood, 30.0 ms for our Node.js reference and 68.5 ms for Python. In the live runs above, p95 was 1.1 ms on Sonnet and 2.7 ms on DeepSeek.

### What it does for each model

| Model | What Blood Transfusion changes | Measured so far |
|---|---|---|
| **Claude Sonnet 5.6** | 5-minute tail cache. `autoCompactWindow` of **`193K`**, which compacts near the ~160K sweet spot because Claude Code 2.1.358 compacts ~33K below the window | **-7.35%** live v3 · **-47.3%** on short jobs with `--local-tools` |
| **Claude Haiku 5.5** | `100K` window, to stay under the 5× price step at 100K | **-39.2%** on short jobs with `--local-tools` · **-69.7%** on 14-turn reviews |
| **Claude Opus 5.6** | 5-minute tail cache, `200K` window | No paired run yet |
| **DeepSeek v4.1 Flash / Free** | Re-read dedup, log compaction, background compaction, `32 KB` tool output cap | **80.8% → 87.7%** cache hit, live v3 |
| **Muse Ember 1.1 Free** | Same OpenCode tuning, plus a guard against binary dumps | **85.6% → 87.5%** cache hit, live v3 |
| **Gemini Helium** | Native `/v1beta` proxy, `functionResponse` compression, thinking tokens billed correctly | Loopback tests only |
| **GPT-6.3 Astra** | `130K` compaction, optional `--standard-tier` to turn off Fast-mode pricing | No paired run yet |

The short-job and review results are from earlier, smaller studies. `--local-tools` also gives the agent fewer tools, so those savings aren't from the proxy alone. In a separate 24-fix Haiku study, Safe and Balanced cost 0.7–0.8% *more*. That and the [experiments we dropped](BENCHMARKS.md#what-didnt-work-honest-engineering-log) are written up too.

---

## How it works

1. **One local gateway.** Anthropic Messages, OpenAI Chat, OpenAI Responses and native Gemini all go through `127.0.0.1:7777`, to Anthropic, OpenAI, Google, OpenCode Zen, OpenCode Go, DeepSeek and OpenRouter.
2. **Compress once, replay exactly.** Each tool result is compressed when it first appears. Later turns resend the same bytes, so compression never breaks your cache.
3. **Remove noise, keep errors.** It collapses test and build logs, JSONL events, lockfiles, directory listings, binary dumps and repeated file reads. Balanced mode also excerpts large code reads, with original line numbers and explicit markers for omitted ranges.
4. **Send duplicate images once.** The first copy of a screenshot is untouched. Exact repeats become a short text stub.
5. **Cheaper Anthropic cache writes.** The conversation tail uses 5-minute writes instead of 1-hour ones, which are 37.5% cheaper at list price. It backs off when a session pauses. Requests with no `cache_control` markers get breakpoints added.
6. **Tune each agent.** `transfusion tune` previews compaction windows and output caps per model. `--apply` backs up your config first, and `--undo` restores it.

### OpenCode linking that keeps your model list clean

`transfusion on` links OpenCode Zen plus only the providers you already use, so `opencode models` doesn't fill up with ones you can't call. It checks:

- provider names in `auth.json`
- `integration_id` in `opencode.db`, opened read-only
- API key environment variables
- providers configured in `opencode.json`

Stored credential values are never kept. To link all seven providers anyway, use `transfusion on --all-providers`.

---

## Usage

```sh
# See where the money goes (read-only)
transfusion audit
transfusion lean                          # Cost of each MCP server and skill

# Always on
transfusion on --mode=balanced
transfusion status
transfusion tune                          # Preview changes, then add --apply
transfusion off                           # New sessions go straight to the provider

# Or wrap one session without touching global config
transfusion run --mode=balanced --lean -- claude --model claude-sonnet-5-6
transfusion run --mode=balanced --lean --codex-chatgpt -- codex
transfusion run --mode=balanced -- opencode
transfusion run --mode=balanced -- gemini

# Check what it did
transfusion stats --days 7
transfusion inspect last --unified        # Exactly what was removed
transfusion inspect --cache-diff          # What broke the cache
```

Run `transfusion` on its own for the interactive app, or `transfusion demo` to explore it with sample data.

### Share a Donor Card

```sh
transfusion receipt --png [--out receipt.png] [--copy]
```

- **Rendering** uses the first available of `rsvg-convert`, `resvg`, `magick` or `qlmanage` (macOS).
- **`--copy`** puts the image on your clipboard with `wl-copy`, `xclip` or `osascript` (macOS).
- **Other formats:** `--svg` needs no renderer, and `--md` gives you text. Add `--since 7d` to limit the period.

### Modes and flags

| Option | What it does |
| --- | --- |
| `--mode=safe` (default) | Caching, log compaction, and file, image and junk dedup |
| `--mode=balanced` | Adds code excerpts with original line numbers |
| `--mode=aggressive` | Also shortens tool schemas, identically from the first turn |
| `--passthrough` | Records usage and forwards the original bytes |
| `--standard-tier` | Moves OpenAI/Codex Fast-mode requests to the default tier |
| `--keepalive` | Opt-in cache pings for active Anthropic sessions of 80K tokens or more. These are small billed requests |
| `--lean` (`run` only) | Sets compaction for that session: `193K` Sonnet, `100K` Haiku, `200K` Opus, `130K` Codex with `--standard-tier` |

---

## Guarantees

- **Your cache prefix stays stable.** Compressed blocks replay byte-identically. The 15-turn integrity test had 0 prefix breaks in every mode, including a database restart midway.
- **Edits stay safe.** Kept code is never renumbered or reindented. Reads with an explicit `offset` or `limit` pass through untouched.
- **It fails open.** If parsing, caching or compression fails, your original request is forwarded unmodified.
- **Streaming isn't buffered.** Each SSE chunk is forwarded as it arrives.
- **It stays local.** It listens on `127.0.0.1` only. API keys, cookies and bearer tokens are never logged, stored or put on receipts.

---

## Build from source

With [Blood](https://github.com/anomalyco/blood) `v0.0.24` installed:

```sh
git clone https://github.com/monabji/blood-transfusion.git
cd blood-transfusion
export PATH="$HOME/.blood/bin:$PATH"
blood build --release -o ./transfusion
```

## Docs and benchmarks

- [`BENCHMARKS.md`](BENCHMARKS.md): every result, including the experiments that failed
- [`bench/README.md`](bench/README.md): run the benchmarks yourself
- [`scripts/demo.sh`](scripts/demo.sh): a 20-second terminal demo that doesn't change your config
- [`docs/blood-notes.md`](docs/blood-notes.md): notes on the Blood toolchain
