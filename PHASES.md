# PHASES.md — Building & Launching Blood Transfusion

> **Goal:** Build a single-binary (~4MB), `<1ms` local proxy in **Blood** that sits between Claude Code / OpenCode / Codex and Anthropic/OpenAI APIs—cutting billed cost, boosting TTFT & session efficiency, preserving 100% prompt-cache warmth, and shipping with built-in proof & viral developer UX.

---

## Success Criteria (What "Jackpot" Looks Like)

To win over Hacker News, X, and power users paying $100–$200/mo, TRANSFUSION must hit **all four** bars honestly:
1. **Real Cost Reduction:** 50–65% fewer *new tool-result input tokens* and **25–45% lower total billed `$`** on real multi-turn coding sessions (including cache reads + output tokens).
2. **Real Speed & Efficiency:** `< 1ms` p95 local proxy overhead, **1.4×–2.5× faster TTFT** on large prefills/cache-writes, and **≥95% Anthropic prompt-cache hit rate** (zero cache busting).
3. **Zero Accuracy Regression:** Pass@1 parity (within noise, ≤1–2% delta) and no increase in failed `Edit` calls or retry turns across 20–30 real coding tasks.
4. **10-Second Viral Loop:** One command to run, a screenshot-worthy live HUD, side-by-side `inspect` diffs that build instant trust, and shareable savings receipts backed by reproducible benchmarks.

---

## Phase 0 — Blood Toolchain & Live TLS/SSE Spike *(Completed)*
**Objective:** De-risk Blood (pre-alpha) on Day 1 before writing product architecture.

### Deliverables
- [x] Install `anomalyco/blood` toolchain (`v0.0.24`) and verify `blood build` / `blood test` / `blood run` locally.
- [x] Verify Blood's built-in `http`, `json`, and `sql.sqlite` (`bsqlite`) packages.
- [x] Build a minimal local HTTP → HTTPS proxy spike targeting `api.anthropic.com/v1/messages` and `api.openai.com/v1/responses`.
- [x] Verify **TLS 1.3 + SNI + chunked SSE streaming** pass-through with a live `claude` CLI turn.
  - *Result:* Pure-Blood TLS 1.3 (`http.tls.Live` + `http.HttpStream`) completed live handshakes against both `api.anthropic.com` and `api.openai.com` and streamed a live Claude Code turn (`local=78us`, 0 dropped SSE frames) with no transport shim required.
- [x] Document verified Blood idioms & stdlib quirks in `docs/blood-notes.md`.

### Exit Criteria
- [x] A compiled Blood binary (`1.8 MB`) proxies a real streaming Claude Code turn end-to-end with `< 1ms` local overhead (`78µs` live, `2µs` p95 on 200KB payload microbench) and zero dropped SSE frames.

---

## Phase 1 — Transparent Passthrough Proxy & Telemetry Recorder *(Completed)*
**Objective:** Ship a rock-solid, fail-open proxy and capture real agent traffic before writing a single compression heuristic.

### Deliverables
- [x] Local HTTP server on `127.0.0.1:7777` (configurable via `--port` / `TRANSFUSION_PORT`), handling request bodies up to 20MB (`Content-Length` and `Transfer-Encoding: chunked`, returning `413` above 20 MiB).
- [x] Full header passthrough (`x-api-key`, `anthropic-beta`, `anthropic-version`, `Authorization`, custom headers) with RFC 9110 hop-by-hop + `Connection`-nominated header stripping — **never** persisted to disk or printed (query secrets redacted via `sanitize_target_for_log`).
- [x] Protocol handlers:
  - Anthropic: `POST /v1/messages`, `POST /v1/messages/count_tokens`
  - OpenAI: `POST /v1/responses`, `POST /v1/chat/completions`
  - All other routes: transparent passthrough (with header-hint routing for ambiguous endpoints such as `/v1/models`).
