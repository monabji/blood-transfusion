# Blood Notes — Verified `v0.0.24` Toolchain, Idioms & Quirks

Verified during **Phase 0** of Blood Transfusion on Linux `x86_64` with **Blood `0.0.24`** (`store vintage #e480e909`) and `clang 23.1.3`.

---

## 1. Toolchain & Project Layout

- **Install location:** `~/.blood/bin/blood` (add `export PATH="$HOME/.blood/bin:$PATH"`).
- **Manifest:** `package.blood` (not `blood.toml`), lockfile `package.lock`, source files `*.blood` (not `*.bl`), tests in `*_tests.blood`.
- **Standard commands:**
  - `blood check` — typecheck, ownership, and effect checking
  - `blood lint` — soundness, style, and dead/unwired-export lints
  - `blood test [--show-output]` — run unit tests
  - `blood run [-- ARGS...]` — build & run default entry (`transfusion.main`)
  - `blood build --release -o ./transfusion` — optimized native executable (**1.8 MB** including HTTP/1.1+2, TLS 1.3, `bsqlite`, SQL, JSON)
  - `blood map 'pkg.*' --sig` / `blood show <sym>` — inspect stdlib and fetched dependency signatures directly from the store
  - `blood guide <topic>` — offline guides (`overview`, `std`, `packages`, `effects`, `bytes`, `concurrency`, `testing`, `style`, `traps`)

---

## 2. Capability & Grant Wiring (`package.blood`)

