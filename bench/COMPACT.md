# Short edits, build diagnosis and long review

December 28, 2026. These are paired pilots. The controls use passthrough through the same proxy. Dollar figures use provider usage and project API rates, including output and cache writes. They cannot predict subscription limits. All arms kept configured MCP and skills available. Codex used medium effort with web search and subagents disabled on both sides. No price or time claim applies to every task.

## Four short edits per model

| Model | API cost | Elapsed seconds | Output tokens | Median streaming TTFT (ms) | Passed |
|---|---:|---:|---:|---:|---:|
| Haiku 5.5 | $0.03455 → $0.02866 | 76.56 → 68.55 | 12,230 → 10,672 | 937 → 1,054 | 3 → 3 |
| Sonnet 5.6 | $0.52597 → $0.45207 | 80.00 → 69.21 | 8,565 → 7,252 | 981 → 1,238 | 3 → 3 |
| GPT-6 Luna | $0.00998 → $0.00954 | 66.23 → 60.28 | 2,364 → 2,008 | 1,192 → 1,075 | 3 → 4 |

The same four fixes were used for each model, alternating arm order. Independent visible and hidden tests graded each attempt. Both Claude arms missed the event emitter fix. Optimized cost won 9/12 pairs and elapsed time won 8/12. Luna's new input rose 12.5%. Its p95 TTFT rose from 3,271 to 7,989 ms. These small samples cannot establish accuracy parity or stable tail latency.

The optimized recipe combined Safe, a named file excerpt, Claude's stable prompt option and a request for a concise summary. The harness used the previous release binary and appended the exact compact instruction directly. It measures the combination. The new wrapper offers that instruction as an opt-in flag. The tasks name the source file and favor its beginning. A start line other than 1 was tested locally only.

TTFT pools all streaming requests with observed output, including tool or reasoning events and auxiliary calls. It excludes CLI startup and is distinct from user-visible text latency. Optimized cache reads appeared on 53/62 requests (85.5%), versus 63/73 (86.3%). The share of input tokens read from cache was 82.9%, 83.7% and 72.9% respectively. Cache warmth varied and the runs overlapped. These comparisons do not isolate the effect of any one flag.

## Failed native build

Four alternating pairs asked Haiku to diagnose the same [CMake log](fixtures/native-build.log.txt) from a generated 161-source build. Only the temporary directory prefix was normalized. Both sides used identical prompts. Safe removed 10,924 bytes of progress from each log. All eight attempts named the correct warning and error locations and identifiers. The grader checks these strings, not general debugging ability.

The median TTFT for the request after the log was **2,028 → 1,258.5 ms (1.61×)**. This exploratory subset uses the request with the most cache reads per job. Each optimized selection was the request with 10,924 log bytes saved. Controls had the corresponding large prefix read. Across all 12 requests per arm, medians were 1,547 → 1,258.5 ms (1.23×). Total cost fell $0.01721 → $0.01390, time 25.79 → 23.98 s and output 2,828 → 2,293 tokens. This is one repeated task.

## Fourteen-turn Haiku review

One fresh pair reviewed ten CPython modules and revisited four. Both answered 14/14 correctly. Balanced lowered API cost **$0.34821 → $0.19519 (43.9%)** and final prompt size 293,272 → 160,199 tokens. At ordinary rates throughout, cost fell $0.08059 → $0.05816 (27.8%). Both arms crossed the project long-context threshold on 19 requests.

Balanced took 98.0 s versus 82.2 s and generated 4,225 versus 3,120 tokens. It needed 39 requests versus 27, including extra Bash calls after reads. Median request TTFT was 1,166 versus 1,258 ms. Every request in both arms had some cache read. Cached input share rose from 93.9% to 96.1% (reads divided by reads plus writes plus uncached input). These are review questions, not edits. See [earlier repeated runs](LONG-SESSIONS.md) for variation.

## Usage

Use trusted files intended for the provider. Choose a first line near a diagnostic. The excerpt uses stdin, keeps up to 80 whole lines and 3,500 bytes, and marks omitted ranges. Keep the second double dash before the single task argument. Concise reporting is a request, with no hard output cap.

```sh
./transfusion run --mode=safe --stable-prompt --context-file src/parser.py --context-start 180 --compact-reply -- claude -p -- "Fix the parser error on line 208 and run its tests"
./transfusion run --mode=safe --codex-chatgpt --context-file src/parser.py --compact-reply -- codex exec -- "Fix the parser and run its tests"
```

[Raw metrics](results/compact). The first command below is offline. The rest use live quota and require new output paths.

```sh
python3 bench/short_report.py bench/results/compact/{haiku,sonnet,luna,native}.jsonl
python3 bench/short_jobs.py ./transfusion haiku /tmp/edits.jsonl --profile compact --end-pair 4
python3 bench/native_build.py ./transfusion /tmp/build.jsonl
python3 bench/run_long_session.py --binary ./transfusion --rounds 1 --concurrency 2 --cache-ttl 5m --out /tmp/review.json
```

OpenCode attempts are excluded. NVIDIA timed out twice and free routes returned HTTP 429. The local OpenCode smoke check exercised stdin delivery, whole-file compression and explicit range bypass.

Method references include [OpenAI latency guidance](https://developers.openai.com/api/docs/guides/latency-optimization) and [Anthropic prefix caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching).
