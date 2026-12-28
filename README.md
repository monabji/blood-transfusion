<video controls width="100%" src="video/blood-transfusion-launch.mp4"></video>

[Watch the launch video](video/blood-transfusion-launch.mp4)

# Blood Transfusion

**Make more room for code in your agent's context window.** Blood Transfusion runs locally between Claude Code, Codex or OpenCode and the Anthropic or OpenAI API. It trims repetitive logs and duplicate file reads without an extra model call.

In balanced mode, your agent gets code excerpts that match its query. Each gap shows the omitted line numbers, so the agent can ask for the exact lines it needs.

In [14-turn reviews of CPython modules](bench/LONG-SESSIONS.md), balanced mode reduced total token costs versus passthrough by **69.7% with Claude Code on Haiku 5.5** and **26.8% with Codex on GPT-6 Luna**. The study covered eight paired runs on Haiku and four on Luna. Costs include all requests in each completed session and use provider-reported input, cache and output tokens at [project API rates](src/metrics/pricing.blood).

## Build

Install [Blood](https://github.com/anomalyco/blood) v0.0.24, then run these commands from the repository root.

```sh
export PATH="$HOME/.blood/bin:$PATH"
blood build --release -o ./transfusion
```

## Try one session

Pick one command. `run` starts a proxy on a temporary loopback port and prints a summary when the agent exits. It leaves your agent settings alone.

```sh
./transfusion run --mode=balanced -- claude
./transfusion run --mode=balanced --codex-chatgpt -- codex
./transfusion run --mode=balanced -- opencode
```

Use `--codex-chatgpt` for a ChatGPT login. Omit it for an OpenAI API key.

Check `./transfusion stats` to see whether requests reached the proxy. Use `./transfusion inspect last` to see what changed. For an OpenAI API key, run `./transfusion proxy --mode=balanced` and set your provider's base URL to `http://127.0.0.1:7777/v1`. In OpenCode, set `options.baseURL` to that address.

## Keep it running

On Linux with systemd, open `./transfusion` and press Space to turn filtering on or off. Try `./transfusion demo` to explore the app with sample data.

Turning filtering on starts a user service at login and sets the proxy address in supported agent configs. It preserves existing custom addresses.

```sh
./transfusion on --mode=balanced
./transfusion status
./transfusion off          # Restore settings and let open sessions finish
./transfusion off --now    # Also stop the proxy immediately
```

## Modes

| Option | What changes |
| --- | --- |
| `--mode=safe` (default) | Compacts logs, skips duplicate file content and limits large lockfiles, minified files and blobs. |
| `--mode=balanced` | Adds code excerpts based on the agent's query. |
| `--mode=aggressive` | Also shortens tool schemas once per session. |
| `--passthrough` | Records usage and forwards the original payload. |

## Cache and privacy

Transfusion stores each compressed tool result in memory and local SQLite, then reuses the exact bytes on later turns to keep the prompt prefix stable. Code excerpts keep their original line numbers and indentation. Explicit range reads pass through unchanged.

The proxy listens on `127.0.0.1` by default. It never logs or stores API keys or authorization headers. If parsing, session lookup, cache access or compression fails, it forwards the original request. It streams response chunks as they arrive.

## Docs

- [Benchmark setup and data](bench/README.md)
- [Earlier benchmark results](bench/RESULTS.md)
- [Blood toolchain notes](docs/blood-notes.md)
- [Roadmap](PHASES.md)