First-party packages use `source: .Blood` (pinned to the compiler's `v0.0.24` tag) and require explicit capability ceilings plus transitive `Grant` entries:

```blood
Package {
    name: "transfusion"
    version: "0.1.0"
    toolchain: "0.0.24"
    src: "src"
    entry: "transfusion.main"
    deps: [
        Dep { name: "http", source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
        Dep { name: "http.tls", source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
        Dep { name: "sql", source: .Blood, caps: [.Clock] }
        Dep { name: "sql.sqlite", source: .Blood, caps: [.Clock, .Fs, .Stdio] }
        Dep { name: "bsqlite", source: .Blood, caps: [.Clock, .Fs, .Stdio] }
    ]
    grants: [
        Grant { via: ["http", "schedule"], caps: [.Clock] }
        Grant { via: ["http", "tls"], caps: [.Fs] }
        Grant { via: ["http", "tls.io"], caps: [.Fs, .Net] }
    ]
}
```

- **Rule:** A direct `Dep` cannot also appear as the target of a `Grant`. Run `blood pkg lock` after editing `deps`/`grants`.
- **Effect isolation for `src/compress/`:** Pure functions omit `needs { ... }` entirely (or can live in a workspace member with `caps: []`) so the compiler guarantees zero `Fs`, `Net`, or `Clock` access. Note `std.perf.now_ns()` requires no capabilities.

---

## 3. Verified Package APIs

### `http` & `http.tls` (TLS 1.3 + Zero-Buffer SSE Streaming)
- **Root `provide`:** `provide { std.sys.Host, std.tasks.PoolTasks, http.DnsLookup, http.tls.Live } { ... }`
  - `std.sys.Host` bundles `Fs`, `Clock`, `Process`, `Net`, `Unix`, `Dns`, `Poll`, `Signals`, `Env`, `Stdio`, `Tty`, `Random`, and `TlsRoots`.
- **Outbound streaming (`http.HttpStream`):**
  - `http.HttpStream.open(req, http.StreamConfig.default())?` dials DNS + TCP + TLS 1.3 + SNI (`http.tls.Live`) and parses the upstream response head without buffering the body.
  - Use `http.ClientTimeout.streaming()` (`connect_ms: 10_000`, `headers_ms: 120_000`, `total_ms: 0`, `idle_ms: 60_000`) for long-lived LLM SSE streams.
  - Pull chunks incrementally with `stream.next_chunk()?` (`Option<Vec<u8>>`); always consume the linear handle via `defer http.HttpStream.close(move stream)`.
  - `http.StreamConfig` fails closed on cleartext `http://` (`allow_http: false`) and private/loopback IPs (`allow_private_ips: false`); enable both only for local mock-server testing (`--allow-http`).
- **Inbound HTTP/1.1 parsing & framing:**
  - `http.listen(port)?` binds strictly to `127.0.0.1`.
  - `std.sys.Net.accept(listener)` returns a blocking `std.os.Fd` with `TCP_NODELAY` enabled; `std.sys.Net.send` sets `MSG_NOSIGNAL` / `SO_NOSIGPIPE`.
  - `http.scan_head(rx, mut scan_pos)?` + `http.parse_head(rx, head_end, limits)?` handle RFC 9112 request head parsing with configurable `http.ConnLimits { max_head, max_headers, max_body }`.
  - `http.ChunkedDecoder.new()` + `feed_bounded(rx, mut out, max_body)` decode chunked request bodies incrementally.
  - `http.SseParser.new()` + `step(bytes, mut at)?` parse WHATWG §9.2.6 SSE events without extra allocations.
- **Live TLS 1.3 Verification (Phase 0 Spike):**
  - **Anthropic (`https://api.anthropic.com/v1/messages`):** TLS 1.3 + SNI verified cleanly (`tls=true`, 401 on unauth probe; 200 on live Claude Code CLI streaming turn).
  - **OpenAI (`https://api.openai.com/v1/responses`):** TLS 1.3 + SNI verified cleanly (`tls=true`, 401 on unauth probe).
  - **Decision:** Pure-Blood TLS 1.3 (`http.tls.Live`) works end-to-end against Cloudflare + Anthropic + OpenAI with **no external transport shim required**. (Still keep Blood's pre-alpha unaudited TLS warning in mind and retain fail-open error handling.)
- **CRITICAL Phase 1 Finding — Gzip-Compressed SSE:**
  - Live Claude Code (`2.1.358`) sends `Accept-Encoding: gzip` on `POST /v1/messages?beta=true`, and Anthropic responds with `Content-Type: text/event-stream; charset=utf-8` **and** `Content-Encoding: gzip` (flushing compressed chunks incrementally as SSE events arrive).
  - Forwarding raw bytes verbatim works cleanly with zero dropped frames (`local=78us` on an 89.9 KB live turn).
  - In **Phase 1**, the passive SSE usage tap (`message_start` / `message_delta`) must either incrementally inflate a passive copy of `Content-Encoding: gzip` streams via `std.compress` (while still forwarding raw bytes untouched) or negotiate uncompressed SSE where safe.

### `std.json`
- `@derive(std.Json)` generates zero-boilerplate `std.json.encode(v)` and `std.json.decode<T>(s)?` (fails `std.json.Bad`).
- Zero-copy cursor: `std.json.Cursor.new(bytes).field("key")?.as_u64()?` for fast field extraction without full struct allocation.

### `sql.sqlite` & `bsqlite`
- `sql.sqlite.Memory` (requires `std.sys.Clock`) and `sql.sqlite.Open(path, .{})` (enables WAL, `synchronous = NORMAL`, `foreign_keys = ON`, and a 64-entry prepared-statement LRU) work cleanly.
- Typed row decoding via `@derive(sql.Row)` with `sql.query_one<T>`, `sql.returning_one<T>`, `sql.exec`, and `sql.exec_script`.
- Direct `bsqlite` quirks:
  - `bsqlite.OwnedVal.Text` wraps `Vec<u8>` (`std.bytes.of_str("...")`), **not** `str`.
  - `bsqlite.OwnedVal` does **not** implement `std.Eq`; pattern match on `if val is bsqlite.OwnedVal.Text(bytes)`.
  - `bsqlite.Database` requires explicit `defer bsqlite.Database.close(move db)`.

---

## 4. Verified Language & Compiler Quirks (`v0.0.24`)

- **Poll registration:** Use `std.sys.Poll.register_fd(mut poller, fd.borrow(), token, interest)?` — `std.os.Fd.raw` is private, and `Poll.close(mut poller)` / `Poll.wait(mut poller, ...)` take `mut`, not `move`.
- **Enum catch patterns:** Enum errors like `http.InvalidHeader` cannot use struct-wildcard syntax (`InvalidHeader { .. }`); match variants (`http.InvalidHeader.EmptyName | http.InvalidHeader.BadNameByte { .. } | ...`) or bind `e => ...`.
- **Explicit types on `Option.None` in `try`/`catch`:** Annotate the `let` binding type (e.g., `let sig_opt: Option<std.sys.Signal> = try { ... } catch { ... => Option.None }`) when `Option.None`'s inner type isn't constrained by the return type.
- **Scoped `fork` & borrowing:** A `fork` inside a loop cannot borrow a loop-local struct; borrow immutable outer bindings (like `cfg`) directly across all workers, and use `Vec.new_linear<std.tasks.Task<(), std.tasks.NoError>>()` + `push_linear` + `drain_with { move t => std.tasks.Task.join_ok(move t) }` for linear task pools.
- **Channel of sockets:** `std.sync.Channel<i32>` with `std.os.into_raw(move fd)` / `std.os.from_raw(raw_fd)` works cleanly for dispatching accepted connections to a fixed worker pool; always close on `try_send` `.Err(_)`.
- **`TempDir` in tests:** Both `dir.join("...")?` and `defer std.r#test.TempDir.close(move dir)?` can fail with `std.sys.IoError` and need `?`.
- **`blood lint` rules enforced:**
  - `bool_param_flag`: avoid 2+ `bool` params on `pub fn` (use a named `@derive(Copy)` config struct like `ResponseFraming`).
  - `empty_catch_swallow` / `silent_catch`: never swallow failures with `()`; return a typed fallback or status `bool` and name expected failure variants explicitly.
  - `unwired_export`: every `pub fn` tested must also be reachable from production code (e.g., `is_sensitive_header` wired through `safe_header_for_log`).

- **Inherent methods & `match` bindings (`v0.0.24`):**
  - `impl` is only for traits; write inherent methods standalone as `pub fn Type.method(...)` (no `impl Type { ... }` block).
  - Pattern bindings inside `match` / `is` cannot be marked `mut`; bind immutably (e.g. `.Ok(p0) => { let produced = p0; ... }`).
- **Multi-error `catch` & linear handles in tests:**
  - A catch-all arm covering multiple error types cannot inspect/format the error; list expected error variants explicitly (e.g. `std.compress.gzip.Error.*`, `std.compress.zstd.Error.*`, `std.Malformed { .. }`, `std.sys.IoError { .. }`) and place any remaining catch-all (`err => ...`) **last**.
  - Inside `scope { fork { ... } }`, avoid early `?` exits while linear `Task` or `HttpStream` handles are live; extract fallible client sequences into helper functions using `defer http.HttpStream.close(move s)` so `scope` always joins every task cleanly.
- **`std.compress.gzip.Decoder` & `std.compress.zstd.Decoder` streaming drain:**
  - `Decoder.push_bounded(chunk, max_step_out, mut out)` consumes the entire input chunk on the first call even when output hits `max_step_out`. Pass `chunk` **once**, then loop with `b""` while `produced >= max_step_out` to drain remaining output. Both single-member sliced streams and multi-member concatenated gzip SSE frames decode cleanly (including live Anthropic `Z_SYNC_FLUSH` streams).
  - Call `gzip_dec.finish(mut out)` / `zstd_dec.finish_reuse(mut out)` at stream end to flush trailers and verify checksums.
- **Async SQLite single-writer channel (`sql.sqlite.Open`):**
  - Run one dedicated `fork` consumer owning `provide { sql.sqlite.Open(db_path, .{}) }` fed by a bounded `std.sync.Channel<TelemetryEvent>`. Proxy workers emit via non-blocking `try_send`.
  - Graceful shutdown order: close `fd_ch` → join all worker tasks → close `tel_ch` → join DB writer task (flushing every row cleanly).
  - Files written by `sql.sqlite.Open` / `bsqlite` are 100% compatible with the system `sqlite3` CLI.
- **Provider usage & pricing normalization (Phase 1):**
  - Uniform `UsageTokens` invariant: `input` is always uncached input tokens. OpenAI `input_tokens` / `prompt_tokens` include `cached_tokens`, so `tap.blood` subtracts `cached_tokens` (`saturating_sub`).
  - Live Anthropic `claude-haiku-5-5` responses emit `cache_creation.ephemeral_1h_input_tokens` in `message_start` (with partial `usage` in `message_delta`, so never overwrite omitted fields with `0`). Verified list rates matching Claude Code `modelUsage` to `1.73e-18`: input `$0.10`, 5m CW `$0.125`, 1h CW `$0.20`, CR `$0.01`, output `$0.50` per MTok.
- **Note on `std.sys.Net.connect`:** Takes `(addr: std.sys.SocketAddr, timeout: Option<std.os.Timespec>)` (use `std.sys.SocketAddr.localhost(port)` for loopback tests).
- **Phase 2 verified `v0.0.24` idioms & quirks:**
  - `std.json.Pull.next_field_key()` consumes the closing `}` without validating trailing bytes; always call `p.at_end()` after finishing the root object. Use `std.json.Pull.with_surrogates(slice, std.json.Surrogates.Reject)` when decoding rewrite candidates so lone UTF-16 surrogates aren't silently turned into `U+FFFD`.
  - `std.json.Bad` fields are `{ at, field = .None, expected, found: std.json.Token }`; `std.json.Kind` uses `.Number` (not `.Num`).
  - `std.sys.Poll` is the service name; the handle type is `std.sys.Poller` (`Poll.open()?` -> `Poller`).
  - Non-linear structs derive `Clone` automatically — remove `std.Clone` from `@derive(...)`. `std.Vec.pop()` fails `std.NotFound` instead of returning `Option<T>`.
  - `Option<view std.sync.Channel<T>>` allows passing an optional linear channel without moving it; drain channels holding linear enums (e.g. `linear enum StoreCommand` containing `std.sync.Sink`) via `std.sync.Channel.close_drain(move ch) { move item => release_store_command(move item) }`.
  - Non-capturing `Copy` function pointer syntax is `fn(A) -> B` (preferred inside loops over stack closure `|A| -> B`, avoiding BIR `UseUninit` on loop `continue` paths and `block_expand` inside `Mutex.with`).
  - `std.sys.Fs.create_dir_mode(path, 448u32)` (`0o700`) and `std.sys.Fs.open_mode_os(OsPath.from_str(p), .ReadWriteCreateNoFollow, 384u32)` (`0o600`) harden SQLite directory/file creation (masked by umask).
  - `sql.Error` is an enum (`Syntax { .. }`, `Busy`, `Timeout`, `NotFound`, etc.) — cannot use struct wildcard `sql.Error { .. }`. `bsqlite` supports `ORDER BY rowid DESC LIMIT ? OFFSET ?` on ordinary rowid tables with composite primary keys.
  - **`--record` note:** Header values and query-string secrets are redacted/stripped, and `--record` additionally runs `redact_credentials_in_text` over persisted `req_body`/`resp_body` traces (Phase 3), covering multi-escaped JSON headers, whitespace before `:`, bearer/API-key patterns, and PEM blocks. Still treat recorded SQLite trace files as sensitive local data.
- **Phase 3 verified `v0.0.24` idioms & quirks:**
  - `namespace transfusion.compress` enforces compile-time isolation with zero `needs {}` effects across pure compression passes.
  - Multi-statement atomic SQLite transactions use `sql.tx_write { mut tx => provide { sql.InTx(tx.id()) } { ... } }?` (do **not** issue raw `sql.exec("BEGIN IMMEDIATE", [])`).
  - Zero-copy UTF-8-validated `std.bytes.Bytes` → `str` conversion uses `std.text.Builder.from_bytes(move bytes)?.finish()`.
  - Wrapping hash mixers (e.g., `fnv1a_64`, `mix_line_hash`) require `@overflow(wrap)` to match wrapping semantics under checked arithmetic.
  - Double-quoted strings interpolate `$ident`, and `$$` does **not** unescape to a literal `$` — use raw strings `r#"$defs"#` (or `r####"..."####` when the body contains `"###`).
  - Remove `@derive(Copy)` from structs larger than 64 bytes (e.g., `BraceLexState`) to satisfy the `large_copy_struct` lint.
  - Avoid `let f = |...|` closure bindings (extract `priv fn` helpers), and return tuples from `Mutex.with` instead of mutating outer locals.
  - Returning `Option` values via `accept_opt(orig_len, move out_opt)` and `Option.Some(move out)` avoids `view_escapes` borrow errors.
- **Phase 4 verified `v0.0.24` idioms & quirks:**
  - **Child process spawning & signal handoff:** Open `std.sys.Signals.open([.Int, .Term])` on the main thread *before* spawning proxy `fork` threads and child processes via `std.sys.spawn_io(cmd, SpawnOptions { stdin: .Inherit, stdout: .Inherit, stderr: .Inherit, own_group: false, reset_sigpipe: true, detached: false })` — `WatchedSpawn` ensures the child gets default unblocked `SIGINT`/`SIGTERM` while background threads inherit blocked signals. Poll `child.wait_within(100_000_000u64)` alongside `std.sys.Signals.try_recv`.
  - **Clipboard integration:** Check `std.sys.which(prog, std.sys.WhichMode.BinaryOnly)` and feed text via `std.sys.spawn_stdin` (`write_all`, `close_stdin`, `close_exit`, `timeout_ns: 2_000_000_000u64`).
  - **Linear `Fd` terminal size check:** Query `std.sys.Tty.winsize` without closing `stderr` via `let fd = std.os.from_raw(2i32); let ws = try { Option.Some(std.sys.Tty.winsize(fd)?) } catch { ... => Option.None }; let _ = std.os.into_raw(move fd)`.
  - **Read-only `bsqlite.Database.open`:** Opens existing DBs without running DDL or creating missing files, supports `PRAGMA table_info(requests)` and `sqlite_master` introspection for backward compatibility with pre-Phase-4 schemas, and succeeds on `chmod 444` rollback-journal DBs (standard SQLite WAL mode still requires writable `-shm` even for readers).
  - **Shared namespace hygiene & atomics:** All files in `src/` (outside `src/compress/`) share `namespace transfusion`, so private helper names must be unique across modules (e.g., `rep_push_box_line`). Blood rejects copying an atomic from `Option`, so use `Option<view std.sync.Atomic<u64>>` for optional atomic hooks.
  - **Broken-pipe safety:** Use `std.sys.Stdio.write_out_or_broken_pipe(bytes)?` for CLI report output (`inspect`, `stats`, `receipt`) so piping to `head` exits cleanly instead of hitting `SIGPIPE`.
  - **Struct layout hot-path tip:** Keep `Vec` scratch stacks (like `tmpl_stack: Vec<u64>`) outside hot lexer state structs (`BraceLexState`) when only one language uses them, keeping cold-path slicing under `< 1ms` p95.
- **Phase 5 verified `v0.0.24` notes & live OpenCode quirks:**
  - **`std.os.args()` excludes `argv[0]`:** `src/bench/replay.blood` reads `/proc/self/exe` to report the running binary size instead of relying on `args[0]`.
  - **Pre-existing debug-only test failure:** `src/cache/prefix_tests.blood:256` fails in debug `blood test` (reproduced on untouched `HEAD`); `blood test --release` passes `149/149`.
  - **Lint advisory left intentionally:** `blood lint` emits one `unmarked_copy` advisory on `BraceLexState` (kept without `@derive(Copy)` to satisfy `large_copy_struct`); left untouched.
  - **Live OpenCode `v2.6.7` + NVIDIA NIM integration fixes:**
    - `tap.blood`: tolerate `usage: null` / non-object placeholder fields on intermediate OpenAI SSE chunks without tripping `tap_ok`.
    - `server.blood`: track `upstream_eof` separately from client-socket RST and compute `tap_ok_final = summary.tap_ok && upstream_eof`.
    - Read-output colon gutters: gate OpenCode `<digits>: ` gutters behind unambiguous wrapper headers so numeric YAML keys are not stripped as line numbers.
    - Large guttered JSON: strip gutters before JSON compaction when unambiguous wrapper headers are present.
    - Test-log signatures: recognize `python3 -m unittest -v` and `node --test --test-reporter=spec` (`✔ `) output in Pass 1.
    - Shell range escape hatch: parse `&&`/`||`/`;` chains and track the first unquoted pipe per segment so piped test runners (e.g., `unittest ... | tail -20`) do not falsely trigger range bypass while genuine piped file dumps (e.g., `FOO="a|b" cat file | head -20`) still bypass compression.

---

## 5. Phase 0–4 Benchmark & Verification Summary

### Phase 0 (Spike)
- **Release binary size:** `1.8 MB` (minimal HTTP/TLS spike without compression/DB wired into `main`)
- **200 KB local parse + header + chunk prep microbench (`n=500`):** `p50=2us`, `p95=2us`, `p99=2us` (`< 0.003 ms`, target `< 1 ms`)
- **Live Claude Code streaming turn (`POST /v1/messages?beta=true`, 89.9 KB req, `text/event-stream` + `gzip`):** `200 OK`, `local=78us`, `ttft=711ms`, zero dropped SSE frames
- **Loopback E2E SSE streaming (20 frames × 20 ms):** `20/20` frames delivered incrementally (`first=3.0ms`, `spread=387.4ms`, `sse=20`, `local=101us`)

### Phase 1 (Transparent Passthrough Proxy & Telemetry Recorder)
- **Static & test gates:** `ok: check`, `ok: 0 lint findings`, `28/28` tests passing (including loopback E2E verifying gzip multi-chunk SSE, `count_tokens`, OpenAI Responses/Chat `cached_tokens` normalization, query secret redaction, fail-open on broken JSON/binary/empty, corrupt gzip `tap_ok=0`, `413` >20 MiB rejection, and zero secret leakage in SQLite).
- **Release binary size:** `6.9 MB` (stripped native ELF executable linking pure-Blood HTTP/1.1+2, TLS 1.3, `gzip`, `zstd`, `sql.sqlite`, and `bsqlite` with zero external TLS/SQLite/compression C runtime deps).
- **200 KB full Phase 1 hot-path microbench (`./transfusion bench-spike`, `"stream":true` at end of JSON body, `n=500`):** `p50=2us`, `p95=2us`, `p99=2us`.
- **Live TLS 1.3 probes (`./transfusion probe`):** `anthropic -> 401 tls=true ttft=289ms`, `openai -> 401 tls=true ttft=289ms`.
- **Live 5-session multi-turn Claude Code E2E (`--record`, `claude-haiku-5-5`, gzip SSE):**
  - 5 distinct sessions (`s1_qa_http`, `s2_qa_wal`, `s3_qa_cache`, `s4_tool_pkg`, `s5_tool_agents`) — 13 `anthropic.messages` calls + 11 `HEAD /api/hello` passthroughs, `failures=0`, `tap_ok=13/13`, `fail_open=0`.
  - Exact `db_cost == claude_total_cost_usd` (`diff = $0.000000000`) on all 5 sessions (`$0.0007983`, `$0.0023467`, `$0.0008934`, `$0.0008496`, `$0.0014951`).
  - Live `local_us` (including gzip inflation + SSE parse + trace recording): `252–473us` avg, `871us` max.
  - Decoded UTF-8 SSE traces (`message_start` + `message_delta`): `13/13`.
  - Secret-leak audit (`req_headers_json`, `resp_headers_json`, `requests.path`, proxy stderr log): **0** matches.

### Phase 2 (Deterministic Prefix-Stable Store & Cross-Model Hardening)
- **Static & test gates:** `ok: check`, `ok: 0 lint findings`, `43/43` tests passing (including 15-turn Anthropic replay, mid-session `v1 -> v2` upgrade across `max_entries=2` LRU eviction & simulated restart, stalled-store single 5 ms deadline fail-open, full-queue LRU rollback, array-vs-scalar key collision isolation, explicit-range escape hatch + `view_range`/`filePath` + reused `call_id`, trailing/duplicate JSON fail-open, `A -> B -> A` snapshot reversion, tool-name whitelist, percent-decoded query redaction, and idle keep-alive shutdown).
- **Release binary size:** `7.2 MB` (`+0.3 MB` vs Phase 1).
- **200 KB release microbench (`./transfusion bench-spike`, `n=500/500` enforced):**
  - Framing (`bench-spike`): `p50=2us`, `p95=2us`, `p99=2us`
  - Full Phase 2 hot path (`bench-phase2`, 10-block warm LRU + recursive canonical JSON tool hashing + `p.at_end()` + dup-key checks + collision-free keys): `p50=180us`, `p95=191us`, `p99=206us` (`< 0.2 ms`, >5× below `< 1 ms` target).
- **Cross-model reviews completed:** **GPT-6.3 Astra** (systems/concurrency/`bsqlite`/fail-open) and **Claude Opus 5.6** (prompt-cache/API/privacy). All confirmed P0/P1/P2 findings fixed with regression tests (note: `claudeAgent` subsequently hit quota; future Opus routing moves to `antigravity`).

### Phase 3 (Pure Sub-Millisecond Compression Pipeline & Hardening)
- **Static & test gates:** `ok: check`, `ok: 0 lint findings`, `83/83` tests passing, `src/compress/` verified pure (zero `Fs`/`Net`/`Clock`/`proxy/`/`cache/` imports, zero stray `$$` interpolations).
- **Release binary size:** `7.5 MB` (`7,883,224` bytes, `+0.3 MB` vs Phase 2).
- **200 KB release microbench (`./transfusion bench-spike`, all `< 1ms` p95):**
  - `bench-spike` (framing, `n=500`): `p50=2us`, `p95=2us`, `p99=6us`
  - `bench-phase2` (warm LRU, `n=500/500`): `p50=98us`, `p95=100us`, `p99=114us`
  - `bench-phase3-logs` (`n=200/200`): `p50=84us`, `p95=87us`, `p99=89us`
  - `bench-phase3-dedup` (`n=200/200`): `p50=232us`, `p95=237us`, `p99=241us`
  - `bench-phase3-junk` (`n=200/200`): `p50=92us`, `p95=93us`, `p99=95us`
  - `bench-phase3-slicer` (`n=200/200`): `p50=398us`, `p95=416us`, `p99=423us`
  - `bench-phase3-tools` (`n=200/200`): `p50=556us`, `p95=561us`, `p99=573us`
  - `bench-phase3-e2e` (warm 200 KB, `n=200/200`): `p50=97us`, `p95=99us`, `p99=100us`
  - `bench-phase3-slicer-4500fn` (200 KB, 4,500 short fns, `n=50/50`): `p50=631us`, `p95=640us`, `p99=821us`
  - `bench-phase3-cold-safe` (cold 200 KB pytest, `n=50/50`): `p50=513us`, `p95=518us`, `p99=543us`
  - `bench-phase3-cold-bal` (cold 200 KB Rust, `n=50/50`): `p50=931us`, `p95=938us`, `p99=961us`
- **Reviews & audits completed:** Round 1 **GPT-6.3 Astra** (2 P0, 9 P1, 3 P2 + cold/adversarial latency) and **Claude Opus 5.5** (edit-safety) findings resolved; Round 2 **GPT-6.3 Astra** follow-up hit OpenAI usage limit and was skipped per user instruction until reset; three **Gemini Helium** audits completed, culminating in **APPROVE** (all 8 edit-safety P1s and all 3 `--record` redaction P2s resolved and live-probed; zero P0/P1 remaining).

### Phase 4 (Viral UX: CLI, Live HUD, `inspect`, `stats`, `receipt` & Hardening)
- **Static & test gates:** `ok: check`, `ok` lint (`0` errors/warnings; 1 intentional `unmarked_copy` advice on `BraceLexState`), `136/136` tests passing, `src/compress/` verified `PURE`.
- **Release binary size:** `8.1 MB` (`./transfusion`, `+0.6 MB` vs Phase 3).
- **200 KB release microbench (`./transfusion bench-spike`, all `< 1ms` p95):**
  - `bench-spike` (`n=500`): `p50=2us`, `p95=2us`, `p99=4us`
  - `bench-phase2` (warm LRU, `n=500/500`): `p50=101us`, `p95=109us`, `p99=118us`
  - `bench-phase3-logs` (`n=200/200`): `p50=85us`, `p95=87us`, `p99=98us`
  - `bench-phase3-dedup` (`n=200/200`): `p50=235us`, `p95=244us`, `p99=253us`
  - `bench-phase3-junk` (`n=200/200`): `p50=93us`, `p95=97us`, `p99=103us`
  - `bench-phase3-slicer` (`n=200/200`): `p50=417us`, `p95=442us`, `p99=502us`
  - `bench-phase3-tools` (`n=200/200`): `p50=543us`, `p95=549us`, `p99=588us`
  - `bench-phase3-e2e` (`n=200/200`): `p50=99us`, `p95=102us`, `p99=105us`
  - `bench-phase3-slicer-4500fn` (`n=50/50`): `p50=701us`, `p95=718us`, `p99=877us`
  - `bench-phase3-cold-safe` (`n=50/50`): `p50=525us`, `p95=532us`, `p99=563us`
  - `bench-phase3-cold-bal` (`n=50/50`): `p50=957us`, `p95=990us`, `p99=1013us`
- **Live CLI smoke tests & audits:** Verified `--version`, `--help`, missing-DB non-creation, hostile `--project` ESC stripping (`0` `0x1b` bytes), loopback mock Anthropic `transfusion run` (`exit 0`, `saved $0.0013`, `p95 177us`), `inspect last`, `stats` / `stats --json`, `receipt` / `receipt --markdown`, `chmod 444` rollback-journal DB reads, `0` secret leaks across SQLite dump and CLI outputs, `0` project/session leaks in `receipt`, and clean `--port 0 --compact --no-db` `SIGINT` shutdown (`exit 0`).
- **Reviews completed:** **Gemini Helium High** (0 P0, 1 P1, 6 P2) and **Gemini Neon High** (0 P0, 4 P1, 5 P2) — all confirmed P1/P2 findings resolved with regression tests.

### Phase 5 (Rigorous Benchmarking — see `bench/RESULTS.md`)
- **Static & test gates:** `blood test --release` passes `149/149` (pre-existing debug-only failure at `src/cache/prefix_tests.blood:256`); `blood lint` has only the intentional `unmarked_copy` advisory on `BraceLexState`.
- **Bench 1 (500 payloads, `balanced`, `session_replay`):** `73.5%` reduction (`safe`: `64.2%`), Blood `8.16 MiB` (`p50=918 µs`, `p95=9,165 µs`, `277.8 MiB` `VmHWM` RSS; `6.1×` faster p95 than Node.js `v26.12.0` `62.86 MiB`, `15.8×` faster than Python `3.14.8` `71.9 KiB` stub+ref excluding `libpython`/stdlib). Buckets: `10–25 KiB` `271 µs`, `25–100 KiB` `898 µs`, `100–250 KiB` `2,413 µs` (`2.41 ms`, exceeds `1 ms` on battery `power-saver`/`powersave` governor).
- **Bench 2A/2B/2C:** Deterministic 15-turn Anthropic audit: `0` breaks across `37` breakpoints (vs. `9` naive stateless in `balanced`/`aggressive`). Live `opencode-nvidia`: `balanced` `94.4%` hit rate (`$0.0000`). Live Anthropic `claude`: `balanced` `99.0%` hit rate. **Withdrawn 2026-12-28:** the cost and cache-write savings once listed here came from a `--tools Read` run with an inflated baseline and ignored Haiku 5.5's price above 100,000 prompt tokens. Do not quote them.
- **Bench 3 (24 tasks × 3 modes, `proxy_priced`):** `passthrough` `95.8%` (`23/24`, `$0.2448`), `safe` `95.8%` (`23/24`, `$0.2453`), `balanced` `91.7%` (`22/24`, `$0.2459`), `0` failed edits in all modes (`js_07_template_engine` regressed in `balanced`; `js_01_event_emitter` failed in all 3 modes). See `bench/RESULTS.md` for full per-task, per-pass, and caveat tables.

### Full-screen app (`src/ui/`)
- Built on the official `tui` package over `terminal`. It needs `allow_ffi` grants in `package.blood`, and `main` must provide `std.os.Libc`, `std.os.ExitCleanup`, `terminal.HostSys` and `terminal.TermWakeCtlSys`.
- The app runs its own loop instead of `tui.run`, because canvases need `render_with_canvas`. When one read returns several events, repaint between them with `paint_with_canvas`. `render` also encodes, and a frame that is encoded but never flushed leaves stale cells on screen.
- A `.{ field: x, ..base }` spread must come last. A capturing closure cannot be stored in a `let`. `terminal.put_char` takes a checked `std.text.Char`.
- `tui.TestApp` drives layout and event routing without a terminal. See `src/ui/ui_tests.blood`.
- Release binary is about 10 MB with the app.

### The switch (`src/service/`)
- The app carries no traffic. It installs and controls a systemd user service, follows the telemetry database, and stores the switch in `~/.transfusion/control`. The service rereads that file at most every 200 ms, so a mode change needs no restart.
- Agent configs are edited as text (`edit.blood`), never parsed and rewritten, so turning on and off restores the original bytes. `control.blood` decides which files qualify.
- `TRANSFUSION_HOME` moves the state directory and gives the service its own name. Tests must also set `HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `XDG_CONFIG_HOME`. An existing tmux server ignores those variables, so export them inside the tmux command or the test edits your real configs.
- Verified with real clients on 2026-12-28: Claude Code 2.1.358, Codex 0.180.0 and OpenCode 2.6.7 all follow the edited files. Codex tries a WebSocket first and falls back to HTTP after a `426`. Codex signed in with ChatGPT sends `chatgpt-account-id`, and the proxy routes it to `https://chatgpt.com/backend-api/codex`.
- Claude Code reloads `settings.json` while it runs. Attaching a live session cost one full cache write (117,796 tokens, 0 read) although the proxy changed no bytes, because the client rebuilds its tool list for a custom address.
- `systemctl --user disable` also unlinks a unit enabled by path, and systemd does not restart a crashed service whose unit is gone. `off` links it again so open sessions keep a supervised proxy.
