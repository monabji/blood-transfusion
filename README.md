https://github.com/user-attachments/assets/d5a0cd22-d4d7-4c19-8b4f-f8a081b5e6dd

<div align="center">

<h1>Blood Transfusion</h1>

<p>A local HTTP proxy that strips redundant tool outputs from coding agent requests while keeping prompt caches intact.</p>

<p>
  <a href="https://github.com/monabji/blood-transfusion/releases"><img src="https://img.shields.io/github/v/release/monabji/blood-transfusion?style=flat-square&logo=github&labelColor=1f2328&color=86d8a4" alt="Release" height="20" /></a>
  <a href="https://github.com/monabji/blood-transfusion/stargazers"><img src="https://img.shields.io/github/stars/monabji/blood-transfusion?style=flat-square&logo=github&labelColor=1f2328&color=86d8a4" alt="GitHub Stars" height="20" /></a>
  <a href="https://github.com/monabji/blood-transfusion/releases"><img src="https://img.shields.io/github/downloads/monabji/blood-transfusion/total?style=flat-square&labelColor=1f2328&color=86d8a4" alt="Downloads" height="20" /></a>
  <a href="https://github.com/anomalyco/blood"><img src="https://img.shields.io/badge/Blood-v0.0.24-bd1a30?style=flat-square&labelColor=1f2328" alt="Written in Blood v0.0.24" height="20" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/monabji/blood-transfusion?style=flat-square&labelColor=1f2328&color=f0283f" alt="License" height="20" /></a>
</p>

<p>
  <a href="#install"><img src="https://img.shields.io/badge/install-macOS%20%7C%20Linux%20%7C%20WSL-3b424c?style=flat-square&labelColor=1f2328" alt="Install on macOS, Linux, or WSL" height="20" /></a>
  <a href="#supported-agents"><img src="https://img.shields.io/badge/agents-5%20supported-3b424c?style=flat-square&labelColor=1f2328" alt="Supported agents" height="20" /></a>
  <a href="#how-it-works"><img src="https://img.shields.io/badge/docs-how%20it%20works-3b424c?style=flat-square&labelColor=1f2328" alt="How it works" height="20" /></a>
  <a href="https://monabji.github.io/blood-transfusion/"><img src="https://img.shields.io/badge/website-live-bd1a30?style=flat-square&labelColor=1f2328" alt="Website" height="20" /></a>
  <a href="https://madewithblood.com/p/monabji/blood-transfusion"><img src="https://img.shields.io/badge/Made%20with%20Blood-listed-bd1a30?style=flat-square&labelColor=1f2328" alt="Listed on Made with Blood" height="20" /></a>
  <a href="https://blood.so/project/monabji--blood-transfusion/?utm_source=github&utm_medium=badge"><img src="https://img.shields.io/badge/blood.so-listed-bd1a30?style=flat-square&labelColor=1f2328" alt="Listed on blood.so" height="20" /></a>
</p>

</div>

Every time you message a coding agent, it resends the whole conversation to the AI. That includes old test logs, repeated file reads, and junk files, and you pay for all of it.

Blood Transfusion runs on your computer and strips that clutter before the message leaves. It keeps your prompt cache working, so you keep the discount on repeated text.

```mermaid
flowchart LR
    A["Coding agent\nClaude, Codex, OpenCode, agy, Gemini"] -->|"~173 µs median"| B["Blood Transfusion\n127.0.0.1:7777\ntrims once and caches\n290 µs cold, 7 µs cached"]
    B --> C["Provider API\nAnthropic, OpenAI, Gemini\nprompt cache preserved"]

    classDef agent fill:#1f2328,stroke:#3b424c,stroke-width:1px,color:#e6edf3
    classDef proxy fill:#bd1a30,stroke:#f0283f,stroke-width:2px,color:#ffffff
    classDef api fill:#162b22,stroke:#86d8a4,stroke-width:1.5px,color:#d2f4e1

    class A agent
    class B proxy
    class C api
```

