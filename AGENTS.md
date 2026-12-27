# AGENTS.md — Blood Transfusion

**TRANSFUSION** is a local, sub-millisecond, prompt-cache-aware LLM proxy written in **Blood** (`anomalyco/blood`) that sits between AI coding agents (Claude Code, OpenCode, Codex) and Anthropic/OpenAI APIs to cut token waste, lower billed cost, and speed up TTFT without hurting coding accuracy.

For the full build roadmap, milestones, and launch/virality deliverables, read [`PHASES.md`](./PHASES.md).

---

## 1. Non-Negotiable Invariants

Violating any of these breaks either user trust, billing, or agent accuracy:

1. **Prompt-Cache Prefix Invariance (CRITICAL)**
   - Never retroactively modify historical messages or `tool_result` blocks differently across turns.
   - Compress each `tool_result` **once** on the turn it first appears, memoize `(session_id, tool_use_id, content_hash, pass_ver) -> compressed_text` in `bsqlite` + in-memory LRU, and replay the **exact byte-identical** compressed bytes on all subsequent turns.
   - Never mutate `system` or `tools` mid-session. Any deterministic tool-schema minification must apply identically from turn 1 onward.
2. **Edit-Safety**
   - Never renumber lines or alter whitespace/indentation inside kept code hunks.
   - Every omitted code range must emit an explicit line-numbered marker (e.g., `// ... [lines 84-162 omitted by transfusion: fn parse_headers, fn validate_sig] ...`).
   - **Escape hatch:** If the agent explicitly requests an omitted range (`offset`/`limit`), pass that range through 100% uncompressed.
3. **Fail-Open Proxy**
   - If JSON parsing, session lookup, cache I/O, or any compression pass fails, **immediately forward the original unmodified request upstream** and log the error. Never drop, hang, or corrupt an API request.
4. **Zero-Buffer SSE Streaming**
   - Forward every SSE chunk to the client immediately as bytes arrive. Never buffer full responses. Tap `usage` metadata (`message_start`, `message_delta`, OpenAI `usage`) passively on the fly.
