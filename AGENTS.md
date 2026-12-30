# Blood Transfusion

Blood Transfusion is a local HTTP proxy written in Blood that trims redundant text from coding agent requests before they reach Anthropic, OpenAI, or Gemini APIs.

## Rules

- Keep the prompt cache prefix identical across turns. Compress each tool result once when it first appears, cache the output in SQLite and memory, and replay those exact bytes on later turns. Do not change `system` or `tools` mid-session.
- Preserve line numbers, whitespace, and indentation in kept code hunks. Replace omitted ranges with explicit line-numbered markers. Pass requests with an explicit `offset` or `limit` range through unchanged.
- Fail open. If parsing, cache access, or compression fails, forward the original request unchanged and log the error.
- Stream SSE responses without buffering the full body. Read token usage fields as chunks pass through.
- Keep all modules under `src/compress/` pure, with no filesystem, network, or clock effects.
- Keep the request path under 1 ms p95 on 200 KB payloads. Do not add model calls, backtracking regexes, or blocking disk syncs on the request path.

## Blood toolchain

Blood v0.0.24 is pre-alpha. Check syntax and stdlib APIs with `blood guide`, `blood map --sig`, `blood show`, and [docs/blood-notes.md](docs/blood-notes.md) before writing code.

Run these commands from the repository root with `~/.blood/bin` on `PATH`.

- `blood check && blood lint`
- `blood test`
- `blood build --release -o ./transfusion`
- `blood run -- [ARGS...]`

## Layout and security

Modules live under `src/proxy/`, `src/cache/`, `src/compress/`, `src/metrics/`, `src/ui/`, `src/service/`, `src/bench/`, and `src/main.blood`. Do not import `proxy/` or `cache/` from `compress/`.

Bind to `127.0.0.1` by default. Never log or store `x-api-key`, `Authorization`, or bearer tokens. Keep local SQLite databases and captured traces ignored by Git.

## Verification

Changes to proxying or compression must pass these checks.

- Repeated runs produce byte-identical output.
- Multi-turn replays keep the prefix hash identical up to each `cache_control` breakpoint.
- Malformed, binary, and empty requests forward unchanged.
- Processing stays under 1 ms p95 on 200 KB payloads.
- Reported savings use provider-billed usage fields rather than estimates alone.