- [x] **Zero-buffer SSE stream tap:** Forward bytes immediately as they arrive; passively inflate `gzip`/`zstd` streams (`std.compress.gzip.Decoder` / `std.compress.zstd.Decoder`) and parse Anthropic `message_start` / `message_delta` (including `cache_creation.ephemeral_1h_input_tokens`) and OpenAI Responses/Chat `usage` chunks (normalizing `cached_tokens` out of `api_input`) to extract real `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`, `cost_usd`, and `ttft_ms`.
- [x] `--record` mode saving sanitized request/response traces into `bsqlite`/`sql.sqlite` (`traces` table, API keys/auth headers stripped, gzipped SSE decoded to clean UTF-8) to build our real-world benchmark corpus.
- [x] Fail-open wrapper: any JSON parse, gzip decode, DB open/write, or internal error forwards the raw request/response stream untouched.

### Exit Criteria
- [x] 5 real multi-turn Claude Code sessions completed cleanly through `ANTHROPIC_BASE_URL=http://127.0.0.1:7777` with accurate token/cost/TTFT rows logged in `bsqlite` (readable by standard `sqlite3` CLI).
  - *Result:* 5 distinct multi-turn sessions (13 `POST /v1/messages?beta=true` gzipped SSE calls + 11 `HEAD /api/hello` passthroughs, including 2 tool-use sessions with `Read`/`Glob`) completed with `failures=0`, `tap_ok=13/13`, `fail_open=0`, exact `claude-haiku-5-5` cost parity across all 5 sessions (`diff = $0.000000000` vs Claude Code `total_cost_usd`), decoded `traces.resp_body` containing `message_start` & `message_delta` on 13/13 calls, live `local_us` `252–473us` avg / `871us` max (`bench-spike` 200KB: `p50=2us p95=2us p99=2us`), clean `SIGINT` DB drain, and **0** secret leaks across SQLite and logs.

---

## Phase 2 — Deterministic Prefix-Stable Store (`bsqlite`) *(Completed)*
**Objective:** Guarantee that compression **never** breaks Anthropic/OpenAI prompt caching.

### Deliverables
- [x] **Session fingerprinting:** Stable `session_id` derived from canonicalized `(provider, client_session_id, system, tools, first_user_message)` via single-pass `std.json.Pull` + recursive key-sorted SHA-256 (`src/cache/fingerprint.blood`). Strips `cache_control` at every nesting depth and volatile Claude Code `x-anthropic-billing-header:` blocks, unifies string vs `text`/`input_text` blocks, and validates `x-claude-code-session-id` (`sanitize_client_session_id`).
- [x] `bsqlite` schema (`src/cache/store.blood`, DB dir `0700` / files `0600` best-effort):
  - `compressed_blocks(session_id, tool_use_id, content_hash, pass_ver, orig_bytes, comp_bytes, comp_text, pass_name, unchanged)` — `INSERT OR IGNORE` first-writer-wins immutability; `unchanged=1` stores empty `comp_text` so raw tool outputs never persist in plaintext.
  - `file_snapshots(session_id, file_path, content_hash, turn_seen, content)` — monotonic `turn_seen` update on identical hash (`A -> B -> A` reversion safe), guarded by read-tool whitelist, `has_first_user`, `meta_known`, single-part check, explicit-range bypass, and normalized sensitive-path guard.
  - `requests(id, ts, session_id, provider, model, orig_est_tokens, sent_est_tokens, api_input, api_cache_read, api_cache_write, api_output, proxy_us, ttft_ms, total_ms, cost_usd, saved_usd)`
- [x] Bounded O(1) in-memory LRU (`BlockLru` + `SnapshotLru` in `src/cache/lru.blood`) fronting `bsqlite` with byte-budgeted paged startup warm-load and conservative `*_db_may_have_more` tracking.
- [x] **Prefix-stability engine (`src/cache/prefix.blood`):**
  - Single-pass `std.json.Pull` scan enforcing `p.at_end()`, rejecting duplicate structural keys, decoding with `Surrogates.Reject`, and splicing only validated quoted string literal spans (`"..."`).
  - Collision-free tagged keys (`s:<len>:<id>:r0|r1` vs `a:<len>:<id>:<elem>:r0|r1`) isolating scalar IDs, array elements, and explicit ranges.
  - Explicit-range escape hatch (`offset`/`limit`/`start_line`/`end_line`/`view_range`/`filePath`) and sensitive-path bypass enforced before cache lookup, snapshot capture, and compression.
  - Single batched `GetBlocks` FIFO read-through per request with `Found`/`Absent`/`Unavailable` outcomes and one 5 ms total deadline; atomic `Mutex` insert + non-blocking `PutBlock` enqueue with LRU rollback and fail-open on unavailable/full store.
  - Never alters `cache_control` breakpoints, `image` blocks, or previously cached turns when `pass_ver` changes mid-session.
  - Cancellable per-connection `std.sys.Poller` reads (100 ms shutdown slice, 60 s idle timeout) so idle keep-alive sockets never block `SIGINT`/`SIGTERM`.

