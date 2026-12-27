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

## 6. Multi-Agent & Model Routing Guide

Use the main thread as the coordinator and delegate specialized or parallel work across models using their strengths:

| Role | Provider / Model | When to Use in This Project |
| :--- | :--- | :--- |
| **Coordinator (Lead)** | `antigravity` / `gemini-pro-orchestrator-neon` *(or `gemini-4-neon`)* | Owns phase plan, module boundaries, integrating worktrees, and verifying all Section 5 gates. Use **Orchestrator (Neon)** for multi-file/multi-phase builds (Neon plans, Helium executes fast); use **regular Gemini Neon** (`high`/`xhigh`) when doing tight, single-threaded debugging on Blood compiler/TLS internals. |
| **Fast Parallel Worker** | `antigravity` / `gemini-helium` | Parallel pure compression passes (`logs.bl`, `junk.bl`, `dedup.bl`), unit/determinism/regression test suites, fixture generation, Blood stdlib exploration, verification audits, and benchmark runner scripts. |
| **Deep Systems & Review** | `codex` / `gpt-6.3-astra` *(max `reasoningEffort: "high"`)* | Hard systems debugging (TLS 1.3, chunked SSE streaming, `bsqlite` concurrency, `<1ms` hot-path profiling), Blood pre-alpha compiler/FFI workarounds, and adversarial code reviews for cache-busting or fail-open bugs. |
| **Architecture, Slicing & Viral UX** | `antigravity` / `claude-opus-5-5` *(use `claude-opus-5-6` via `antigravity` once exposed; max `thought_level: "high"`)* | Reserved mostly for high-leverage design and non-trivial work (Pass 4 code slicer heuristics + escape hatches, CLI/ANSI HUD ergonomics, benchmark methodology, and second-opinion design reviews). Do everything else directly or with Helium subagents. *(Do **not** route to `claudeAgent` — quota limit hit.)* |

### Delegation Rules
- **Effort / Quota Cap ($20 plans):** **GPT-6.3 Astra** cap is strictly `high` (`reasoningEffort: "high"`); do not use `extra high`/`xhigh`, `max`, `ultra`, or `persistent`. Route **Claude Opus** through **`antigravity`** (do **not** use `claudeAgent`, which hit its quota limit), never exceed `thought_level: "high"` (default `"medium"`), and use Opus mostly for design and non-trivial work — handle everything else directly or delegate to **Gemini Helium** subagents. `antigravity` currently exposes `claude-opus-5-5`; switch to `claude-opus-5-6` on `antigravity` once exposed. Reserve `high` for hard debugging or phase-gate reviews.
- **Parallel edits:** Always give parallel editing subagents isolated checkouts (`isolation: "worktree"`) and disjoint module ownership (e.g., `src/compress/logs.bl` vs. `src/compress/dedup.bl`).
- **Briefing:** Every delegated task must state the exact files it owns, the relevant Section 1 invariants (especially **Prefix Invariance**, **Edit-Safety**, and **Fail-Open**), and the exact verification command to run before finishing.
- **Cross-model review:** Before closing Phase 2 (prefix-stable store) or Phase 3 (compression passes), run an independent review with **GPT-6.3 Astra** (capped at `high`, when quota is available) or **Claude Opus via `antigravity`** (for non-trivial design/edit-safety reviews); use parallel **Gemini Helium** verification audits when third-party quotas are unavailable.

