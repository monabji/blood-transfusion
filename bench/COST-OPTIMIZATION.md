# Cost Optimization Investigation & Deliverables (2026-12-29)

Offline forensic audit of recorded Claude Code (`~/.claude/projects`, 256 JSONL files) and Codex (`~/.codex/sessions`, 190 JSONL files) sessions, cross-referenced against `~/.transfusion/transfusion.sqlite` (read-only) and `src/metrics/pricing.blood` list rates. No live provider quota was spent.

## Baseline Bill Reproduced (API List Rates)

| Model (Agent) | Deduplicated Requests | Total USD | Key Cost Drivers |
|---|---:|---:|---|
| Claude Opus 5.6 (Claude Code) | 4,224 | $655.02 | 1h writes $300.30 (45.8%), output $167.81 (25.6%), reads $161.85 (24.7%), 5m writes $25.03 (3.8%) |
| Claude Sonnet 5.6 (Claude Code) | 1,545 | $98.11 | 1h writes $39.11 (39.9%), reads $26.08 (26.6%), output $24.39 (24.9%), 5m writes $8.52 (8.7%) |
| Claude Haiku 5.5 (Claude Code) | 1,936 | $11.91 | Reads $7.40 (62.1%), 5m writes $3.00 (25.2%), 1h writes $0.99 (8.3%), output $0.53 (4.4%); **87.1% above 100K 5x cliff** |
| GPT-6.3 Astra (Codex) | 2,729 | $179.33 | Reads $111.18 (62.0%), uncached input $39.97 (22.3%), output $28.19 (15.7%); Fast mode 0% in these logs |
| GPT-6 Luna (Codex) | 3,465 | $2.86 | Reads $1.57 (54.9%), uncached input $1.07 (37.4%), output $0.22 (7.7%) |

---

## Item 1 — Cache Lost Within Five Minutes ($24 on Opus in 61 Cases)

**Reproduced exact figure:** Across all 4,224 deduplicated Opus 5.6 requests, there were **82** cache drops (`prev_cached - cache_read > 2,000` and `cache_write > 2,000`) totaling **$57.85** (8.8% of the Opus bill): **61 cases under 5 minutes ($23.88 gross, $23.27 net over read rate)** and 21 cases at 5+ minutes ($33.97).

### Forensic Classification (100% of all 61 Opus `<5m` cases)

| Root Cause | Owner | Cases | Gross USD | Share | Evidence |
|---|---|---:|---:|---:|---|
| Auto-compaction (`compact_boundary`, `trigger=auto`) | Client + measurement classification | 59 | $21.16 | 88.6% | Every case fired at 312K–371K cached tokens (median 364K), summarizing into 27K–99K (median 42.6K). In 58/59 cases, `system+tools` cache stayed warm (`cr = 15.9K–23.6K`). In 1/59 (`7a3a60f5`, $0.53, proxied `balanced` with 0 bytes stripped), `cr` dropped to 0 because Claude Code simultaneously merged `shape.system` (`3->2` blocks) and changed the `Agent` tool schema on process restart ($0.19 extra). **11/11** Sonnet `<5m` drops ($1.87) are also 100% auto-compactions. |
| Session-resume `tool_result` reorder/re-serialization bug | Client (direct Anthropic, unproxied) | 1 | $1.81 | 7.6% | `886d4356` (`2026-12-25 08:50:20`, `dt=188.4s`, `provider=anthropic`). `shapeHash` and `betas` were identical. On process restart (`firstReportForThreadInProcess: true`), `messages[15]` of 60 changed hash: two `tool_result` blocks swapped order and the error block grew `148B -> 716B`. Anthropic kept the 23,602-token `system+tools` cache, emitted `thinking_drop (prefix_mismatch)` from message 18 onward, and rewrote 226,024 tokens. |
| Turning Transfusion ON mid-session (`ANTHROPIC_BASE_URL`) | Client + proxy-switch interaction | 1 | $0.92 | 3.9% | `8ff400f0` (`2026-12-28 11:03:48`, `dt=21.1s`, 5s after proxy startup at `11:03:43.529`). Switching from `provider=anthropic` to `customEndpoint` caused Claude Code to drop `prompt-caching-scope-2026-01-05` (`scope: "global"`), `message-threads-2026-12-01`, `mid-conversation-system-clear-at-2026-08-21`, and `cache-diagnosis-2026-04-07`, breaking the 114K cache (`cr=0, cw=117,796`, 0 bytes stripped by proxy). Turning the proxy OFF 9 minutes later caused a symmetric $1.19 miss at `dt=5.6m`. |
| Proxy-caused in-session cache breaks | Proxy | 0 | $0.00 | 0.0% | Across all 403 Opus requests in `~/.transfusion/transfusion.sqlite`, **0** in-session cache drops occurred. |
| Unexplained provider evictions `<5m` | Provider | 0 | $0.00 | 0.0% | Zero unexplained evictions within 5 minutes. |