### Exit Criteria
- [x] Automated 15-turn replay test proves **100% byte-identical prefixes** up to every `cache_control` breakpoint across all turns.
  - *Result:* `ok: check`, `ok: 0 lint findings`, `43/43` tests passing — covering 15-turn Anthropic replay, mid-session `v1 -> v2` `pass_ver` upgrade across `max_entries=2` LRU eviction and simulated proxy restart, zero plaintext secrets in `compressed_blocks`/`file_snapshots`, explicit-range escape hatch (including `view_range` + reused `call_id`), stalled-store single 5 ms deadline & full-queue rollback fail-open, array-vs-scalar key isolation, trailing/duplicate JSON fail-open, `A -> B -> A` snapshot reversion, percent-decoded query redaction (`client_secret`/`refresh_token`/`api-key`/`api%5Fkey`), idle keep-alive shutdown, and hardened cross-model reviews (**GPT-6.3 Astra** + **Claude Opus 5.6**). Release microbench (`./transfusion bench-spike`, 200 KB 10-block warm LRU, `n=500/500`): `p50=180us p95=191us p99=206us` (`bench-spike` framing: `p50=2us p95=2us p99=2us`).

---

## Phase 3 — Sub-Millisecond Compression Pipeline *(Completed)*
**Objective:** Implement pure, effect-free passes in strict ROI-to-safety order. Every pass lives in `src/compress/` with zero `Fs`/`Net` effects.

### Pass 1 — Build, Test & CLI Log Compactor *(Safe Mode · Huge ROI)*
- [x] Strip ANSI escape codes and `\r` progress-bar overwrites (preserving `\r\n` verbatim inside detected diffs).
- [x] Recognize and compact `pytest`, `jest`/`vitest`, `cargo test/build`, `go test`, `tsc`, `eslint`, `webpack`/`vite`, `npm`/`pnpm`/`yarn`, and `git` outputs (while skipping read/search/listing tools and protecting `diff --cc`/`@@@ `/`copy from`/`copy to`/`dissimilarity` patches verbatim).
- [x] Collapse passing test lists, duplicate warnings/errors (`×47`), and third-party stack frames (`node_modules/`, stdlib); preserve failure headers, assertion diffs, user-code stack frames, and final summaries.

### Pass 2 — Redundant File-Read Deduplicator & Diff-on-Reread *(Safe Mode · Huge ROI)*
- [x] Detect file-read `tool_result`s and track `(file_path, line_range, content_hash)` in `file_snapshots` (strictly bound to transcript-local earlier reads with `:b<hash8>` cache keys and tied-turn `A@2 -> B@4 -> A@4` reversion ordering).
- [x] **Unchanged re-read:** Replace with a 1-line pointer:
  `[transfusion: unchanged since turn 3 of src/foo.ts (lines 1-420, sha256:9a3f...) — refer to earlier read]`
- [x] **Modified re-read:** Compute a compact unified diff with exact line numbers against the previously seen snapshot instead of resending 1,000+ unchanged lines (preserving CRLF / `\ No newline at end of file`, excluding mismatched wrapper metadata, and guarding shifted gutter ranges).

### Pass 3 — Lockfile, Minified & Binary/Blob Guard *(Safe Mode · High ROI)*
- [x] Detect `package-lock.json`, `pnpm-lock.yaml`, `Cargo.lock`, `yarn.lock`, minified JS/CSS (avg line length > 400 chars), SVG path dumps (with `.tsx`/code & `.md` prose guards), base64 data URIs, binary blobs (ANSI-aware), and massive JSON/CSV tables.
- [x] Replace with structural summary (top-level keys/columns, line count, head/tail sample) using UTF-8 boundary-safe preview truncation.

