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

## Phase 4 — Viral UX: 5-Second Setup, Live HUD & Trust Tools *(Completed)*
**Objective:** Make trying TRANSFUSION effortless and make the live savings visually impossible not to screenshot and share.

### Deliverables
- [x] **Zero-friction CLI (`src/cli.blood`, `src/main.blood`):**
  - `transfusion` — starts proxy on `:7777` (configurable via `--port` / `TRANSFUSION_PORT`), prints the 1-line `export` command (auto-copied with `--copy` via `pbcopy`/`wl-copy`/`xclip`/`xsel` with graceful `[clipboard unavailable]` fallback), and renders the live HUD.
  - `transfusion run [--] <cmd> [args...]` — launches `claude` / `opencode` / `codex` (or any command) on an ephemeral loopback port with `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`, and `TRANSFUSION_PROXY_URL` pre-configured, full `SIGINT`/`SIGTERM` handoff, bind-failure fast exit, exact child exit-code propagation, SQLite drain on exit, and a 1-line post-run summary.
  - Mode presets: `--mode=safe` (default: Passes 1–3), `--mode=balanced` (Passes 1–4), `--mode=aggressive` (Passes 1–5), `--passthrough` (telemetry only).
- [x] **Screenshot-worthy Live ANSI HUD (`src/metrics/hud.blood`):**
  - Live ticking metrics (filtered strictly to 2xx LLM inference routes, excluding `count_tokens`, `passthrough`, and errors): `Tokens stripped %` · `Prompt Cache Hit %` · `Proxy Overhead (µs)` · `TTFT` · `Saved (session / today / all-time $)`
  - Per-pass savings bar (`Logs 44% | Dedup 31% | Slicer 18% | Junk 7%`, plus `Tools` when non-zero, and `"replayed from prefix cache"` on warm-only sessions)
  - Compact single-line status mode (`--compact`) for tmux/split panes, auto-selected when terminal width `< 60`, with flicker-free cursor hide/restore and clean non-TTY fallback.
- [x] **Instant Trust & Debuggability (`src/metrics/inspect.blood`, `src/metrics/report.blood`, `src/cache/store.blood`):**
  - `transfusion inspect [req_id|last]` — colorized side-by-side diff (auto-falling back to unified below 88 cols or with `--unified`) of original vs. compressed `tool_result` (capped at 64 KiB/side in `request_inspections`, pruned to latest 500 rows, defense-in-depth credential redaction, ESC/C1/bidi sanitization), token delta, and pass badge.
  - `transfusion stats` — daily/weekly/project/model breakdown (`--days`, `--project`, `--json`, `--width`, `--no-color`, broken-pipe safe) from read-only `bsqlite.Database.open` queries compatible with pre-Phase-4 rollback-journal and `0444` rollback-journal DBs (never creating empty DBs when missing).
- [x] **Built-in Virality (`transfusion receipt`):**
  - Generates a crisp, strictly anonymized ASCII/Markdown **"Savings Receipt"** card from real provider-billed telemetry (sessions, requests, tokens stripped, cache hit rate %, p95/p50 proxy latency in µs, median TTFT, real `$` billed/saved, per-pass split, strict public-model allowlist rejecting `:`, ARNs, fine-tune orgs, and credential patterns) ready to paste into X, Discord, Slack, or GitHub PRs (`--md`/`--markdown`, `--since today|7d|30d|all`, `--session last`, `--copy` skipped on empty receipts).