- **Already mitigated:** 55 of the 59 Opus post-compaction writes paid the `1h` rate ($8/MTok). The already-built 5-minute tail cache (`src/cache/lifetime.blood`) converts them to `5m` ($5/MTok), cutting **$7.62** (37.5%) off those compactions with zero prompt changes.
- **Side finding (`customEndpoint` global cache tax):** Routing via `ANTHROPIC_BASE_URL` causes Claude Code to drop `scope: "global"` on `system[1]`. Direct sessions started warm on `83/84` Opus starts (`avg cr = 19,144`) and `22/22` Sonnet starts (`avg cr = 20,591`), while `customEndpoint` starts cold on idle hours (`0/2` in JSONL, `4/10` warm in `transfusion.sqlite`). Estimated cold-hour tax: ~$6–$10 (~1.0% of Opus bill, below the 3% bar and risky to spoof).
- **Maximum saving from a new Item 1 proxy fix:** <0.4% (client resume bug + one-time mid-session switch).
- **Measured saving:** $0.00 (no proxy fix written).
- **Effect on quality:** None.
- **Verdict:** **REJECT** writing a proxy fix for Item 1.

---

## Item 2 — Lean Start (`transfusion lean`)

- **Cause:** Every session pays to write startup context on cold starts and compactions, then re-reads it on every turn. Across the 167 real Claude Code sessions ($751.02 total billed), every 1,000 startup tokens costs **$2.62** (per-session exact attribution via `./transfusion lean`). Major unused/rarely-used items on this machine:
  - `producthunt` MCP (instructions + deferred lines): **~8.2K tok** in 117/167 sessions, called in **5/167 sessions** -> **$17.80 (2.4%)**.
  - `claude-artifacts` MCP (7 eager tools + instructions): **~5.7K tok** in 112/167 sessions, called **2 times total** (6 of 7 tools: 0 calls) -> **$12.85 (1.7%)**.
  - `claude.ai` Google Drive (`$1.92`, 1 session), Claude Docs (`$1.44`, 1 session), Gmail (`$0.98`, 0 sessions) -> **$4.34 (0.6%)**.
  - **52 of 60** listed Claude skills have **0 calls** (~4.6K avg tok/turn, including 25 `aws-*` skills) -> **$13.30 (1.8%)**.
  - **Combined recoverable Claude Code startup spend** (per-session exact attribution): **~5.6K avg tok/turn (~$14.65, 2.0%)** for strictly unused (0-call) items; **~16.7K avg tok/turn (~$48.66, 6.5%)** including rarely-used (`<5%` sessions) MCPs.
  - Codex (180 sessions, 6,277 requests, $183.53): 3 configured MCP servers (`blender`, `node_repl`, `aws-mcp`) with **0 calls** + **38/38** installed skills unused (~1.3K avg tok/turn, ~$1.77 / 1.0%, excluding any MCP server schemas loaded at startup).
