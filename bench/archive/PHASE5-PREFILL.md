# Phase 5 · Source reads and streaming

Phase 6 stays on hold. Source reads got much cheaper. We have yet to demonstrate a 1.4× first-token speedup or sub-millisecond local p95 across live workloads.

## Large source reads

Claude Code with Haiku 5.5 answered three questions about nine source files pinned at `0f8ea30`. Each question asks for three parallel reads and a machine-checked array of numbers. The [runner](run_prefill.py) alternates arm order and uses the same cache lifetime, workspace, tools and model in both arms. Each invocation gets a fresh session and database. These are repeated narrow lookup tasks, with no edits.

The slicer now ignores bare source paths in tool arguments, preserves references to named constants and distinguishes an exact local snake_case definition from similarly named siblings. Ordinary fuzzy matching remains available for unknown names. The [pilot](results/phase5-prefill/pilot.json) before the last scoring change passed 6/6 in each arm but still forwarded all source text on the recognizer question.

[Four rounds per arm](results/phase5-prefill/prefill.json) on `0c5af04` yielded the following results.

| Metric | Passthrough | Balanced |
|---|---:|---:|
| Correct | 12/12 | 12/12 |
| New input on large requests | 452,212 | 160,101 |
| Total Claude Code reported cost | $0.11156 | $0.04783 |
| Output tokens | 8,410 | 8,557 |
| Sum of job times | 103.33 s | 100.73 s |
| Median first output on large requests | 2,038 ms | 2,388 ms |
| Median first output across streams | 1,692 ms | 1,837 ms |
| Local p95 across streams | 676 µs | 1,367 µs |

The [comparison](compare_prefill.py) selects the request with the largest growth in raw bytes after startup in each job. It reconciles usage against the proxy. New input sums input and cache-write tokens on those requests, including tool calls and framing. This dropped **64.6%**. Isolated tool-result token counts are unavailable. All calls, including extra lookups, count toward cost and elapsed time. Some later runs overlapped coding trials on the same host.

Whole jobs cost **57.1% less** at reported API rates. Startup writes were unequal at 38,376 versus 17,580 tokens. Across rounds 2–4, both arms had zero startup writes and cost $0.07836 versus $0.03362, including 6,118 versus 6,405 output tokens and 76.57 versus 75.07 seconds. These totals describe this workload only. Subscription charges can differ.

### Repeat after the streaming change

[Two more rounds](results/phase5-prefill/stream.json) on `370c5fd` passed 6/6 per arm. Passthrough and balanced each made 19 tool calls and 13 streaming requests. Large requests used 227,943 versus 79,896 new tokens. Startup writes differed again (46,042 versus 34,584). Whole jobs cost $0.05991 versus $0.02871, generated 3,366 versus 4,488 tokens and took 47.36 versus 50.63 seconds. Median large-request TTFT was 2,200 versus 2,029 ms (1.08×), and live local p95 was 682 versus 1,174 µs. The reversal in TTFT across trials makes a general speed claim unreliable.

## Coding tasks

[72 runs](results/phase5-prefill/coding.json) used the same proxy binary, driver and model. The first low-effort task ran on its own, then the harness resumed with concurrency three. No retries or failed edit calls occurred. Costs price provider-reported input, cache reads, writes and output across the full task. The five-minute variants change cache lifetime, so their gains include that effect.

| Mode | Passed | Cost | Output tokens | Job seconds | Median first token | Local p95 |
|---|---:|---:|---:|---:|---:|---:|
| Passthrough | 23/24 | $0.24425 | 69,013 | 441.8 | 1,288 ms | 950 µs |
| Balanced, 5 min | 23/24 | $0.18985 | 80,183 | 515.7 | 1,359 ms | 1,012 µs |
| Balanced, 5 min, low effort | 22/24 | $0.16080 | 54,192 | 388.4 | 1,199 ms | 957 µs |

At normal effort, the same 23 tasks passed and every task cost less. Overall cost fell **22.27%** (paired bootstrap 95% interval 18.96–25.53% lower), while time rose 16.73%. Cache shares were 79.89%, 83.25% and 79.71% respectively. These short jobs start independent sessions.

Lowering Claude Code effort reduced total cost by 34.17% and time by 12.09% versus passthrough. It lost the template-engine task. The harness exposes this experiment through the `-low` suffix. Product defaults are unchanged.

## Release checks

- [Prefix replay](results/phase5-prefill/prefix.json) checked 37 breakpoints per mode across four modes with a restart. Zero breaks and zero fail-opens.
- [Parity](results/phase5-prefill/parity.txt) covered 500 payloads per compression mode. All 1,500 output hashes and pass sets matched Python and Node.
- [Before](results/phase5-prefill/before-stream.txt) and [after](results/phase5-prefill/spike.txt) the stream change, the passive tap took 112 and 13 µs p95 for 1,000 complete Anthropic deltas. Split frames use the standard parser. This work runs after forwarding and cannot accelerate the first token. The 200 KB cold balanced pipeline took 281 µs p95. The initial HTTP case now correctly escapes newlines in JSON. Its previous 2 µs result is superseded by 23 µs.
- Local timings exclude network waits. The live proxy includes work over the response stream, while the request microbenchmarks time preparation alone.

## Reproduction

The first two commands run live jobs and consume provider quota. Use fresh output paths.

```sh
python3 bench/run_prefill.py --rounds 4 --out /tmp/reads.json
python3 bench/run_agent_eval.py --driver claude --modes passthrough,balanced-5m,balanced-5m-low --concurrency 3 --jsonl /tmp/coding.jsonl --out-json /tmp/coding.json --out-csv /tmp/coding.csv
python3 bench/compare_prefill.py bench/results/phase5-prefill/prefill.json --rounds 4
python3 bench/compare_agent_runs.py bench/results/phase5-prefill/coding.json
./transfusion bench-spike
python3 bench/run_cache_audit.py --skip-live --results-dir /tmp/prefix
python3 bench/verify_parity.py --corpus bench/data/corpus_500.jsonl
```