### Pass 4 — Line-Number-Preserving Query-Aware Code Slicer *(Balanced Mode · High ROI)*
- [x] Trigger only on large files (`> 250` lines) not requested with an explicit narrow `offset`/`limit`.
- [x] Fast brace/indent structural outline scanner in Blood (TS/JS, Python, Rust, Go, Blood, C/C++), handling Rust/Blood `br#`/`cr#`, C++ `R"delim(...)delim"`, TS/JS regex literals & nested template backticks, Python single-line & triple-quoted strings with EOF fail-open, Go `func` ASI stubs, and `impl Trait for MyStruct`.
- [x] Score functions/classes against identifiers in the latest user prompt (filtering `<system-reminder>` and whitespace-only text), recent error stack traces, and recent tool arguments.
- [x] Keep **verbatim bodies + exact line numbers** for relevant symbols; collapse non-relevant bodies to signatures with explicit markers:
  `// ... [lines 84-162 omitted by transfusion: fn parse_headers, fn validate_sig] ...`
- [x] **Automatic escape hatch:** If the model subsequently requests an omitted line range via `offset`/`limit`, `StartLine`/`EndLine`, `ViewRange`/`LineRange`, or shell range commands (`sed -n`/`-En`/`-rn`, `head -<N>`, `tail -<N>`, `awk` with `NR`), pass it through 100% uncompressed.

### Pass 5 — Deterministic Tool-Schema Minifier *(Aggressive Mode · Opt-in)*
- [x] Deterministically trim redundant whitespace/verbose prose in `tools[]` identically from turn 1 onward, pinned per session via `__session_tools_policy__`, while keeping schema validation subtrees (`const`, `enum`, `default`, `examples`, `cache_control`, and unrecognized keys) strictly literal and failing open on duplicate keys.
- [x] Gate behind `--mode=aggressive` until A/B benchmarks prove 0% drop in tool-call schema validity.

### Exit Criteria
- [x] All 5 passes pass determinism, prefix-stability, fail-open, and `< 1ms` p95 (200KB payload) tests.
  - *Result:* `ok: check`, `ok: 0 lint findings`, `83/83` tests passing, `src/compress/` verified pure (zero `Fs`/`Net`/`Clock`/`proxy/`/`cache/` imports, zero stray `$$` interpolations), credential redaction enforced before every persistence boundary (including `--record` multi-escaped JSON headers, `x-api-key : ...`, and single-line JSON PEM blocks), atomic `PutBatch` via `sql.tx_write` + LRU rollback, `StorePolicy` (`MemoryOnly`/`Persistent`/`Unavailable`) fail-open, `Surrogates.Reject` everywhere, OpenAI parallel `turn_group` isolation, and all 11 release microbenchmarks `< 1ms` p95 on `7.5 MB` `./transfusion` (`bench-phase3-e2e`: `99us`, `bench-phase3-cold-safe`: `518us`, `bench-phase3-cold-bal`: `938us`, `bench-phase3-slicer-4500fn`: `640us`). Hardened through **GPT-6.3 Astra** (round 1), **Claude Opus 5.5** (round 1), and three **Gemini Helium** audits (final audit: **APPROVE**, zero P0/P1 remaining). Four minor fail-safe P2 observations queued for Phase 4 polish (OpenAI array-form `<system-reminder>` content, unclosed PEM + later `-----END ` over-redaction, 2+ consecutive bare blank lines in non-standard diffs, and `awk 'FNR'` / TS regex after `return` / Python `r"""` / C++ `u8R"(` / >8-deep nested templates).

---

## Phase 4 — Viral UX: 5-Second Setup, Live HUD & Trust Tools
**Objective:** Make trying TRANSFUSION effortless and make the live savings visually impossible not to screenshot and share.

### Deliverables
- [ ] **Zero-friction CLI:**
  - `transfusion` — starts proxy on `:7777`, prints the 1-line `export` command (auto-copied with `--copy` optional), and renders the live HUD.
  - `transfusion run -- claude` / `transfusion run -- opencode` / `transfusion run -- codex` — launches the agent with `ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL` pre-configured automatically.
  - Mode presets: `--mode=safe` (default: Passes 1–3), `--mode=balanced` (Passes 1–4), `--mode=aggressive` (Passes 1–5), `--passthrough` (telemetry only).