- **Implementation:** Added read-only profiler `src/metrics/lean.blood` (`transfusion lean [--json] [--claude-dir PATH] [--codex-dir PATH]`). Works for **any user** by scanning local Claude Code and Codex session logs and configs with strictly per-session attribution (an item is billed only for sessions where it actually appeared). Runs in ~0.6s on 347 files, deterministic JSON output, 0 credentials logged, never disables anything silently.
- **Maximum possible saving** (turning off unused + rarely-used `<5%` MCPs and unused skills):
  - **Opus 5.6:** **~6.5%** on mixed everyday coding; 35–47% on short jobs.
  - **Sonnet 5.6:** **~6.5–7.3%** on mixed everyday coding; 39–47% on short jobs.
  - **Haiku 5.5:** **~10–11%** + delays crossing the 100K 5x cliff.
  - **GPT-6.3 Astra (Codex):** **~1–3%** on long sessions (more if MCP servers expose large schemas); **~6–10%** on short Luna jobs.
- **Measured saving:** Short Claude jobs already live-verified in `bench/SHORT-JOBS.md` at **-39.2% (Haiku)** and **-47.3% (Sonnet)** cost and **-18.3% to -19.4%** time with 12/16 solved in both arms. Long-session savings are offline-estimated (~6–7% Opus/Sonnet, ~11% Haiku, ~3% Astra) and depend on what each user chooses to disable.
- **Effect on quality:** **None** (read-only audit; disabling 0-call tools/skills does not affect tasks that never call them).
- **Verdict:** **SHIP** (`transfusion lean`).

---

## Item 3 — Warnings Before Expensive Steps (`src/metrics/warnings.blood`)

- **Cause & quantified exposure:**
  - **Haiku nearing/crossing 100K (5x price cliff):** 798/1,936 requests (41.2%) crossed 100K = **87.1% ($10.37)** of Haiku spend; the 5x tier penalty alone was **69.7% ($8.30)**.
  - **Returning after >1h idle (cold cache rebuild):** Opus **16 cases = $27.89 (4.3%)** (15/16 on >100K sessions, avg $1.84/rebuild); Sonnet **10 cases = $9.51 (9.7%)**; Astra **7 cases = $7.63 (4.3%)**.
  - **Very large sessions (>180K / >280K):** Opus spends **53.6%** above 200K; Sonnet **48.0%**; Astra **15.8%**.
  - **Codex Fast mode:** Doubles Astra cost (50% saving if turned off when enabled).
- **Implementation:** Added pure evaluator `src/metrics/warnings.blood` wired into proxy stderr advisories (post-stream, zero prep-path overhead), Live ANSI HUD (`Alert` line), TUI `Vitals` banner, `transfusion status`, and `transfusion stats`. Warns proactively before resuming stale `>=55m` sessions with `>=50K` cached tokens, when Haiku reaches `80K`/`100K`, when sessions reach `180K`/`280K`, and when Codex Fast mode is enabled. Never cuts context silently.
- **Maximum possible saving:** Up to ~4.3% Opus, ~9.7% Sonnet, ~69.7% Haiku, ~4.3% Astra (plus 50% if Codex Fast mode is on).
- **Measured saving:** Behavioral / user-dependent (not yet measured in long-term live use); realistic everyday capture is **~1–3% Opus, ~2–5% Sonnet, ~20–40% Haiku, ~1–2% Astra** when users start fresh on new tasks or compact Haiku before 100K.
- **Effect on quality:** **None** (strictly advisory; zero prompt or context changes).
- **Verdict:** **SHIP** (`src/metrics/warnings.blood`).

---

## Item 4 — Other Opportunities Audited (3% Bar)