### Exit Criteria
- [x] A new user can go from install to seeing live `$` saved in Claude Code in under 15 seconds, and inspect any compressed request with one command.
  - *Result:* `ok: check`, `ok` lint (`0` errors/warnings; 1 intentional `unmarked_copy` advice on `BraceLexState` to satisfy `large_copy_struct`), `136/136` tests passing, `src/compress/` verified `PURE`, `8.1 MB` release binary (`./transfusion`), and all 11 release microbenchmarks `< 1ms` p95 (`bench-spike`: `2us`, `bench-phase2`: `109us`, `bench-phase3-e2e`: `102us`, `cold-safe`: `532us`, `cold-bal`: `990us`, `slicer-4500fn`: `718us`). Live smoke verification passed across `--version`, `--help`, missing-DB non-creation, hostile `--project=$'\x1b[31mred' --no-color` (0 `0x1b` bytes), loopback mock Anthropic `transfusion run` (`exit 0`, `summary │ 1 req │ -1.8% tok │ cache 91.8% │ p95 177µs │ billed $0.0129 │ saved $0.0013`), `inspect last` (`[logs]`, side-by-side diff, 0 ESC), `stats` & `stats --json` (`python3 -m json.tool` valid), `receipt` & `receipt --markdown`, `chmod 444` rollback-journal read-only DB (note: SQLite WAL mode requires a writable `-shm` index even for readers, so `chmod 444` on WAL without writable `-shm` fails `i/o error` per standard SQLite semantics), secret-leak & anonymization audit (`0` secret hits across `sqlite3 .dump` and all CLI outputs; `0` `smoke-proj`/`session_id` hits in `receipt`), and standalone `--port 0 --compact --no-db` clean `SIGINT` shutdown (`exit 0`). Hardened through **Gemini Helium High** (0 P0, 1 P1, 6 P2) and **Gemini Neon High** (0 P0, 4 P1, 5 P2) reviews; all confirmed P1/P2 findings fixed with regression tests (note: **GPT-6.3 Astra** completed Stage 3 before hitting OpenAI usage limit, and **Claude Opus 5.5** on `antigravity` hit third-party quota before review).

---

## Phase 5 — Rigorous Benchmarking (The HN Proof) *(Completed with caveats noted)*
**Objective:** Produce bulletproof, reproducible numbers that withstand senior-engineer scrutiny.

### Deliverables
- [x] **Benchmark 1 — Microbenchmark (Why Blood?):**
  - Replayed 500 payloads (`10 KB` → `2 MB`, `warmup=1`, `iters=3`, `1,500` `session_replay` / `500` `cold_isolated` samples) through the full pipeline in **Blood** (`transfusion 0.1.0`, `8.74 MiB`), **Node.js** (`v26.12.0`, `62.89 MiB` runtime + ref), and **Python** (`3.14.8`, `79.9 KiB` stub + ref; excludes `libpython`/stdlib).
  - *Results (`balanced`, `session_replay`):* corpus size reduction **81.7%** (`safe`: **64.2%**); Blood p50 **181 µs** / p95 **1,584 µs (1.58 ms)** / p99 **2,984 µs** / Peak RSS **172.6 MiB** (`VmHWM`) — **19.2×** faster p95 than Node.js (**30,439 µs**, **518.5 MiB**) and **44.9×** faster p95 than Python (**71,156 µs**, **258.2 MiB**). Output hashes matched across all three engines for all 500 payloads in each of 3 modes, with determinism `PASS` and `fail_open=0`.
  - *By bucket (`balanced`, `session_replay`, p95):* `10 KiB–25 KiB` **66 µs**, `25 KiB–100 KiB` **208 µs** and `100 KiB–250 KiB` **517 µs** are below `1 ms`. Larger payloads are not: `250 KiB–500 KiB` **1,115 µs**, `500 KiB–1 MiB` **2,173 µs**, `1 MiB–2 MiB` **4,103 µs**.
  - *Conditions:* `performance` power profile and governor, on a shared machine with a 1-minute load average of 4.3 at the start and 5.9 at the end (32 logical cores). Not comparable with the earlier `power-saver` run. The corpus embeds pinned snapshots of repo files from commit `2167481` and is checked against `bench/fixtures/corpus_500.manifest.json`, so it can be rebuilt exactly.
- [x] **Benchmark 2 — Live Prompt-Cache Integrity Audit:**
  - **Part A (deterministic 15-turn Anthropic `cache_control` replay, restart @ T8, 37 breakpoints):** **0** prefix breaks and `fail_open=0` across all 4 modes (`safe`: **57.8%** reduction, `balanced`: **74.0%**, `aggressive`: **77.7%**), vs. **9** prefix breaks for a naive stateless baseline in `balanced`/`aggressive`.
  - **Part B (live NVIDIA KV cache):** no current result. Repeated attempts got HTTP 429, and the older numbers were removed because they came from an earlier build.
  - **Part C (live Anthropic `claude`, 15-turn session, build `2e2204d`): no valid cost result.** **Correction (2026-12-28):** do not quote the earlier figures, including `aggressive` -11.2%, as savings. The run used `--tools Read`, which removes ToolSearch and sends about 73K tokens of MCP schemas that a normal session defers, so its baseline was inflated. The costs also ignored Haiku 5.5's 5× price for prompts over 100,000 tokens. Recomputed per request, matching Claude Code's own reported cost on all 60 turns: `passthrough` $0.0372 → `$0.1175`, `safe` $0.0382 → `$0.0813`, `balanced` $0.0373 → `$0.0651`, `aggressive` $0.0330 (unchanged). Those gaps come from inflated prompts sitting near the threshold and are not savings either. `run_cache_audit.py` now loads tools normally, adds a no-proxy arm and primes every arm. The [follow-up](bench/PHASE5-FOLLOWUP.md) reports the rerun. Unequal starting cache warmth rules out comparing its costs.