- [ ] **Screenshot-worthy Live ANSI HUD:**
  - Live ticking metrics: `Tokens stripped %` · `Prompt Cache Hit %` · `Proxy Overhead (µs)` · `TTFT` · `Saved (session / today / all-time $)`
  - Per-pass savings bar (`Logs 44% | Dedup 31% | Slicer 18% | Junk 7%`)
  - Compact single-line status mode (`--compact`) for tmux/split panes.
- [ ] **Instant Trust & Debuggability:**
  - `transfusion inspect [req_id|last]` — colorized side-by-side diff of original vs. compressed `tool_result`, token delta, and which pass fired.
  - `transfusion stats` — daily/weekly/project breakdown from `bsqlite`.
- [ ] **Built-in Virality (`transfusion receipt`):**
  - Generates a crisp, anonymized ASCII/Markdown **"Savings Receipt"** card from real `bsqlite` provider-billed telemetry (sessions, tokens stripped, cache hit rate %, p95 proxy latency in µs, real `$` saved) ready to paste into X, Discord, Slack, or GitHub PRs.

### Exit Criteria
- A new user can go from install to seeing live `$` saved in Claude Code in under 15 seconds, and inspect any compressed request with one command.

---

## Phase 5 — Rigorous Benchmarking (The HN Proof)
**Objective:** Produce bulletproof, reproducible numbers that withstand senior-engineer scrutiny.

### Deliverables
- [ ] **Benchmark 1 — Microbenchmark (Why Blood?):**
  - Replay 500 real captured payloads (10KB → 2MB) through the full pipeline.
  - Compare **Blood** vs. a clean **Python** and **Node.js** reference implementation doing the exact same passes: p50/p95/p99 latency (µs), peak RSS, and binary size.
- [ ] **Benchmark 2 — Live Prompt-Cache Integrity Audit:**
  - Replay identical 15-turn coding trajectories against the live Anthropic API (`off` vs. `safe` vs. `balanced`).
  - Publish exact `input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`, and **actual billed `$`** proving cache hit rate stays ≥95%.
- [ ] **Benchmark 3 — End-to-End Agent Quality A/B Eval:**
  - Run Claude Code / OpenCode on **20–30 reproducible real coding tasks** (e.g., SWE-bench Verified slice or multi-file bugfix/refactor repos) in A/B mode (`Baseline` vs. `Safe` vs. `Balanced`).
  - Measure & publish:
    - **Task Pass@1** (proving no accuracy regression)
    - **Total Billed Cost ($)** across the whole task (proving savings survive output tokens & retries)
    - **Average Turns & Failed `Edit` Rate**
    - **Median TTFT & Total Wall-Clock Time**
- [ ] **Per-Pass Attribution Table:** Show exactly how much each pass contributes so engineers trust the methodology.
- [ ] Publish the entire `bench/` harness so anyone can re-run it on their own sessions.

### Exit Criteria
- Reproducible benchmark report checked into `bench/RESULTS.md` with raw JSON/CSV data and charts.

---

## Phase 6 — Packaging, Distribution & Launch
**Objective:** Turn the benchmarked product into a high-velocity open-source launch.

### Deliverables
- [ ] **1-line install:** GitHub Releases prebuilt static binaries (Linux x86_64/arm64, macOS arm64/x86_64) + `curl -fsSL ... | sh` installer + Homebrew formula.
- [ ] **Visual Launch Assets:**
  - 20-second terminal recording (GIF/MP4) showing `transfusion` HUD ticking live alongside a real Claude Code debugging session + `transfusion inspect last`.
  - Clean architecture diagram illustrating **Deterministic Prefix-Stable Compression** (the "aha!" visual for engineers).
  - Benchmark chart (Cost `$` · TTFT · Cache Hit % · Pass@1 · Blood vs. Python/Node latency).
- [ ] **Show HN / X / Reddit Launch Narrative:**
  - Lead with the **honest engineering insight** ("Why naive LLM compression proxies break Anthropic prompt caching and cost *more*—and how we fixed it in a 4MB `<1ms` Blood binary").
  - Link directly to reproducible benchmarks, `transfusion inspect`, and 1-command install.
- [ ] **README.md Polish:** Above-the-fold demo GIF, 1-line install, 1-line usage, honest benchmark table, and "How Cache-Safe Compression Works" diagram.
