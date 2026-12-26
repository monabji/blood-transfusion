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

---

## 5. Phase 0 Benchmark & Verification Summary

- **Release binary size:** `1.8 MB` (`blood build --release -o ./transfusion`)
- **200 KB local parse + header + chunk prep microbench (`./transfusion bench-spike`, n=500):** `p50=2us`, `p95=2us`, `p99=2us` (`< 0.003 ms`, target `< 1 ms`)
- **Live Claude Code streaming turn (`POST /v1/messages?beta=true`, 89.9 KB req, `text/event-stream` + `gzip`):** `200 OK`, `local=78us`, `ttft=711ms`, zero dropped SSE frames, exact output verified
- **Loopback E2E SSE streaming (20 frames × 20 ms):** `20/20` frames delivered incrementally (`first=3.0ms`, `spread=387.4ms`, `sse=20`, `local=101us`), keep-alive reuse, chunked request body, fail-open on malformed JSON / binary blob / empty body, and zero secret leakage in logs.
