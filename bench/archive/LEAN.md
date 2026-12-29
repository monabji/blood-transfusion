# Short Claude jobs and Codex file reads

## Claude Code

Two paired fixes per model, December 28, 2026. The LRU cache and retry-backoff tasks were run in opposite arm order, in fresh directories. Both models used their configured integrations, a requested five-minute cache and project API rates for input, cache reads, writes and output. All eight attempts passed independent visible and hidden tests.

| Model | API cost | Elapsed time | Output tokens | Requests | Median TTFT |
|---|---:|---:|---:|---:|---:|
| [Haiku](results/lean/haiku.jsonl) | $0.01477 → $0.01262 | 26.98 → 24.32 s | 3,656 → 3,280 | 13 → 9 | 777 → 942 ms |
| [Sonnet](results/lean/sonnet.jsonl) | $0.22924 → $0.21283 | 30.51 → 27.18 s | 2,546 → 2,292 | 13 → 10 | 1,310 → 1,181 ms |

The comparison is passthrough versus Safe with a trusted file excerpt, stable Claude prompt sections, compact reporting and no automatic session title. This measures the combined recipe. Both tasks name the source file. The sample is too small to claim broad savings or accuracy parity. Cost fell in four pairs, time in three. Both models ran concurrently.

The [Claude Code environment reference](https://code.claude.com/docs/en/env-vars) documents that CLAUDE_CODE_DISABLE_TERMINAL_TITLE also turns off terminal status updates. The new opt-in flag only sets this for the wrapped Claude print process. In a separate four-call Haiku probe asking for the length of a two-element Python list, alternating off/on/on/off, automatic titles added a 1,255-input, 14-output request in both controls. Both opt-in runs had one request total.

In the coding pairs, 19/19 optimized requests and 21/26 baseline requests read from cache. Cached input shares were 82.4% → 80.6% for Haiku and 81.9% → 82.4% for Sonnet. One baseline Sonnet main request started cold. TTFT pools all streaming requests including background titles, so dropping a fast title can raise the median. Comparing each job's first main request, identified by the large prompt, gives 854 → 1,297 ms on Haiku and 993 → 900 ms on Sonnet. Whole-job times include startup. No 1.5× TTFT gain here.

Example for a trusted file and a task passed as an argument. The excerpt uses stdin.

```sh
./transfusion run --mode=safe --context-file src/parser.py --stable-prompt --no-title --compact-reply -- claude -p -- "Fix the parser and run its tests"
```

The first command below summarizes saved data. The other two consume live quota.

```sh
python3 bench/short_report.py bench/results/lean/{haiku,sonnet}.jsonl
python3 bench/short_jobs.py ./transfusion haiku /tmp/haiku.jsonl --profile lean --extended --start-pair 5 --end-pair 6
python3 bench/short_jobs.py ./transfusion sonnet /tmp/sonnet.jsonl --profile lean --extended --start-pair 5 --end-pair 6
```

## Codex offline replay

Balanced now recognizes a direct stdout return or a let-bound command result as well as a const binding for a single literal cat. Truncated, mixed, transformed and ranged results remain excluded. Tests replay each supported form with a changed follow-up question and compare the original prefix bytes.

On the same ten CPython 3.14.8 modules used for Luna review, each new command form went from zero to seven sliced requests. Each set of ten serialized requests fell from 363,979 to 212,157 bytes (41.7%). This replay uses constructed command wrappers. Their frequency in real jobs, provider tokens, accuracy and billed savings remain unmeasured. Reproduce with release binaries before and after e7df8ba.

```sh
python3 bench/codex_reads.py /tmp/before /tmp/after
```