It is a free native program ([9.3 MB on Linux x86_64](docs/release-size.md)) written in [Blood](https://github.com/anomalyco/blood).

## Supported agents

| Agent | One-line session command | Persistent switch |
| --- | --- | --- |
| Claude Code | `transfusion run -- claude` | Terminal app switch |
| Codex | `transfusion run -- codex` | Terminal app switch |
| OpenCode | `transfusion run -- opencode` | Terminal app switch |
| Antigravity (`agy`) | `transfusion run -- agy -p "..."` | Session only (Gemini API mode) |
| Gemini | `transfusion run -- <cmd>` | Session only (`GEMINI_API_KEY`) |

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/monabji/blood-transfusion/main/install.sh | sh
```

- **Node.js 18+** · `npx --yes github:monabji/blood-transfusion`
- **macOS Apple Silicon and Linux** · The installer downloads the matching prebuilt release and verifies its SHA-256 checksum.
- **Windows** · Run the curl command inside WSL, or use `npx --yes github:monabji/blood-transfusion` from PowerShell with Node.js 18+ and WSL installed.
- **Homebrew** · `brew install monabji/tap/transfusion` (Linux now; macOS formula ships with the next release)

## Try it

```sh
transfusion audit             # Check past usage offline (incl. Antigravity metadata)
transfusion run -- claude     # Proxy one Claude Code session
transfusion run -- agy -p ... # Proxy one Antigravity session (Gemini API mode)
transfusion                   # Open the terminal app (switch, modes, TTFT & stats)
```

The first two commands leave your agent settings alone. In the terminal app you can connect agents, switch filtering on or off, watch requests, and see what you saved. The on/off switch uses systemd on Linux and launchd on macOS.

To remove the default install, run `transfusion off && rm -f ~/.local/bin/transfusion`. [Local data](SECURITY.md#local-data) stays on disk.

<img src="assets/app-home.png" alt="Home screen with the on and off switch, filter modes, connected agents, and money saved" width="100%" />

<table>
  <tr>
    <td width="50%"><img src="assets/app-vitals.png" alt="Vitals screen with today's savings, cache use, and latest requests" /></td>
    <td width="50%"><img src="assets/app-requests.png" alt="Requests screen with the cost and removed text for each request" /></td>
  </tr>
</table>

## Benchmarks

| Model | Benchmark | Cost before | Cost after | Saved | Solved |
| --- | --- | ---: | ---: | ---: | ---: |
| Claude Haiku 5.5 | 14-turn code reviews | $3.31 | $1.01 | **69.7%** | 111/112 |
| SubQ Savant 1.5 (OpenRouter) | 9 live bug fixes | $0.06 | $0.02 | **62.4%** | 9/9 |
| Claude Sonnet 5.6 | 20 live bug fixes | $4.14 | $1.91 | **53.8%** | 20/20 |
| Claude Sonnet 5.6 | Bug fixes, lean tools | $1.10 | $0.58 | **47.3%** | 6/8 |
| Claude Haiku 5.5 | Bug fixes, lean tools | $0.07 | $0.04 | **39.2%** | 6/8 |
| DeepSeek v4.1 Flash | 50 live bug fixes | $0.26 | $0.16 | **38.2%** | 50/50 |
| Gemini Helium | 12 live bug fixes | $1.31 | $0.90 | **30.8%** | 11/12 |
| GPT-6 Luna | 14-turn code reviews | $0.10 | $0.07 | **26.8%** | 54/56, up from 49/56 |
| Muse Ember 1.1 Free | 11 live bug fixes | Free | Free | **21.3%** tok · 16.0% TTFT | 11/11 |
| Claude Opus 5.6 | 12 live bug fixes | $4.25 | $3.91 | **8.0%** | 11/12 |

Cleaning a large 200 KB message takes about 0.3 milliseconds the first time and 0.004 milliseconds on repeat turns.

We replayed 500 recorded messages through the same filters in three languages. Blood finished 95% of them within 1.6 ms, compared to 30.0 ms for Node.js and 68.5 ms for Python. That is 19 times faster than Node.js and 43 times faster than Python. Blood also used less than half the memory of Node.js.

Full results and raw logs are in [`BENCHMARKS.md`](BENCHMARKS.md).

## How it works

- It runs on your computer. Your API keys and conversations go straight to your AI provider and nowhere else.
- It cleans each tool output once and sends the exact same copy on later turns, so your prompt cache stays intact.
- It cuts noisy test logs, lockfiles, and repeated file reads. It keeps errors and line numbers untouched. When an agent asks for a specific line range, it gets the full text.
- If anything goes wrong, it sends your original message unchanged.
- It spots silent cache breaks and shows the exact text that changed.

## Security & limitations

- The proxy listens on your machine at `127.0.0.1:7777` by default.
- API keys in authentication headers go to your provider and are never stored. [See what stays on disk](SECURITY.md).
- Blood v0.0.24 is pre-alpha. Its TLS and cryptography have had no formal independent security audit.
- For requests over 250 KiB, p95 processing time exceeded 1 ms in [our replay](BENCHMARKS.md).

## Build from source

```sh
curl -fsSL https://blood-lang.org/install.sh | sh -s -- --version v0.0.24
export PATH="$HOME/.blood/bin:$PATH"
git clone https://github.com/monabji/blood-transfusion.git
cd blood-transfusion
blood pkg fetch
blood build --release --opt=s -o ./transfusion
```

## License

Blood Transfusion is licensed under the [Apache License, Version 2.0](LICENSE).