5. **Pure Compression Passes**
   - All modules under `src/compress/` must be pure (no `Fs`, `Net`, or clock effects in Blood's effect system) so they are 100% deterministic, fuzzable, and microbenchmarkable.
6. **Sub-Millisecond Hot Path**
   - Target `< 1ms` p95 proxy + compression overhead on 200KB payloads. Never add external LLM calls, heavy regex backtracking, or blocking disk syncs on the request path.

---

## 2. Blood Language & Toolchain Guardrails

- **Blood is pre-alpha (`v0.0.24`, Dec 2026).** Do **not** guess Rust/Zig/Go syntax or stdlib APIs from memory. Always verify against `blood guide`, `blood map --sig`, `blood show`, or compiler diagnostics before writing code.
- **Standard commands** *(verified against `package.blood` in Phase 0; ensure `~/.blood/bin` is on `PATH`)*:
  - Check & Lint: `blood check && blood lint`
  - Test: `blood test`
  - Build (release): `blood build --release -o ./transfusion`
  - Run: `blood run -- [ARGS...]`
- **Verified Blood APIs & Quirks:** See [`docs/blood-notes.md`](./docs/blood-notes.md) for verified `http`, `http.tls` (TLS 1.3 + SNI), `std.json`, `sql.sqlite`/`bsqlite`, capability grants, and compiler quirks.

---

## 3. Architecture & Module Boundaries

```text
src/
├── main.blood     # CLI: `transfusion`, `probe`, `bench-spike` (Phase 4: `run`, `stats`, `inspect`, `receipt`)
├── proxy/         # Local HTTP server (127.0.0.1:7777), upstream HTTPS/TLS 1.3, SSE tap, Anthropic/OpenAI codecs
├── cache/         # bsqlite/sql.sqlite persistence, session fingerprinting, prefix-stable LRU, file snapshots
├── compress/      # Pure passes: logs, dedup/diff, junk guard, query-aware slicer, tool minifier
├── metrics/       # Provider-accurate cost/savings math, live ANSI HUD, shareable receipts
└── bench/         # Corpus replay, latency microbench, cache-integrity checker
```

- `compress/` must **not** import `proxy/` or `cache/` (pass immutable inputs + return compressed output + stats).
- `proxy/` owns all network I/O and fail-open recovery.
- `metrics/` computes `$` saved using **actual provider-billed usage** (`input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`), never heuristic estimates alone.

---

## 4. Security & Privacy

- Bind strictly to `127.0.0.1` by default (never `0.0.0.0` unless explicitly flagged).
- **Never** log, print, or store `x-api-key`, `Authorization`, or bearer tokens in `bsqlite`, HUD, receipts, or debug dumps.
- Keep all local SQLite databases (`*.db`, `*.sqlite`) and captured session traces gitignored.

---

## 5. Verification Gates (Definition of Done)

Every PR or phase milestone touching compression or proxying must pass:
1. **Determinism test:** Same input run twice produces byte-identical output.
2. **Prefix-stability test:** Multi-turn session replay keeps the prefix hash identical up to every `cache_control` breakpoint.
3. **Fail-open test:** Malformed JSON, binary blobs, and empty payloads forward cleanly without errors.
4. **Latency check:** `< 1ms` p95 processing time on 200KB test payloads.
5. **Honest metrics:** Any reported savings or speedup must cite real API usage fields and end-to-end task cost/time (including output tokens and retry turns).

### Commit Practices
- Split phase work into multiple small, focused commits, each representing one coherent change (for example, a module, behavior, documentation update, or verification step). Avoid bundling an entire phase into a single commit.
- Keep each commit reviewable and internally consistent; include the relevant implementation, documentation, and verification changes together when they describe the same unit of work.

---

## 6. Multi-Agent & Model Routing

Three roles only. **Neon orchestrates; Astra and Claude do all the work — implementation and reviews alike.**

| Role | Provider / Model | Owns |
| :--- | :--- | :--- |
| **Orchestrator** | `antigravity` / `gemini-pro-orchestrator-neon` *(or `gemini-4-neon`)* | Phase plan, task breakdown, delegation, integration, and verifying the Section 5 gates before closing a phase. Delegates **both** implementation and review. **Writes no code** — no feature work, fixes, or `src/` edits; anything code-shaped gets delegated. |
| **Worker** | `codex` / `gpt-6.3-astra` (`reasoningEffort: "medium"` default, `"high"` for hard work) | Default implementer and reviewer. Most coding: proxy/TLS/SSE, cache/`bsqlite`, compression passes, tests, benchmarks. Also the independent reviewer for Claude's work and for hard debugging (Blood compiler/FFI workarounds, `<1ms` hot-path profiling, cache-busting/fail-open bugs). |
| **Worker 2** | Claude Code / `claude-opus-5-6` **only** (no 5.5), or Agy (`antigravity`) / `claude-opus-5-6` *(`claude-opus-5-5` on Agy is permissible **only if Claude Code has run out**)* (`thought_level: "medium"` default, `"high"` for non-trivial work) | Design-heavy implementation and second-opinion review: Pass 4 slicer heuristics + escape hatches, edit-safety reviews, CLI/ANSI HUD, benchmark methodology. Claude may come from **either Claude Code or Agy** — Neon uses whichever route has quota available and does not send work to a quota-exhausted route. Never use 5.5 on Claude Code, and never use 5.5 on Agy while Claude Code still has quota. |

### Delegation Rules

- **Neon never codes.** It plans, delegates, checks worker output against the Section 5 gates, integrates, and commits. If a code change is needed, Neon delegates it — including reviews, which Neon also assigns to Astra or Claude rather than doing itself.
- **No other Gemini workers.** Gemini quota is running out with no resets, so there is no Helium (or any other Gemini) worker pool. Neon is the only Gemini role, and it only orchestrates Astra and Claude.
- **Effort caps:** Astra is `medium` by default, `high` only for hard debugging or phase-gate reviews — never `xhigh`/`max`/`ultra`/`persistent`. Claude is `medium` by default, `high` only for design/non-trivial work — never above `high`.
- **Default routing:** Astra first for most implementation. Claude for design-heavy work and second opinions. The reviewer is never the author: Astra reviews Claude's diffs, and Claude (or a fresh Astra) reviews Astra's before a phase closes.
- **Briefing Claude carefully:** Claude is prone to guardrail refusals and sabotage-shaped failure modes (unasked refactors, scope creep, quietly weakening an invariant, truncated or off-brief output). So Neon must brief Claude narrowly and defensively: exact files owned, explicit out-of-scope list ("no opportunistic refactors, no extra features, no invariant changes"), the relevant Section 1 invariants, and the exact verification command to run. Neon (or Astra) then reviews Claude's actual diff before anything merges — Claude never self-integrates. If Claude refuses, drifts off-brief, or produces unusable output, Neon re-briefs narrower or re-delegates the task to Astra instead of accepting it.
- **Parallel edits:** Always give parallel editing subagents isolated checkouts (`isolation: "worktree"`) and disjoint module ownership (e.g., `src/compress/logs.bl` vs. `src/compress/dedup.bl`).
- **Briefing (all workers):** Every delegated task must state the exact files it owns, the relevant Section 1 invariants (especially **Prefix Invariance**, **Edit-Safety**, and **Fail-Open**), the out-of-scope items, and the exact verification command to run before finishing.
- **Cross-model review:** Before closing Phase 2 (prefix-stable store) or Phase 3 (compression passes), an independent reviewer who did not write the code reviews it — Astra for systems/cache/fail-open concerns, Claude for design/edit-safety concerns.