- [x] **Benchmark 3 — End-to-End Agent Quality A/B Eval:**
  - Ran **24** reproducible coding tasks × **4** modes (`96` runs, one per task and mode, build `2e2204d`, `cost_provenance: proxy_priced`, prompted multi-file bugfix catalog with generated contextual helper functions).
  - *Results:* `passthrough` **22/24** Pass@1 (`5.58` avg turns, `0/37` failed edits, `572 ms` median TTFT, `16.1 s` avg wall, **`$0.2458`**); `safe` **23/24** (`5.92`, `0/37`, `615 ms`, `16.4 s`, **`$0.2475`**); `balanced` **23/24** (`6.29`, `0/33`, `612 ms`, `17.9 s`, **`$0.2477`**); `aggressive` **22/24** (`6.29`, `0/32`, `686 ms`, `17.8 s`, **`$0.2369`**). No retries in any mode.
  - *Honest accuracy & cost caveats:* `js_01_event_emitter` failed in all 4 modes; `js_07_template_engine` failed in `passthrough` and `aggressive` and passed in `safe` and `balanced`. One run per task cannot show an accuracy or cost change this small. Cache writes were 67–71% of cost in every mode.
- [x] **Per-Pass Attribution Table:** Published in `bench/RESULTS.md` across Bench 1 corpus (`safe` `74.20 MiB`, `balanced` `95.66 MiB`, `aggressive` `96.33 MiB`), Bench 2C live audit (`24.4 KiB` / `28.9 KiB` / `133.7 KiB`), and Bench 3 (`21.8 KiB` / `195.7 KiB` / `529.0 KiB` new stripped).
- [x] Publish the entire `bench/` harness (Python stdlib-only scripts, `ref_node/`, `ref_python/`, `tasks/`, `fixtures/`, `bench/README.md`, and `transfusion bench replay` / `cache-check`).

### Exit Criteria
- [x] Reproducible benchmark report checked into `bench/RESULTS.md` with raw JSON/CSV data (`bench/results/`) and 4 SVG charts (`bench/charts/`).
- [x] [Paired source audits and streaming checks](bench/PHASE5-PREFILL.md) measured 64.6% fewer new input tokens on large requests with all 12 answers correct per arm. Median time to first output increased. The separate 24-task coding comparison matched baseline success with 22.3% lower cost at normal effort.
- [ ] **Phase 5 remains open.** The [short-job follow-up](bench/PHASE5-FOLLOWUP.md) measured 27.6% lower usage-priced cost for aggressive with a five-minute cache. The timing, accuracy confidence and full-corpus latency gates remain open.
- [x] Later rounds, all small samples: [full tools](bench/FULL-TOOLS.md), [compact replies](bench/COMPACT.md), [source coverage](bench/COVERAGE.md), [lean jobs](bench/LEAN.md) and [connection warming](bench/CONNECTION.md), which showed no gain and was removed. The short-job cost and 1.5× TTFT targets remain open.
- [ ] *Unfulfilled headline targets in the original runs:*
  - **Cost (25–45% lower): missed in every mode.** The live session has no valid result (see Part C). Agent eval, observed final-attempt cost only: +0.7%, +0.8%, -3.6%. The matched follow-up is in `bench/PRELAUNCH.md`.
  - **TTFT (1.4×–2.5× faster): not shown.** Agent eval median TTFT was slower than `passthrough` (`572 ms`) in all three compression modes (`612`–`686 ms`).
  - **Wall time: missed in every mode.** The live session has no valid baseline; agent eval +2.0% to +11.4%.
  - **p95 below `1 ms`: met only up to 250 KiB.** `balanced` is **1.58 ms** over the whole corpus and up to **4.10 ms** in the `1 MiB–2 MiB` bucket.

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