| Candidate | Maximum Possible Saving | Verdict | Reason |
|---|---:|---|---|
| **5m vs 1h cache writes (`src/cache/lifetime.blood`, already built)** | **9.2% Opus ($60.24), 12.1% Sonnet ($11.85), 1.6% Haiku** | **KEEP AS-IS** | Replayed 6 alternative causal TTL policies (`always_5m` 3.6%, `reset_3/5/10` 0.3–5.1%, `pc<150K/200K/250K` 4.0–5.4%, `pcnt<=1` 7.8%): none beat the existing policy. Zero prompt changes. |
| Resetting `paused` after `>1h` idle in `lifetime.blood` | ~1.6% Opus (<$10 gross) | **DROP (<3%)** | Below 3% threshold; risks a second 5m lapse if the user pauses again. |
| Stripping/downscaling images in Opus sessions | 2.51% Opus ($16.42 across 816 images) | **DROP (<3%)** | Below 3% threshold and risks hurting visual/UI debugging accuracy. |
| Deduplicating exact repeated `tool_result` outputs on Opus | 0.2% of tool_result bytes | **DROP (<3%)** | Negligible after deduplicating by `tool_use_id`. |
| Restoring `scope: "global"` behind `ANTHROPIC_BASE_URL` | ~1.0% Opus (~$6–$10) | **DROP (<3%)** | Below 3% threshold and risky to mutate client `system`/beta headers. |
| Removing old command output / slicing code in everyday coding | Already failed live | **REJECT** | `bench/OLD-OUTPUT.md` (0% live saving, 31/35 vs 38/39) and `bench/PRELAUNCH.md` (-0.2% cost). |

---

## Honest Typical Everyday Coding Savings (By Model and Agent)

Conservative combined estimate for typical everyday coding (not best-case short jobs or read-only reviews), combining **already-built 5m cache writes** + **user-chosen Lean Start cleanup** + **heeding Expensive-Step Warnings** (zero text/context mutations, zero quality risk; long-term live validation still pending):

| Agent & Model | Automatic Proxy Savings (`lifetime.blood`) | + User-Chosen Lean Start (`transfusion lean`) | + Warnings (User-Dependent) | Honest Typical Everyday Coding Total |
|---|---:|---:|---:|---:|
| **Claude Code · Opus 5.6** | **~8–9%** *(offline replay: 9.2%, minus ~1% `customEndpoint` cold-hour tax)* | +~5–7% *(if unused/rare MCPs & skills disabled)* | +~1–3% *(avoiding >1h stale resumes)* | **~13–17%** *(~8% automatic without config edits)* |
| **Claude Code · Sonnet 5.6** | **~11–12%** *(offline replay: 12.1%, minus ~1% cold-hour tax)* | +~5–7% *(if unused/rare MCPs & skills disabled)* | +~2–5% *(avoiding >1h stale resumes)* | **~17–22%** *(~11% automatic without config edits)* |
| **Claude Code · Haiku 5.5** | **~1–2%** *(already mostly 5m)* | +~8–11% *(also delays 100K cliff)* | +~20–40% *(compacting/resetting before 100K 5x cliff)* | **~25–45%** *(~1–2% automatic; most gain is avoiding the 100K 5x cliff)* |
| **Codex · GPT-6.3 Astra** | **~0%** *(no 1h write surcharge; Safe log stripping ~0% on everyday coding)* | +~2–4% *(disabling unused MCPs & skills)* | +~1–2% *(or **50%** if Fast mode was enabled)* | **~3–6%** *(**~50%+** only if Fast mode was previously enabled)* |
| **Codex · GPT-6 Luna** | **~0%** | +~6–10% *(short jobs)* | +~1% | **~6–10%** *(mostly from lean startup on short sessions)* |

---

## Verification

- `blood check`: `ok: check`
- `blood lint`: 0 new warnings or advisories
- `blood test --release`: **325/325 passed** (`0` failed, `0` skipped), including new unit tests in `src/metrics/warnings_tests.blood` and `src/metrics/lean_tests.blood` (covering Haiku 80K/100K cliffs, >1h stale-session rebuild estimation, per-session attribution, determinism, and CLI parsing)
- `./transfusion bench-spike` (200 KB release microbenchmarks): framing `p95=28µs`, warm LRU `p95=7µs`, Phase 3 E2E `p95=4µs`, cold Safe `p95=222µs`, cold Balanced `p95=311µs`, stream tap `p95=11µs` (all well under `< 1 ms`)
- Determinism & privacy: `./transfusion lean --json` verified byte-identical across consecutive runs and clean of credential patterns; live proxy on port 7777 untouched throughout.
